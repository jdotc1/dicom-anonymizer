"""Source-free, read-only verification of an already published output tree.

This re-runs the engine's own header and dataset audit over every output file,
checks the tree layout against ``anonymization-report.json``, checks that
RTSTRUCT image references resolve inside the same patient folder, except for as
many missing images as the report states, counts again what registrations refer
to, and computes a SHA-256 tree digest
that can be compared out-of-band.

It is NOT an independent conformance check: it reuses the engine's audit, so a
defect in that audit is shared. The source-UID leak check and the search of
labels for the patient's names, numbers and dates need the source and are never
performed here; the terminal event says so. Errors use fixed text and
never contain a path or a value from the tree.

The engine module is passed in (not imported) so exception classes and policy
data are those of the running engine, whether it was started as a script or
loaded by filename.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat

REPORT_NAME = 'anonymization-report.json'
REPORT_LIMIT = 16 * 1024 * 1024
_PATIENT = re.compile(r'[0-9]{1,64}\Z')
# The names the engine writes. The widths of the numbers are minimum widths; another spelling of a number is not a name.
_SERIES = re.compile(r'Series_([0-9]{4,})\Z'), 'Series_{:04d}'
_IMAGE = re.compile(r'Image_([0-9]{6,})\.dcm\Z'), 'Image_{:06d}.dcm'
_SIDECAR = re.compile(r'Sidecar_([0-9]{6,})\.json\Z'), 'Sidecar_{:06d}.json'
SIDECARS = 'Sidecars'

E_ROOT = 'The output folder to verify must be an existing local folder, without symbolic links.'
E_UNREADABLE = 'The output folder could not be read for verification. Check that it is available and readable.'
E_REPORT = 'The output folder has no readable anonymization-report.json of the expected form.'
E_POLICY = 'The report policy version differs from this engine, or the report does not record a passed self-audit.'
E_SIDECAR_POLICY = 'The JSON sidecar policy in the report differs from this engine.'
E_SIDECAR_AUDIT = 'A cleaned JSON sidecar is not what this engine writes.'
E_LAYOUT = 'The output folder layout is not the engine layout: an unexpected, missing or non-regular entry was found.'
E_COUNTS = 'The output folder does not match the file, series or patient counts in anonymization-report.json.'
E_UNREAD = 'An output DICOM file could not be re-read for verification.'
E_IDENTITY = 'An output file does not carry its patient folder identifier as PatientName and PatientID.'
E_PRIVATE = 'An output file contains private attributes other than the Philips MR scale values and the listed diffusion values.'
E_DATES = 'An output file contains dates or times.'
E_AUDIT = 'The output audit found retained identifying metadata or an invalid file header in an output file.'
E_STRUCTURE = ('Output files disagree with their folders: series membership, duplicate instance UIDs, or a patient frame of '
               'reference in two patient folders.')
E_CLOSURE = ('An RTSTRUCT file references an image instance that is not present in the same patient folder, and the report does not '
             'account for it.')

E_REGISTRATION = 'The registrations in the output do not match what the report states about them.'

E_LINK = 'Output files in two patient folders have a UID in common, which links the patients.'

NOT_PERFORMED = 'not_performed'


def _fail(engine, message):
    return engine.BatchError(message)


def _lstat(engine, path):
    try:
        return path.lstat()
    except OSError:
        raise _fail(engine, E_UNREADABLE) from None


def _listing(engine, path, ignored):
    """The entries of a folder, without what macOS adds to folders that are opened or copied."""
    try:
        with os.scandir(path) as entries:
            found = sorted((entry.name, entry.path) for entry in entries)
        own = [entry for entry in found if not _finder_file(engine, *entry)]
    except OSError:
        raise _fail(engine, E_UNREADABLE) from None
    ignored.extend(set(found) - set(own))
    return own


def _finder_file(engine, name, path):
    if name != '.DS_Store' and not name.startswith('._') or not stat.S_ISREG(os.lstat(path).st_mode):
        return False
    if name == '.DS_Store':
        return True
    with open(path, 'rb') as stream:
        return stream.read(4) == engine.APPLEDOUBLE


def _load_report(engine, root):
    path = root / REPORT_NAME
    info = _lstat(engine, path) if os.path.lexists(path) else None
    if info is None or not stat.S_ISREG(info.st_mode) or info.st_size > REPORT_LIMIT:
        raise _fail(engine, E_REPORT)
    try:
        data = path.read_bytes()
        report = json.loads(data.decode('utf-8'))
    except (OSError, ValueError):
        raise _fail(engine, E_REPORT) from None
    if not isinstance(report, dict) or not isinstance(report.get('patients'), list):
        raise _fail(engine, E_REPORT)
    for key in ('patient_count', 'total_files'):
        if type(report.get(key)) is not int:
            raise _fail(engine, E_REPORT)
    audit = report.get('self_audit')
    if not isinstance(audit, dict) or not isinstance(report.get('policy'), dict):
        raise _fail(engine, E_REPORT)
    return report, hashlib.sha256(data).hexdigest()


def _number(name, shape):
    pattern, written = shape
    match = pattern.match(name)
    return int(match.group(1)) if match and written.format(int(match.group(1))) == name else None


def _numbered(engine, folder, shape, ignored):
    """The files of a folder that holds only regular files of one name shape, numbered from 1 without gaps."""
    found = []
    for name, path in _listing(engine, folder, ignored):
        number = _number(name, shape)
        if number is None or not stat.S_ISREG(_lstat(engine, Path(path)).st_mode):
            raise _fail(engine, E_LAYOUT)
        found.append((number, Path(path)))
    found.sort()
    if [number for number, _ in found] != list(range(1, len(found) + 1)) or not found:
        raise _fail(engine, E_LAYOUT)
    return [path for _, path in found]


def _inventory(engine, root, ignored):
    """Strictly walk the engine layout; returns {patient: {series_no: [paths]}} and {patient: [sidecar paths]}."""
    tree, sidecars = {}, {}
    for name, path in _listing(engine, root, ignored):
        info = _lstat(engine, Path(path))
        if name == REPORT_NAME and stat.S_ISREG(info.st_mode):
            continue
        if not stat.S_ISDIR(info.st_mode) or not _PATIENT.match(name):
            raise _fail(engine, E_LAYOUT)
        series_map = {}
        for series_name, series_path in _listing(engine, path, ignored):
            number = _number(series_name, _SERIES)
            if number is None and series_name != SIDECARS or not stat.S_ISDIR(_lstat(engine, Path(series_path)).st_mode):
                raise _fail(engine, E_LAYOUT)
            if number is None:
                sidecars[name] = _numbered(engine, series_path, _SIDECAR, ignored)
            else:
                series_map[number] = _numbered(engine, series_path, _IMAGE, ignored)
        if sorted(series_map) != list(range(1, len(series_map) + 1)) or not series_map:
            raise _fail(engine, E_LAYOUT)
        tree[name] = series_map
    if not tree:
        raise _fail(engine, E_LAYOUT)
    return tree, sidecars


def _check_sidecar_report(engine, sd, report, found):
    written = report.get('json_sidecars')
    if written is None:
        if found:
            raise _fail(engine, E_COUNTS)
        return
    coverage = report.get('audit_coverage')
    audited = coverage.get('json_sidecars') if isinstance(coverage, dict) else None
    if not (isinstance(written, dict) and isinstance(audited, dict) and type(written.get('files_written')) is int and
            type(audited.get('files_audited')) is int):
        raise _fail(engine, E_REPORT)
    if written['files_written'] != found or audited['files_audited'] != found:
        raise _fail(engine, E_COUNTS)
    policy = sd.MRI_PHYSICAL_V1
    if any(written.get(key) != getattr(policy, key) for key in ('policy_id', 'policy_version', 'catalog_revision')):
        raise _fail(engine, E_SIDECAR_POLICY)


def _audit_sidecar(engine, sd, path):
    """The digest of a cleaned sidecar that cleaning it again would leave as it is. Only reads."""
    try:
        data, _signature = sd._read_regular_nofollow(path, maximum=sd.JSONLimits.max_bytes)
        document = sd.parse_json_bytes(data)
        sd._audit_document(document, sd.MRI_PHYSICAL_V1)
        cleaned, result = sd.clean_document(document, sd.MRI_PHYSICAL_V1)
        same = not result.dropped_fields and (sd.serialize_json(cleaned, pretty=True) + '\n').encode('utf-8') == data
    except (sd.SidecarError, OSError):
        raise _fail(engine, E_SIDECAR_AUDIT) from None
    if not same:
        raise _fail(engine, E_SIDECAR_AUDIT)
    return hashlib.sha256(data).hexdigest()


def _check_report(engine, report, tree):
    if report['policy'].get('version') != engine.POLICY['version']:
        raise _fail(engine, E_POLICY)
    audit = report['self_audit']
    if audit.get('result') != 'passed':
        raise _fail(engine, E_POLICY)
    intervals = report.get('time_intervals')
    if intervals is not None and (not isinstance(intervals, dict) or type(intervals.get('folders_moved')) is not int):
        raise _fail(engine, E_REPORT)
    total = sum(len(paths) for series in tree.values() for paths in series.values())
    declared = {}
    for item in report['patients']:
        if (not isinstance(item, dict) or type(item.get('files')) is not int or
                type(item.get('series')) is not int or not isinstance(item.get('id'), str) or item['id'] in declared):
            raise _fail(engine, E_REPORT)
        declared[item['id']] = (item['files'], item['series'])
    actual = {patient: (sum(len(p) for p in series.values()), len(series)) for patient, series in tree.items()}
    if (declared != actual or report['patient_count'] != len(tree) or report['total_files'] != total or
            audit.get('files_audited') != total):
        raise _fail(engine, E_COUNTS)
    return total


def _digest(path):
    sha = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            sha.update(block)
    return sha.hexdigest()


def _written_again(ds):
    """The digest of the file the engine would write. Another one means that the file holds something that reading passes over,
    such as an element that is there twice."""
    buffer = io.BytesIO()
    ds.save_as(buffer, enforce_file_format=True)
    return hashlib.sha256(buffer.getbuffer()).hexdigest()


def _classify(ds, patient, engine, moved):
    """Give common tampering distinct fixed messages before the engine's own audit decides."""
    if not engine.private_allowed(ds):
        raise _fail(engine, E_PRIVATE)
    rt = str(ds.get('Modality', '')) in engine.shift_dates.RT_MODALITIES
    for element in ds.iterall():
        if (element.VR in ('DA', 'DT', 'TM') and any(engine.audit_values(element)) and
                not (moved and engine.shift_dates.possible(element.tag, element.value, rt))):
            raise _fail(engine, E_DATES)
    for keyword in ('PatientName', 'PatientID'):
        if keyword not in ds or engine.audit_values(ds.data_element(keyword)) != [patient]:
            raise _fail(engine, E_IDENTITY)


def verify(root, engine, progress=None, list_labels=False):
    """Verify a published output tree; raise engine.BatchError (fixed text) on any failure."""
    emit = progress or (lambda *_a, **_k: None)
    labels = engine.KeptLabels() if list_labels else None
    root = Path(root).absolute()
    if root.is_symlink() or not root.is_dir():
        raise _fail(engine, E_ROOT)
    report, report_digest = _load_report(engine, root)
    ignored = []
    tree, sidecars = _inventory(engine, root, ignored)
    total = _check_report(engine, report, tree)
    sd = engine._sibling('sidecar_deid')
    sidecar_total = sum(map(len, sidecars.values()))
    _check_sidecar_report(engine, sd, report, sidecar_total)
    # Only what was checked is shown, not other text an altered report may hold.
    patients = [{'id': item['id'], 'files': item['files'], 'series': item['series']} for item in report['patients']]
    emit('scan', patients=patients, total_files=total, excluded_files=len(ignored))
    emit('audit_progress', audited_files=0, total_files=total)

    sops, frame_owners, rt_refs = {}, {}, []
    registrations = engine.Registrations()
    owners = {}                 # UID -> the first patient folder it was found in
    tree_hash = hashlib.sha256()
    tree_hash.update(f'{REPORT_NAME}\0{report_digest}\n'.encode())
    audited = rtstruct_files = 0
    dated = {}                  # patient folder -> whether its files say that their dates are moved
    for patient in sorted(tree):
        sops[patient] = set()
        for series_no in sorted(tree[patient]):
            series_uid = None
            for path in tree[patient][series_no]:
                try:
                    ds = engine.checked_read(path)
                    engine.validate(ds)
                    file_digest = _digest(path)
                except engine.BatchError as error:
                    if error.cancelled:
                        raise
                    raise _fail(engine, E_UNREAD) from None
                except OSError:
                    raise _fail(engine, E_UNREAD) from None
                # All files of a folder say the same, and only a run that kept intervals moves dates.
                moved = ds.get('LongitudinalTemporalInformationModified') == 'MODIFIED'
                if dated.setdefault(patient, moved) != moved or moved and 'time_intervals' not in report:
                    raise _fail(engine, E_AUDIT)
                _classify(ds, patient, engine, moved)
                try:
                    engine.audit_file_header(ds)
                    # An empty set, never None: the file-meta loop is not None-guarded.
                    engine.audit_dataset(ds, patient, set(), moved=moved)
                    engine.audit_markers(ds, moved)
                except engine.BatchError as error:
                    if error.cancelled:
                        raise
                    raise _fail(engine, E_AUDIT) from None
                if _written_again(ds) != file_digest:
                    raise _fail(engine, E_AUDIT)
                sop, series = str(ds.SOPInstanceUID), str(ds.SeriesInstanceUID)
                if series_uid is None:
                    series_uid = series
                if series != series_uid or sop in sops[patient] or any(sop in other for other in sops.values()):
                    raise _fail(engine, E_STRUCTURE)
                try:
                    frames, others = engine.linked_uids(ds)
                    engine.claim_patient_frames(frames, patient, frame_owners)
                except engine.BatchError as error:
                    if error.cancelled:
                        raise
                    raise _fail(engine, E_STRUCTURE) from None
                sops[patient].add(sop)
                if any(owners.setdefault(uid, patient) != patient for uid in others):
                    raise _fail(engine, E_LINK)
                if str(ds.get('Modality', '')) == 'RTSTRUCT':
                    rtstruct_files += 1
                    rt_refs.append((patient, engine.image_references(ds)))
                registrations.add(ds, patient)
                if labels is not None:
                    labels.add(ds, patient)
                rel = path.relative_to(root).as_posix()
                tree_hash.update(f'{rel}\0{file_digest}\n'.encode())
                audited += 1
                if audited % 10 == 0 or audited == total:
                    emit('audit_progress', audited_files=audited, total_files=total)
        for path in sidecars.get(patient, ()):
            tree_hash.update(f'{path.relative_to(root).as_posix()}\0{_audit_sidecar(engine, sd, path)}\n'.encode())
    if sum(dated.values()) != (report.get('time_intervals') or {}).get('folders_moved', 0):
        raise _fail(engine, E_AUDIT)
    written = {sop: patient for patient, found in sops.items() for sop in found}
    references = engine.count_references(rt_refs, written)
    # A run counts the images its structure sets refer to. Reports of earlier versions allow no missing image.
    expected = report.get('rtstruct_image_references', {**references, 'not_in_output': 0})
    if references['in_other_patient'] or references != expected:
        raise _fail(engine, E_CLOSURE)
    if registrations.counts(written) != {key: report[key] for key in registrations.FIELDS if key in report}:
        raise _fail(engine, E_REGISTRATION)
    result = dict(
        files_audited=audited, patients=len(tree), report_policy_version=report['policy']['version'],
        rtstruct_files=rtstruct_files, rtstruct_references_resolved=references['in_output'],
        rtstruct_references_missing=references['not_in_output'],
        report_cross_check='passed', tree_sha256=tree_hash.hexdigest(), sidecar_files_audited=sidecar_total,
        source_uid_check=NOT_PERFORMED, label_name_check=NOT_PERFORMED, independent_conformance_check=NOT_PERFORMED)
    if any(dated.values()):
        result['date_shift_check'] = NOT_PERFORMED         # by how much cannot be checked without the source
    if labels is not None:
        for fields in labels.events():
            emit('kept_labels', **fields)
    emit('verify_complete', **result)
    return result
