#!/usr/bin/env python3
"""Local bulk DICOM pseudonymization. Source data is never modified."""
import argparse
import codecs
from collections import Counter
from contextlib import contextmanager
import errno
import gc
import hashlib
import importlib.util
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import statistics
import sys
import tempfile
import time
import unicodedata
import warnings
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from itertools import repeat

import pydicom
from pydicom.uid import generate_uid

warnings.filterwarnings('ignore', module='pydicom')
logging.getLogger('pydicom').disabled = True


@contextmanager
def _error_as_it_is(tag):
    yield


# pydicom repeats the whole message and its traceback once per sequence level, so that an error in an item 20 levels deep needs
# gigabytes. This engine shows no text of such errors.
pydicom.filewriter.tag_in_exception = pydicom.dataset.tag_in_exception = _error_as_it_is


def _sibling(name):
    """Import another module of this folder, also for callers that load engine.py by its filename."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as error:
        if error.name != name:
            raise
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


patient_words = _sibling('patient_words')
fold, words = patient_words.fold, patient_words.words
image_data = _sibling('image_data')
shift_dates = _sibling('shift_dates')
project_keys = _sibling('project_key')

# Attributes that accepted objects can hold but the pinned pydicom dictionary lacks, because the standard added
# them later (PS3.6 2026e). clean() removes public attributes the dictionary does not know, so these are
# registered to be judged like any other. Fields: VR, VM, name, retired, keyword.
pydicom.datadict.add_dict_entries({
    0x0008001D: ('SQ', '1', 'Sensitive Content Code Sequence', '', 'SensitiveContentCodeSequence'),
    0x00189390: ('SQ', '1', 'Metal Artifact Reduction Sequence', '', 'MetalArtifactReductionSequence'),
    0x00189391: ('CS', '1', 'Metal Artifact Reduction Applied', '', 'MetalArtifactReductionApplied'),
    0x00189392: ('SQ', '1', 'Metal Artifact Reduction Algorithm Identification Sequence', '',
                 'MetalArtifactReductionAlgorithmIdentificationSequence'),
    0x00209168: ('UL', '1', 'Total Number of Frames in Concatenation', '', 'TotalNumberOfFramesInConcatenation'),
    0x30040016: ('SQ', '1', 'Recommended Isodose Level Sequence', '', 'RecommendedIsodoseLevelSequence'),
    0x30040020: ('SQ', '1', 'Dose Unit Code Sequence', '', 'DoseUnitCodeSequence'),
    0x30040021: ('SQ', '1', 'RT Dose Interpreted Type Code Sequence', '', 'RTDoseInterpretedTypeCodeSequence'),
    0x30040022: ('SQ', '1', 'RT Dose Interpreted Type Code Modifier Sequence', '', 'RTDoseInterpretedTypeCodeModifierSequence'),
    0x30040023: ('SQ', '1', 'Dose Radiobiological Interpretation Sequence', '', 'DoseRadiobiologicalInterpretationSequence'),
    0x30040024: ('SQ', '1', 'RT Dose Intent Code Sequence', '', 'RTDoseIntentCodeSequence'),
    0x3004007F: ('LO', '1', 'Dose Calculation Model Name', '', 'DoseCalculationModelName'),
    0x30040080: ('SQ', '1', 'Dose Calculation Model Sequence', '', 'DoseCalculationModelSequence'),
    0x30040081: ('SQ', '1', 'Dose Calculation Algorithm Sequence', '', 'DoseCalculationAlgorithmSequence'),
    0x30040082: ('CS', '1', 'Commissioning Status', '', 'CommissioningStatus'),
    0x30040083: ('SQ', '1', 'Dose Calculation Model Parameter Sequence', '', 'DoseCalculationModelParameterSequence'),
    0x30040084: ('CS', '1', 'Dose Deposition Calculation Medium', '', 'DoseDepositionCalculationMedium'),
})
POLICY = {
    'version': '2.0-build15', 'modalities': ['MR', 'CT', 'RTSTRUCT', 'RTDOSE', 'RTPLAN', 'REG'],
    'patient_identity': 'Exact numeric patient folder identifier in PatientName and PatientID',
    'patient_age': 'ages above 89 years recorded as 090Y',
    'private_tags': 'removed recursively, except the Philips MR scale intercept and slope and the diffusion values that DICOM PS3.15 Table E.3.10-1 lists as safe, and the number of slices in Siemens mosaic images', 'dates_times': 'cleared recursively',
    'free_text': 'LT/ST/UT text, URLs and PS3.15 Annex E Basic Profile identifying attributes removed or cleared recursively; '
                 'LO/SH/UC text cleared unless listed in audit_coverage.retained_content.dicom_attributes',
    'binary_and_unknown': 'binary values removed except image, lookup-table, spectroscopy, field-outline and deformation-grid data; comments and application data in JPEG and JPEG 2000 images '
                          'overwritten; public attributes unknown to the DICOM dictionary removed',
    'uids': 'non-class UIDs, except those that DICOM itself defines, consistently remapped within each patient folder and never the same in two of them; batches rejected in which patient folders share a study, series, instance or '
            'patient-relative frame UID, or a file refers to an instance, series or study in another patient folder',
    'filenames': 'generated independently of original names',
    'raw_data': 'files of the class Raw Data Storage and MR or CT files without an image are always left out',
    'pages': 'batches rejected that hold screen captures or dose or protocol pages, unless these are left out on request',
    'labels': 'names, numbers and dates that the files of a patient folder record, complete dates, ages above 89 years and numbers of seven or more digits '
              'replaced by X in the retained labels of that patient',
    'retained': 'listed series, protocol, sequence, equipment, acquisition and display labels and coded entries, pixel data, contour geometry, dose and plan values, registration matrices and deformation grids, quantitative measurements, ROI names and observation labels',
    'limitation': 'Pseudonymization; not certified DICOM confidentiality-profile conformance. Review retained image, contour, and ROI content before sharing.'
}

ACCEPTED_NAMES = {'RTDOSE': 'RT Dose', 'RTPLAN': 'RT Plan', 'REG': 'registration'}    # as the app names them, not TYPE_NAMES


def summary_text(report):
    """A readable account of the batch, made from the report alone: counts and rules, no names, folder numbers or label text."""
    policy, left = report['policy'], report.get('left_out', {})
    sidecars = report.get('json_sidecars')
    coverage = report['audit_coverage']['json_sidecars']
    lines = ['Pseudonymized DICOM batch: summary',
             f"DICOM Anonymizer, engine policy {policy['version']}; pydicom {report['software']['pydicom']}; "
             f"Python {report['software']['python']}.",
             '', 'OUTPUT', f"Patients: {report['patient_count']}", f"DICOM files: {report['total_files']}"]

    def counted(text, count):
        if count:
            lines.append(f'{text}: {count}')

    counted('Cleaned JSON sidecars', sidecars and sidecars['files_written'])
    lines.append(f"Accepted types: {join_words([ACCEPTED_NAMES.get(code, TYPE_NAMES.get(code, code)) for code in policy['modalities']])}.")
    intervals = report.get('time_intervals')
    if intervals:       # a folder that was not moved keeps no date, so only the counts say what happened
        moved, kept_back = intervals['folders_moved'], intervals['folders_not_moved']
        dates = ' '.join(([f"Listed dates were moved back by a secret number of days in {plural(moved, 'patient folder')}; "
                           'times count from the first of each day.'] if moved else []) +
                         ([f"In {plural(kept_back, 'patient folder')} all dates were emptied."] if kept_back else []))
    else:
        dates = 'Date and time attributes: emptied or removed.'
    lines += ['', 'WHAT WAS DONE',
              '- Patient name and patient ID: replaced by the number of the patient folder.',
              '- Other person-name attributes: emptied or removed.',
              f"- {dates} Patient age: {policy['patient_age']}.",
              '- UIDs of studies, series, images and other objects: replaced, separately for each patient. UIDs that name kinds of objects '
              'or coding schemes, and UIDs that DICOM defines, are kept.' +
              (' The new UIDs come from a private project key.' if report.get('project_key') is True else ''),
              f"- Private tags: {policy['private_tags']}.",
              '- Free text: emptied, removed or given a fixed value. Short text stays only in listed labels.',
              f"- In kept labels: {policy['labels']}. Nicknames, initials and misspellings are not recognized.",
              '- Patient folder names are kept. Folders and files below them get new names.',
              f"- Kept: {policy['retained']}; also patient sex, age, size and weight."]
    if sidecars:
        lines.append(f"- JSON sidecars: only listed MR acquisition fields are kept ({sidecars['policy_id']}).")
    lines += ['', 'NOT IN THE OUTPUT', f"DICOM files left out: {left.get('files', 0)}"]
    types = left.get('unsupported_types', {})
    unsupported, annotated, raw = sum(types.values()), left.get('annotated', 0), left.get('raw_data', 0)
    counted('- Without an image, such as raw data', raw)
    if unsupported:
        named = ', '.join(f"{TYPE_NAMES.get(code, 'other type')} {count}" for code, count in sorted(types.items()))
        lines.append(f'- Of unsupported types: {unsupported} ({named})')
    counted('- With declared burned-in annotations or overlays, or screen captures or pages', annotated)
    counted('- In patient folders chosen to be left out', left.get('files', 0) - raw - unsupported - annotated)
    counted('Patient folders with no output', left.get('patient_folders'))
    counted('JSON sidecars left out', left.get('sidecars'))
    counted('System files and files not recognized as DICOM', report['excluded_files'])
    if report['excluded_files']:
        lines.append('A file that was not recognized can still be a DICOM file.')
    lines += ['', 'VALUES LOST OR CHANGED']
    before = len(lines)
    counted('- Labels changed to hide a name, number, date or age', sum(report['masked_labels'].values()))
    counted('- MR images that lose diffusion values', report.get('diffusion_values_removed'))
    counted('- Mosaic images that lack their number of slices', report.get('mosaics_without_count'))
    counted('- References in structure sets to images not in the output', report['rtstruct_image_references']['not_in_output'])
    for key in ('time_steps_removed', 'unused_bits_cleared', 'unused_bits_unclear'):
        counted('- ' + key.replace('_', ' ').capitalize(), report.get(key))
    counted('- Patient folders not moved, with all dates emptied', intervals and intervals['folders_not_moved'])
    counted('- Dates and times not kept in moved patient folders', intervals and intervals['values_not_kept'])
    counted('- References in registrations to objects not in the output', report.get('registration_references', {}).get('not_in_output'))
    counted('- Registrations without frame (a frame of reference that no written image or dose has)', report.get('registrations_without_frame'))
    if len(lines) == before:
        lines.append('- None recorded.')
    audit = report['self_audit']
    lines += ['', 'CHECKS AND LIMITS', f"- Check of the written DICOM files: {audit['result']}, {plural(audit['files_audited'], 'file')}."]
    if sidecars:
        lines.append(f"- Check of the written JSON sidecars: {coverage['result']}, {plural(coverage['files_audited'], 'file')}.")
    lines += ['- Not checked: text inside the images, faces and anatomy, and whether kept labels or coded values can identify someone.',
              '- This is pseudonymization. Patient folder numbers are in the output; whoever holds the list behind them can link the data '
              'to patients.']
    if numbered := report.get('record_numbers_accepted'):
        lines.append(f"- {plural(numbered, 'patient folder is', 'patient folders are')} named with numbers that their files record, "
                     'such as the patient ID. These numbers are in the output.')
    lines.append('- Not certified as conforming to a DICOM de-identification profile.')
    return '\n'.join(lines) + '\n'

class BatchError(Exception):
    def __init__(self, message, *, cancelled=False, cleanup_failed=False, staging_path=None, output_published=False,
                 output_issue=None, required_bytes=None, available_bytes=None, blocked=None):
        super().__init__(message)
        self.cancelled = cancelled
        self.cleanup_failed = cleanup_failed
        self.staging_path = staging_path
        self.output_published = output_published
        self.output_issue = output_issue
        self.required_bytes = required_bytes
        self.available_bytes = available_bytes
        self.blocked = blocked      # for the error event: scan()'s value-free account of what it cannot accept and what can be left out


FILE_PROBLEMS = {
    'unsupported': 'An unsupported type of file was found. This version accepts MR, CT, RTSTRUCT, RT Dose, RT Plan and registration files only.',
    'raw_data': 'A file without an image was found, such as raw data, a scanner protocol or a document. Such files are always left out.',
    'screen_capture': 'A screen capture or a dose or protocol page was found. Its picture can show the name of the patient. Remove it before retrying.',
    'compression': 'An image is compressed in a way that this version does not accept. Export it again uncompressed or as JPEG, JPEG-LS, JPEG 2000 or RLE.',
    'incomplete': 'A DICOM file is incomplete: it ends early, has a gap, or holds less image data than its size requires. Copy or export it again before retrying.',
    'no_image': 'An image or dose file holds no readable image data. Export it again or remove it before retrying.',
    'surplus': 'An image or dose file holds more image frames than it declares. Correct or export it again, or remove it before retrying.',
    'unreadable': 'A DICOM file could not be read. Repair or remove the malformed input before retrying.',
    'identifiers': 'A DICOM file lacks a valid required class, instance, study or series UID.',
    'transfer_syntax': 'A DICOM file lacks a valid transfer syntax. Repair the input before retrying.',
    'no_header': 'A DICOM file lacks the DICOM file header. Export it again as DICOM files (Part 10).',
    'burned_in': 'Burned-in annotations are declared. Review and clean the image content before retrying.',
    'overlay': 'An overlay was found. Review and remove potentially identifying overlays before retrying.',
}


KEY_UNREADABLE = ('The project key file cannot be read, or it is not a project key of this app. Choose the file that you used '
                  'for the earlier batches.')
KEY_INSIDE = 'The project key must be stored outside the input and output folders.'
KEY_EXISTS = 'A file with this name already exists. It was not changed. Choose a new name for the project key.'
KEY_NOT_CREATED = 'The project key file could not be created. Check the folder and its permissions.'


class FileProblem(BatchError):
    """One file that cannot be processed. scan() collects these so that a batch is reported in one pass."""
    def __init__(self, kind, dataset=None):
        super().__init__(FILE_PROBLEMS[kind])
        self.kind = kind
        self.dataset = dataset      # what could be read, used only to mask that patient's name and ID in messages


CANCELLED = 'Processing was cancelled. No completed output was published.'
PROCESSING_FAILURE = ('Processing failed. Check input integrity, output permissions and available '
                      'disk space; no completed output was published.')
CHECK_FAILURE = 'The check could not be completed.'


def output_error(error):
    """Classify only errors from a known destination operation; never source reads."""
    if error.errno in {errno.ENOSPC, errno.EDQUOT}:
        issue = 'space'
        message = 'The output location ran out of available space or its storage quota was reached. Free space or choose another output location, then retry.'
    elif error.errno in {errno.EACCES, errno.EPERM, errno.EROFS}:
        issue = 'permissions'
        message = 'The output location cannot be written to. Check its permissions or choose another writable output location, then retry.'
    elif error.errno in {errno.ENOENT, errno.ENOTDIR, errno.ENODEV, errno.ENXIO, errno.ESTALE, errno.EIO}:
        issue = 'unavailable'
        message = 'The output location could not be accessed. Check that it is available or choose another output location, then retry.'
    elif error.errno == errno.EEXIST:
        issue = 'conflict'
        message = 'The output folder already exists. Choose a new output folder, then retry.'
    else:
        issue = 'unknown'
        message = 'The output location could not be used. Check the location or choose another writable output location, then retry.'
    return BatchError(message + ' No completed output was published.', output_issue=issue)


def original_error(error):
    """The error the library caught and raised again as a new one of the same class, without its number or our fields."""
    while type(error.__cause__) is type(error):
        error = error.__cause__
    return error


def destination_operation(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except OSError as error:
        raise output_error(original_error(error)) from None
    except BatchError as error:         # Cancel while the library was writing
        raise original_error(error) from None


def lies_in(path, folder):
    """Whether a resolved path is a folder or lies in it. On most Mac disks Batch and batch are the same folder."""
    for place in (path, *path.parents):
        if place == folder:
            return True
        try:
            if os.path.samefile(place, folder):
                return True
        except OSError:         # one of them does not exist yet
            pass
    return False


def read_project_key(path, source, destination):
    """The key of --project-key. Its file must not be read as input, nor be delivered with the output."""
    try:
        place = Path(path).absolute().resolve()
        if lies_in(place, source) or lies_in(place, destination):
            raise BatchError(KEY_INSIDE)
        return project_keys.read(path)
    except (OSError, ValueError):
        raise BatchError(KEY_UNREADABLE) from None


def create_project_key(path):
    try:
        project_keys.create(path)
    except FileExistsError:
        raise BatchError(KEY_EXISTS) from None
    except (OSError, ValueError):
        raise BatchError(KEY_NOT_CREATED) from None


def approximate_storage(value):
    # Use a human-readable estimate; events retain the original byte counts.
    for unit, scale in [('TiB', 1024 ** 4), ('GiB', 1024 ** 3), ('MiB', 1024 ** 2)]:
        if value >= scale:
            return f'{value / scale:.1f} {unit}'
    return f'{value} bytes'


class Cancellation:
    """Defer cancellation across atomic publication and while recovering a failed batch."""
    def __init__(self):
        self.deferred = False
        self.requested = False

    def cancel(self, _signum=None, _frame=None):
        self.requested = True
        if not self.deferred:
            raise BatchError(CANCELLED, cancelled=True)

    def check(self):
        """Cancel now if a request was lost, because a library caught the error that cancel() raised inside it."""
        if self.requested and not self.deferred:
            raise BatchError(CANCELLED, cancelled=True)

    def watched(self, progress):
        """The same progress function, with a check before each event."""
        def checked(event, **values):
            self.check()
            progress(event, **values)
        return checked

    def begin_publication(self):
        # The boundary starts before rename: an interrupt cannot split a successful
        # rename from its complete event. A request already received still cancels.
        self.deferred = True
        if self.requested:
            raise BatchError(CANCELLED, cancelled=True)


class StagingOwnershipError(OSError):
    pass


class StagingMissingError(StagingOwnershipError):
    pass


def remove_companions(staging):
    """Remove the \"._\" files in which macOS keeps extended attributes on drives without them, such as exFAT."""
    for root, folders, files in os.walk(staging):
        for name in files:
            path = Path(root) / name
            if name.startswith('._') and name[2:] in {*files, *folders} and _read_header(path, 4) == APPLEDOUBLE:
                path.unlink()


def publish(staging, destination):
    """Give the finished folder its name. Never replaces anything but, on some drives, an empty folder made in the same moment."""
    if sys.platform == 'darwin':
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renamex_np(os.fsencode(staging), os.fsencode(destination), 4) == 0:     # RENAME_EXCL
            return
        problem = ctypes.get_errno()
        if problem not in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOSYS}:
            raise output_error(OSError(problem, 'Output publication failed.')) from None
        # exFAT, FAT32 and some network drives have no exclusive rename. A plain one fails if there is a folder with
        # anything in it, or a file.
    destination_operation(os.rename, staging, destination)


def remove_staging(staging, identity):
    """Remove only the directory created by this operation, never a replacement."""
    try:
        current = staging.lstat()
    except FileNotFoundError:
        if identity is None:
            return
        # A drive that was detached, or a renamed output parent, takes the folder out of reach without removing anything.
        raise StagingMissingError('The staging directory could not be found.') from None
    if (current.st_dev, current.st_ino) != identity or not stat.S_ISDIR(current.st_mode):
        raise StagingOwnershipError('The staging directory was replaced.')
    shutil.rmtree(staging)


@dataclass
class Record:
    path: Path
    patient: str
    series: tuple
    sop: str
    identity: str
    signature: tuple
    estimated_output_bytes: int | None = None
    # What the labels of this file must not hold: shared by all files of the patient folder.
    words: patient_words.PatientWords | None = None
    loses_diffusion: bool = False       # holds diffusion values only in private attributes that are removed
    loses_slice_count: bool = False     # a mosaic image that does not say in a safe place how many slices it holds
    timing: tuple | None = None         # what timed_frames() read, until the patient folder is closed
    loses_time_step: bool = False       # an image of a series whose time step cannot be learned from what stays
    clears_unused_bits: bool = False    # holds data above the stored bits, which is removed
    keeps_unused_bits: bool = False     # holds such data, which stays because the header cannot be relied on
    number: float = math.inf            # InstanceNumber, for the order in the output
    left_out: bool = False      # takes part in the folder checks only; its UIDs, ID and name are '' if not readable
    accepted: bool = True       # False if it cannot be processed, for example because it is damaged


def partial_record(ds, path, patient, signature, known):
    """(Record, patient name) of a file that cannot be processed and is left out, as far as it could be read.

    known means that its patient's name and ID were read whole; otherwise they do not count.
    """
    def text(key):
        try:
            return str(ds.get(key) or '').strip()
        except Exception:       # damaged values
            return ''
    study, series, sop = (uid if valid_source_uid(uid) else '' for uid in map(text, ('StudyInstanceUID', 'SeriesInstanceUID', 'SOPInstanceUID')))
    identity, name = (text('PatientID'), text('PatientName')) if known else ('', '')
    return Record(path, patient, (study, series), sop, identity, signature, left_out=True, accepted=False), name


class LeaveOut:
    """What to leave out of the output on request, and what one scan then left out. Files without an image are always left out."""
    # file problem -> option
    KINDS = {'unsupported': 'unsupported', 'burned_in': 'annotated', 'overlay': 'annotated', 'screen_capture': 'annotated'}

    def __init__(self, kinds=(), patients=()):
        self.kinds, self.patients = frozenset(kinds), frozenset(patients)
        if not all(re.fullmatch(r'[0-9]{1,64}', name) for name in self.patients):
            raise BatchError('Name the patient folders to leave out by their numbers.')
        self.folders = {}       # patient folder from which nothing is written -> its DICOM files
        self.files = self.annotated = self.raw_data = self.sidecars = 0
        self.unsupported_types = Counter()
        self.companions = None  # after a scan: Companions, for files beside the images

    def __bool__(self):
        return bool(self.kinds or self.patients or self.raw_data or self.sidecars)

    def takes(self, problem_kind):
        return problem_kind == 'raw_data' or self.KINDS.get(problem_kind) in self.kinds

    def fields(self, *, folders=False):
        """For the events and the report. Only the scan event names the patient folders."""
        return dict(patient_folders=len(self.folders), files=self.files, unsupported_types=dict(self.unsupported_types),
                    annotated=self.annotated, raw_data=self.raw_data, sidecars=self.sidecars,
                    **({'patients': [{'id': name, 'files': files} for name, files in self.folders.items()]} if folders else {}))


def emit(event, **values):
    print(json.dumps(dict(event=event, **values)), flush=True)


def fingerprint(path):
    s = path.stat(follow_symlinks=False)
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)


INPUT_CHANGED = 'The input changed during scanning or processing. Keep input files unchanged and retry.'


def require_stable_input(path, signature):
    """Detect ordinary concurrent changes; this is not an atomic filesystem snapshot."""
    try:
        stable = not path.is_symlink() and fingerprint(path) == signature
    except OSError:
        stable = False
    if not stable:
        raise BatchError(INPUT_CHANGED)


def stable_read(path, signature):
    require_stable_input(path, signature)
    try:
        ds = checked_read(path)
    except Exception as error:
        if isinstance(error, BatchError) and error.cancelled:
            raise
        # Prefer actionable recovery when a concurrent change caused the read failure.
        # Preserve the original failure (including cancellation) if identity is stable.
        require_stable_input(path, signature)
        raise
    require_stable_input(path, signature)
    return ds


def _read_identity(info):
    # Content identity only. st_ctime and permission bits are deliberately
    # excluded: macOS changes them without touching file bytes (an iCloud
    # download clearing the dataless flag, extended attributes, chflags), so
    # comparing them rejects unchanged evicted iCloud inputs.
    return (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size,
            info.st_mtime_ns)


@contextmanager
def _regular_input(path, signature=None):
    """Pin a regular file while reading; reject ordinary path/content changes."""
    path = Path(path)
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode):
        raise BatchError('Symbolic links are not supported. Use a local copy of the input folders.')
    if not stat.S_ISREG(before.st_mode):
        raise BatchError(INPUT_UNREADABLE)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_CLOEXEC', 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        try:
            unchanged = _read_identity(path.lstat()) == _read_identity(before)
        except OSError:
            unchanged = False
        if not unchanged:
            raise BatchError(INPUT_CHANGED) from None
        raise
    try:
        opened = os.fstat(descriptor)
        actual_signature = (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
        if _read_identity(opened) != _read_identity(before) or (signature is not None and actual_signature != signature):
            raise BatchError(INPUT_CHANGED)
        stream = os.fdopen(descriptor, 'rb')
        descriptor = None  # The stream now owns closure, including exceptional exits.
        with stream:
            def unchanged():
                try:
                    stable = (_read_identity(os.fstat(stream.fileno())) == _read_identity(opened) and
                              _read_identity(path.lstat()) == _read_identity(opened))
                except OSError:
                    stable = False
                if not stable:
                    raise BatchError(INPUT_CHANGED)
            try:
                yield stream
            except BaseException as error:
                if not (isinstance(error, BatchError) and error.cancelled):
                    unchanged()
                raise
            else:
                unchanged()
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _read_header(path, size, signature=None):
    with _regular_input(path, signature) as stream:
        return stream.read(size)


APPLEDOUBLE = b'\x00\x05\x16\x07'      # the start of a "._" file
ALIAS_FOUND = ('A Finder alias was found in a patient folder. The files behind it are not read. '
               'Replace the alias with the files themselves, then retry.')
INPUT_UNREADABLE = 'Input files cannot be read. Check permissions and available local storage.'
UNCOMPRESSED_SYNTAXES = frozenset({
    pydicom.uid.ImplicitVRLittleEndian, pydicom.uid.ExplicitVRLittleEndian,
    pydicom.uid.DeflatedExplicitVRLittleEndian, pydicom.uid.ExplicitVRBigEndian,
})
REGISTRATION_CLASSES = (pydicom.uid.SpatialRegistrationStorage, pydicom.uid.DeformableSpatialRegistrationStorage)
# Other objects share these modality codes, so each is accepted only with its own classes.
OWN_CLASSES = {'RTDOSE': (pydicom.uid.RTDoseStorage,), 'RTPLAN': (pydicom.uid.RTPlanStorage,), 'REG': REGISTRATION_CLASSES}
RT_MODALITIES = shift_dates.RT_MODALITIES
MATRIX_TYPES = ('RIGID', 'RIGID_SCALE', 'AFFINE')
# Deformation vectors stay only in the grids of deformable registrations.
VECTOR_GRID = 0x00640009
PIXEL_KEYS = ('PixelData', 'FloatPixelData', 'DoubleFloatPixelData')
# Classes with the Enhanced General Equipment module, in which DeviceSerialNumber must have a value.
SERIAL_NUMBER_CLASSES = frozenset({
    pydicom.uid.EnhancedCTImageStorage, pydicom.uid.LegacyConvertedEnhancedCTImageStorage,
    pydicom.uid.EnhancedMRImageStorage, pydicom.uid.EnhancedMRColorImageStorage,
    pydicom.uid.LegacyConvertedEnhancedMRImageStorage, pydicom.uid.MRSpectroscopyStorage,
    pydicom.uid.DeformableSpatialRegistrationStorage})
# Objects that are nothing without their image or spectroscopy data. Private and secondary capture objects can
# legitimately come without.
PAYLOAD_KEYS = {
    **dict.fromkeys((
        pydicom.uid.CTImageStorage, pydicom.uid.EnhancedCTImageStorage, pydicom.uid.LegacyConvertedEnhancedCTImageStorage,
        pydicom.uid.MRImageStorage, pydicom.uid.EnhancedMRImageStorage, pydicom.uid.EnhancedMRColorImageStorage,
        pydicom.uid.LegacyConvertedEnhancedMRImageStorage), PIXEL_KEYS),
    pydicom.uid.MRSpectroscopyStorage: ('SpectroscopyData',),
}


SECONDARY_CAPTURES = frozenset(map(pydicom.uid.UID, (
    '1.2.840.10008.5.1.4.1.1.7', *(f'1.2.840.10008.5.1.4.1.1.7.{number}' for number in range(1, 5)))))
# The ImageType of pages that scanners store beside the images: screen captures, dose reports, protocols.
_PAGE = re.compile(r'(?:.*[ _])?(?:SCREEN[ _]?(?:SAVE|SHOT|CAPTURE)|DOSE[ _]?(?:INFO|REPORT)|PROT|PROTOCOL)(?:[ _].*)?|DOSE', re.IGNORECASE)


# Geometry and dose scaling. Other numbers that cannot be read are emptied, but an object without these misleads.
ESSENTIAL_NUMBERS = frozenset({
    'ImagePositionPatient', 'ImageOrientationPatient', 'PixelSpacing', 'ContourData', 'GridFrameOffsetVector',
    'DoseGridScaling', 'LeafJawPositions'})
# PixelPaddingValue, PixelPaddingRangeLimit, SmallestImagePixelValue and LargestImagePixelValue: pixel values that a header names.
PIXEL_VALUE_TAGS = (0x00280120, 0x00280121, 0x00280106, 0x00280107)


class _InputStream:
    """A pinned input that remembers whether its last read ran into the end of the file, and what it returned."""
    def __init__(self, stream):
        self.stream, self.cut = stream, None
        self.seek, self.tell = stream.seek, stream.tell

    def read(self, size=-1):
        data = self.stream.read(size)
        self.cut = data if len(data) < size else None
        return data


class MissingData(Exception):
    """A value is shorter than declared, or zeros stand where a sequence item, element or number should be."""


def zeros_read(ds):
    """Whether pydicom has read zeros as an element: tag (0000,0000) without a value."""
    return 0 in ds and not ds.get_item(0).value


def _read_sequence_item(stream, *args, _read=pydicom.filereader.read_sequence_item):
    """pydicom reads zeros as empty items and elements. An interrupted copy can leave a file of full size that ends in them."""
    start = stream.tell()
    zeros = stream.read(4) == b'\0\0\0\0'
    stream.seek(start)
    item = None if zeros else _read(stream, *args)
    if zeros or (item is not None and zeros_read(item)):
        raise MissingData
    return item


pydicom.filereader.read_sequence_item = _read_sequence_item


TEXT_VRS = frozenset({'LO', 'LT', 'PN', 'SH', 'ST', 'UC', 'UT'})        # those the character set applies to
_LATIN = {'iso8859', 'latin_1'}                                         # also used where no character set is declared


def mostly_fits(value, encoding):
    """Whether most characters beyond ASCII can be read in this encoding: a text that was cut, or that has a stray byte."""
    try:
        beyond = [char for char in value.decode(encoding, 'replace') if char > '\x7f']
    except LookupError:
        return False
    return beyond.count('\ufffd') * 2 <= len(beyond)


def text_encoding(value, declared):
    """The encoding in which to read a text that is not plain ASCII: the declared one, unless the bytes do not fit it.

    Many programs write UTF-8 or Latin-1 without saying so, or name another character set. A program that cuts a text
    after a number of bytes can leave a part of a character at its end.
    """
    value = value.rstrip(b' \0')                    # padding
    try:
        decoder = codecs.getincrementaldecoder('utf-8')()
        text = decoder.decode(value)                # a part of a character at the end is no error here
        utf8, cut = True, bool(decoder.getstate()[0])
    except UnicodeDecodeError:
        text, utf8, cut = '', False, False
    if utf8 and not cut and (declared in _LATIN or declared.startswith(('iso8859', 'iso_ir')) and declared != 'iso_ir_58' and
                             re.search(rb'[\x80-\x9f]', value)):
        # Bytes that by chance are valid UTF-8 do not spell a word in Latin-1. In the other ISO 8859 sets 80 to 9F are
        # control characters.
        return 'utf-8'
    if sum(char > '\u07ff' for char in text) > cut:
        # The remaining sets have two bytes per character, and most bytes fit them. UTF-8 has three for each Chinese,
        # Japanese or Korean one, a pattern that text in these sets practically never has from start to end.
        return 'utf-8'
    if declared in _LATIN and mostly_fits(value, 'utf-8'):
        return 'utf-8'
    try:
        value.decode(declared)
        return declared
    except (UnicodeDecodeError, LookupError):
        # Latin-1 has a character for every byte, so nothing is lost.
        return next((name for name in ('utf-8' if utf8 and not cut else declared, declared, 'utf-8') if mostly_fits(value, name)), 'iso8859')


# Sequences inside one another. No real object comes near it, and everything that walks a dataset calls itself once per level.
MAX_NESTING = 64


def _decode(ds, depth=0):
    """Convert every element, nested ones included. Returns whether a text was not in the declared character set."""
    misdeclared = False
    tags = list(ds.keys())
    if zeros_read(ds) and tags[-1] != 0:    # more elements behind the zeros
        raise MissingData
    for tag in tags:
        raw = ds.get_item(tag)
        if isinstance(raw, pydicom.dataelem.RawDataElement) and raw.length != 0xFFFFFFFF and len(raw.value or b'') < raw.length:
            raise MissingData
        element = ds[tag]
        if element.VR in ('DS', 'IS') and isinstance(raw.value, bytes) and b'\0' * 8 in raw.value.rstrip(b'\0'):
            raise MissingData
        if element.VR == 'SQ':
            if depth == MAX_NESTING:
                raise FileProblem('unreadable')
            for item in element.value:
                misdeclared |= _decode(item, depth + 1)
    return misdeclared or getattr(ds, 'misdeclared', False)


def _declare_utf8(ds, always=True):
    """Make a dataset and everything nested in it be written as UTF-8. Its texts have been decoded."""
    if always or 'SpecificCharacterSet' in ds:
        ds.SpecificCharacterSet = 'ISO_IR 192'
    for element in ds:
        if element.VR == 'SQ':
            for item in element.value:
                _declare_utf8(item, always=False)


def _read_dataset(stream):
    """Read and decode one whole DICOM file. Raises FileProblem if it is damaged or ends early."""
    recognized, parsed, missing = True, False, False
    try:
        with warnings.catch_warnings():
            # Compressed pixel data without its end marker: pydicom only warns and drops everything it has read.
            warnings.filterwarnings('error', message='End of file reached before delimiter')
            try:
                ds = pydicom.dcmread(stream)
            except pydicom.errors.InvalidDicomError:
                recognized = False
                stream.seek(0)
                ds = pydicom.dcmread(stream, force=True)
                recognized = all(ds.get(k) for k in ('SOPClassUID', 'SOPInstanceUID', 'StudyInstanceUID', 'SeriesInstanceUID'))
        parsed = True
        if not recognized or not len(ds):
            raise FileProblem('unreadable')
        # The last read looks for one more element: nothing means a whole file, a piece of a header means a cut one.
        # Zeros are padding.
        cut = stream.cut
        _decode(ds.file_meta)           # or a damaged element there fails later, without a file to name
        misdeclared = _decode(ds)
        if misdeclared:
            _declare_utf8(ds)
        if cut and any(cut):
            raise FileProblem('incomplete', ds)
        return ds
    except BatchError:
        raise
    except OSError as error:
        if error.errno is not None:     # storage or permissions, not this file's content
            raise
    except MissingData:
        missing = True
    except Exception:
        pass
    if recognized and not parsed and stream.cut is not None:    # it ran out while more was expected
        missing = True
    raise FileProblem('incomplete' if missing else 'unreadable', _read_header_part(stream))


def nests_too_deep(ds, levels=MAX_NESTING):
    """Whether sequences stand deeper inside one another than the limit. Never looks further than that."""
    for tag in list(ds.keys()):
        try:
            element = ds[tag]
            items = list(element.value) if element.VR == 'SQ' else None
        except Exception:
            continue
        if items is not None and (not levels or any(nests_too_deep(item, levels - 1) for item in items)):
            return True
    return False


def _read_header_part(stream):
    """The attributes before the pixel data of a damaged file, or None."""
    try:
        stream.seek(0)
        ds = pydicom.dcmread(stream, force=True, stop_before_pixels=True)
        return ds if len(ds) and not nests_too_deep(ds) else None
    except BatchError:
        raise
    except Exception:
        return None


def checked_read(path):
    try:
        with _regular_input(path) as stream:
            ds = _read_dataset(_InputStream(stream))
    except BatchError:
        raise
    except OSError:
        raise BatchError(INPUT_UNREADABLE) from None
    # Keep the path, not the closed stream, with the dataset.
    ds.filename, ds.buffer = os.fspath(path), None
    return ds


def image_bits(ds):
    """The size of the uncompressed image data that the dimensions ask for, or None if they are not usable."""
    try:
        return (int(ds.SamplesPerPixel) * int(ds.Rows) * int(ds.Columns) * int(ds.get('NumberOfFrames') or 1) *
                int(ds.BitsAllocated))
    except (AttributeError, TypeError, ValueError):
        return None


def stored_bits(ds, length):
    """image_bits, but two thirds of it for 4:2:2. length is that of the image data."""
    bits = image_bits(ds)
    if bits is None or ds.get('SamplesPerPixel') != 3 or '422' not in str(ds.get('PhotometricInterpretation')):
        return bits
    # One frame of exactly three whole samples per pixel is not 4:2:2, whatever its label says: cutting it would lose a third.
    if int(ds.get('NumberOfFrames') or 1) == 1 and length == (bits + 15) // 16 * 2:
        return bits
    return bits * 2 // 3


def _extended(data, width, bits, little, signed):
    """The words of data with everything above the stored bits set to zero, or to the sign if signed."""
    result, end = bytearray(data), len(data) // width * width
    offsets = range(width) if little else range(width - 1, -1, -1)      # from the lowest byte of a word to the highest
    top, sign = (bits - 1) // 8, 1 << (bits - 1) % 8
    mask, part = sign * 2 - 1, data[offsets[top]:end:width]
    result[offsets[top]:end:width] = part.translate(bytes(b & mask | (0xFF ^ mask if signed and b & sign else 0) for b in range(256)))
    fill = part.translate(bytes(0xFF if signed and b & sign else 0 for b in range(256)))
    for offset in offsets[top + 1:]:
        result[offset:end:width] = fill
    return bytes(result)


def unused_bits(ds, data):
    """(data without what stands above the stored bits, whether such data stays because the header cannot be relied on).

    The first is data itself if nothing changes. Data that is zero-filled or sign-extended throughout does not change.
    """
    allocated, stored, high, representation = (
        ds.get(key) for key in ('BitsAllocated', 'BitsStored', 'HighBit', 'PixelRepresentation'))
    if type(allocated) is not int or type(stored) is not int or allocated not in (8, 16, 24, 32, 64) or not 1 <= stored < allocated:
        return data, False      # there are no unused bits, or nobody can tell which they are
    little = ds.file_meta.TransferSyntaxUID != pydicom.uid.ExplicitVRBigEndian
    width, signed = allocated // 8, representation != 0
    cleared = _extended(data, width, stored, little, False)
    if cleared != data and signed:
        cleared = _extended(data, width, stored, little, True)
    if cleared == data:
        return data, False
    if allocated > 16 or type(high) is not int or high != stored - 1 or type(representation) is not int or representation not in (0, 1):
        return data, True
    low, top = (-(1 << stored - 1), (1 << stored - 1) - 1) if signed else (0, (1 << stored) - 1)
    for tag in PIXEL_VALUE_TAGS:
        if tag not in ds:
            continue
        # clean() empties one that is declared as binary data, so it cannot be relied on before that either.
        if split_vr(ds[tag].VR) & (BINARY_VRS | {'UN', 'SQ'}):
            return data, True
        value = ds[tag].value
        if signed and type(value) is int and value > 32767:
            value -= 65536
        # A value that the stored bits cannot hold: the header states too few of them, and the bits above belong to the values.
        if type(value) is not int or not low <= value <= top:
            return data, True
    return cleared, False


def pixel_bits(ds):
    """What cleaned_payload does about unused bits: (whether it clears them, whether it has to leave data there)."""
    data = ds.get('PixelData')
    if str(ds.file_meta.get('TransferSyntaxUID', '')) not in UNCOMPRESSED_SYNTAXES or not isinstance(data, bytes):
        return False, False
    bits = stored_bits(ds, len(data))
    if bits:
        data = data[:(bits + 15) // 16 * 2]
    cleared, left = unused_bits(ds, data)
    return cleared is not data, left


def cleaned_payload(ds):
    """What must change in the image data so that it holds nothing but the image: {tag: new value, or None to remove it}.

    Raises UnreadableImage if the structure of a compressed image cannot be followed.
    """
    changes, syntax = {}, str(ds.file_meta.get('TransferSyntaxUID', ''))
    if syntax in UNCOMPRESSED_SYNTAXES:
        for keyword in ('ExtendedOffsetTable', 'ExtendedOffsetTableLengths'):       # these describe compressed frames
            if keyword in ds:
                changes[pydicom.datadict.tag_for_keyword(keyword)] = None
        bits = image_bits(ds)
        for key in PIXEL_KEYS if bits else ():
            if key in ds and isinstance(ds[key].value, bytes):
                size = (stored_bits(ds, len(ds[key].value)) + 15) // 16 * 2
                if len(ds[key].value) > size:
                    changes[ds[key].tag] = ds[key].value[:size]
        if 'PixelData' in ds and isinstance(ds['PixelData'].value, bytes):
            tag = ds['PixelData'].tag
            data = changes.get(tag, ds.PixelData)
            cleared, _left = unused_bits(ds, data)
            if cleared is not data:
                changes[tag] = cleared
    elif syntax in image_data.SEARCHED and ds.get('PixelData'):
        table = ds.get('ExtendedOffsetTable') or b''
        starts = [int.from_bytes(table[at:at + 8], 'little') for at in range(0, len(table), 8)]
        size = int(ds.get('Rows') or 0) * int(ds.get('Columns') or 0)
        segments = int(ds.get('SamplesPerPixel') or 1) * ((int(ds.get('BitsAllocated') or 0) + 7) // 8)
        value = image_data.cleaned(ds.PixelData, syntax, int(ds.get('NumberOfFrames') or 1), starts, size, segments)
        if value is not ds.PixelData:
            changes[ds['PixelData'].tag] = value
    return changes


def without_image(ds):
    """Whether an MR or CT file is no image: a scanner protocol, a document, a report or other private data."""
    if ds.Modality not in ('MR', 'CT') or ds.SOPClassUID in PAYLOAD_KEYS or any(ds.get(key) for key in (*PIXEL_KEYS, 'SpectroscopyData')):
        return False
    # A class that DICOM defines and the size of an image: the image itself is missing. Makers use their own classes freely.
    return ds.SOPClassUID.is_private or not ds.get('Rows')


def in_patient(ds):
    """Whether an image has a place in the patient, as one that was made from others does; frames can have it one by one."""
    groups = [ds, *(ds.get('SharedFunctionalGroupsSequence') or ()), *(ds.get('PerFrameFunctionalGroupsSequence') or ())[:1]]
    places = [*groups, *(item for group in groups for keyword in ('PlanePositionSequence', 'PlaneOrientationSequence')
                         for item in group.get(keyword) or ())]
    return all(any(place.get(keyword) for place in places) for keyword in ('ImagePositionPatient', 'ImageOrientationPatient'))


def shows_page(ds):
    """Whether an MR or CT image is a picture of a screen, or a dose or protocol page, which usually show the patient's name."""
    if ds.Modality not in ('MR', 'CT'):
        return False
    if any(_PAGE.fullmatch(str(value).strip()) for value in value_list(ds.get('ImageType') or '')):
        return True
    return ds.SOPClassUID in SECONDARY_CAPTURES and str(ds.get('BurnedInAnnotation') or '').strip().upper() != 'NO' and not in_patient(ds)


def payload_problem(ds):
    """'no_image' if an image object has no image data, 'incomplete' if it has less than its dimensions need, 'surplus'
    if it has one more frame or several. A few bytes too many, or zeros, are padding, which is removed."""
    def payload(key):
        return ds[key].value if key in ds and split_vr(ds[key].VR) & BINARY_VRS else None
    keys = PAYLOAD_KEYS.get(str(ds.SOPClassUID))
    if ds.SOPClassUID == pydicom.uid.RTDoseStorage and ds.get('Rows'):
        keys = PIXEL_KEYS       # a dose object without a grid holds dose-volume histograms only
    if (ds.get('Modality') in ('MR', 'CT') and not keys and not ds.SOPClassUID.is_private and
            ds.SOPClassUID != pydicom.uid.RawDataStorage and (ds.get('Rows') or ds.SOPClassUID in SECONDARY_CAPTURES)):
        keys = PIXEL_KEYS       # such as a secondary capture
    if keys and not any(payload(key) for key in keys):
        return 'no_image'
    # Zeros after the last element are padding behind image data or a whole structure set. Elsewhere they may stand
    # where more of the object was.
    if zeros_read(ds) and not any(ds.get(key) for key in (*PIXEL_KEYS, 'SpectroscopyData', 'RTROIObservationsSequence')):
        return 'incomplete'
    if ds.file_meta.TransferSyntaxUID in UNCOMPRESSED_SYNTAXES:
        for data in filter(None, map(payload, PIXEL_KEYS)):
            bits = stored_bits(ds, len(data))
            if bits is None:
                continue        # without usable dimensions there is nothing to compare with
            if len(data) * 8 < bits:
                return 'incomplete'
            size, frame = (bits + 15) // 16 * 2, bits // int(ds.get('NumberOfFrames') or 1) // 8
            if len(data) > size and len(data) - size >= frame and any(data[size:]):
                return 'surplus'
    else:
        try:
            cleaned_payload(ds)
        except image_data.SurplusFrames:
            return 'surplus'
        except (image_data.UnreadableImage, TypeError, ValueError):
            return 'no_image'
    return None


def is_registration(ds):
    return ds.get('Modality') == 'REG' and ds.get('SOPClassUID') in REGISTRATION_CLASSES


def sequence_items(ds, keyword):
    """The items of a sequence; none if it is absent or is no sequence."""
    return list(ds[keyword].value or ()) if keyword in ds and ds[keyword].VR == 'SQ' else []


def deformation_grids(ds):
    """The grid items of a deformable registration, the only places for vectors."""
    if not is_registration(ds) or ds.SOPClassUID != pydicom.uid.DeformableSpatialRegistrationStorage:
        return []
    return [grid for item in sequence_items(ds, 'DeformableRegistrationSequence')
            for grid in sequence_items(item, 'DeformableRegistrationGridSequence')]


def finite_numbers(ds, keyword, count):
    """Whether an attribute holds exactly this many finite numbers, in a representation it allows."""
    if keyword not in ds:
        return False
    element = ds[keyword]
    values = value_list(element.value)
    return (len(values) == count and allowed_value(split_vr(element.VR), dictionary_vrs(element.tag), values) and
            all(isinstance(value, (int, float, Decimal)) and math.isfinite(value) for value in values))


def usable_matrix(ds):
    return (finite_numbers(ds, 'FrameOfReferenceTransformationMatrix', 16) and 'FrameOfReferenceTransformationMatrixType' in ds and
            ds['FrameOfReferenceTransformationMatrixType'].VR == 'CS' and ds.FrameOfReferenceTransformationMatrixType in MATRIX_TYPES)


def registration_problem(ds):
    """What is wrong with the content of a registration, or None. Only what cannot be used or judged is refused (PS3.3 C.20)."""
    if ds.SOPClassUID == pydicom.uid.SpatialRegistrationStorage:
        items = sequence_items(ds, 'RegistrationSequence')
        for item in items:
            found = [sequence_items(one, 'MatrixSequence') for one in sequence_items(item, 'MatrixRegistrationSequence')]
            if not found or not all(found) or not all(usable_matrix(matrix) for matrices in found for matrix in matrices):
                return 'unreadable'
        return None if items else 'unreadable'
    items = sequence_items(ds, 'DeformableRegistrationSequence')
    for item in items:
        matrices = ('PreDeformationMatrixRegistrationSequence', 'PostDeformationMatrixRegistrationSequence')
        if (not file_uid(item, 'SourceFrameOfReferenceUID') or
                any(keyword in item and item[keyword].VR != 'SQ' for keyword in (*matrices, 'DeformableRegistrationGridSequence')) or
                not all(usable_matrix(matrix) for keyword in matrices for matrix in sequence_items(item, keyword))):
            return 'unreadable'
        # An item without a grid is a registration without deformation. The vectors are not tested: NaN means undefined there.
        for grid in sequence_items(item, 'DeformableRegistrationGridSequence'):
            if not (finite_numbers(grid, 'GridDimensions', 3) and finite_numbers(grid, 'GridResolution', 3) and
                    finite_numbers(grid, 'ImagePositionPatient', 3) and finite_numbers(grid, 'ImageOrientationPatient', 6) and
                    all(isinstance(size, int) and size > 0 for size in grid.GridDimensions) and min(grid.GridResolution) > 0):
                return 'unreadable'
            vectors = grid[VECTOR_GRID] if VECTOR_GRID in grid else None
            if vectors is None or not vectors.value:
                return 'incomplete'
            if vectors.VR != 'OF' or not isinstance(vectors.value, bytes):
                return 'unreadable'
            size = 12 * math.prod(grid.GridDimensions)      # three 4-byte numbers for each point
            if len(vectors.value) != size:
                return 'incomplete' if len(vectors.value) < size else 'unreadable'
    return None if items else 'unreadable'


# The attributes from which the size of the image data follows.
DIMENSION_KEYS = ('Rows', 'Columns', 'NumberOfFrames', 'SamplesPerPixel', 'BitsAllocated', 'PlanarConfiguration')


def read_dimensions(ds):
    """Give each dimension a representation of the dictionary, or refuse the file.

    clean() empties a value in another representation, or one that is no number, and the image data would then be cut to
    fit what is left.
    """
    for keyword in DIMENSION_KEYS:
        if keyword not in ds:
            continue
        element = ds[keyword]
        known = dictionary_vrs(element.tag)
        if element.VR in known:
            if not allowed_value(split_vr(element.VR), known, element.value):
                raise FileProblem('unreadable', ds)
            continue
        right = pydicom.datadict.dictionary_VR(element.tag)
        text = '' if element.value is None else str(element.value).strip(' \0')
        found = re.fullmatch(r'\+?([0-9]{1,10})(?:\.0*)?', text)
        number = int(found[1]) if found else None
        if text and (number is None or number >= (1 << 16 if right == 'US' else 1 << 31)):
            raise FileProblem('unreadable', ds)
        ds[element.tag] = pydicom.dataelem.DataElement(element.tag, right, number)


def validate(ds):
    for key in ('SOPClassUID', 'SOPInstanceUID', 'StudyInstanceUID', 'SeriesInstanceUID'):
        value = ds.get(key)
        # The last three are always replaced, so a zero at the start of a component, as some devices write it, does no harm.
        uid = pydicom.uid.UID(str(value))       # without outer blanks
        if not value or not (valid_source_uid(uid) if key in OWN_UID_KEYS else uid.is_valid):
            raise FileProblem('identifiers', ds)
    raw = ds.SOPClassUID == pydicom.uid.RawDataStorage      # whatever its modality
    modality = str(ds.get('Modality', ''))
    if not raw and (modality not in POLICY['modalities'] or ds.SOPClassUID not in OWN_CLASSES.get(modality, (ds.SOPClassUID,))):
        raise FileProblem('unsupported', ds)
    # The transfer syntax is copied to the output, so it must be a UID and not other text.
    if getattr(ds, 'file_meta', None) is None or not valid_uid(str(ds.file_meta.get('TransferSyntaxUID', ''))):
        # A bare data set, without preamble and file meta group, is no damaged copy: copying it again does not help.
        bare = getattr(ds, 'preamble', b'') is None and not getattr(ds, 'file_meta', None)
        raise FileProblem('no_header' if bare else 'transfer_syntax', ds)
    if raw:     # left out, but a damaged one can mean that the whole copy or export failed
        raise FileProblem(payload_problem(ds) or 'raw_data', ds)
    read_dimensions(ds)
    if without_image(ds):
        raise FileProblem(payload_problem(ds) or 'raw_data', ds)
    if ds.file_meta.TransferSyntaxUID not in UNCOMPRESSED_SYNTAXES and ds.file_meta.TransferSyntaxUID not in image_data.SEARCHED:
        raise FileProblem('compression', ds)
    for element in ds.iterall():
        if element.keyword == 'BurnedInAnnotation' and 'YES' in str(element.value).upper():
            raise FileProblem('burned_in', ds)
        if 0x6000 <= element.tag.group <= 0x601E and not element.tag.is_private:
            raise FileProblem('overlay', ds)
        if element.keyword in ESSENTIAL_NUMBERS and not whole_list(element):
            raise FileProblem('unreadable', ds)
    if shows_page(ds):
        raise FileProblem('screen_capture', ds)
    problem = payload_problem(ds) or (registration_problem(ds) if modality == 'REG' else None)
    if problem:
        raise FileProblem(problem, ds)


# Patient-relative spatial identities, including nested RTSTRUCT/registration references.
# Synchronization/equipment frame identifiers do not imply patient-relative geometry.
PATIENT_FRAME_UID_KEYS = frozenset({
    'FrameOfReferenceUID', 'ReferencedFrameOfReferenceUID',
    'RelatedFrameOfReferenceUID', 'SourceFrameOfReferenceUID',
})
FRAME_COLLISION = ('The same patient frame of reference occurs in multiple patient folders. '
                   'Resolve the folder assignments before retrying.')


def uid_values(element):
    """The UID strings an element holds, whatever VR the file declares for it.

    Returns None if the value is not text (numbers or items under a UID tag), which cannot be mapped.
    """
    value, found = element.value, []
    if value is None:
        return found
    for item in value_list(value):
        if isinstance(item, bytes):
            item = item.decode('ascii', 'replace')
        elif not isinstance(item, (str, pydicom.valuerep.PersonName)):
            return None
        found.extend(part.strip(' \0') for part in str(item).split('\\'))
    return found


def file_uid(ds, keyword):
    """One of the UIDs of a file itself, as clean() maps it: without padding, whatever VR the file declares."""
    return str(ds.get(keyword) or '').strip(' \0')


def readable_elements(ds):
    """The elements of a damaged dataset, at every nesting level, whose values can be read."""
    for tag in list(ds.keys()):
        try:
            element = ds[tag]
            items = list(element.value or ()) if element.VR == 'SQ' else ()
        except Exception:
            continue
        yield element
        for item in items:
            yield from readable_elements(item)


OWN_UID_KEYS = frozenset({'SOPInstanceUID', 'SeriesInstanceUID', 'StudyInstanceUID'})


def linked_uids(ds, damaged=False):
    """What can link a file to others: (its patient-relative frames of reference, all UIDs it holds, these included).

    Every nesting level and attribute counts, except UIDs of classes and other definitions, and those DICOM itself defines.
    """
    frames, others = set(), set()
    for element in readable_elements(ds) if damaged else ds.iterall():
        if 'UI' in effective_vrs(element) and not preserves_uid(element.keyword):
            found = [uid for uid in uid_values(element) or () if uid and not (standard_uid(uid) and element.keyword not in OWN_UID_KEYS)]
            others.update(found)
            if element.keyword in PATIENT_FRAME_UID_KEYS:
                frames.update(found)
    return frames, others


def claim_patient_frames(frames, patient, owners):
    """For output verification. scan() describes the same problem in detail."""
    for uid in frames:
        if owners.setdefault(uid, patient) != patient:
            raise BatchError(FRAME_COLLISION)


# Folder-assignment reports name patient folder numbers and batch-relative locations so the files can be
# found in Finder, but never absolute paths or UIDs. Real exports often name subfolders and files after the
# patient, a record number, a date or a UID, so every subfolder name, file name and series label passes
# through redact() first. Names are compared in folded form (composed, accents and case removed), because
# HFS+ volumes store file names decomposed and exporters often drop accents or replace them with '_'.
CONFLICT_LIMIT = 5        # conflicts described in detail; any others are listed by folder number
MESSAGE_LINES = 15        # keeps the message readable in the app's error area
MASK = '…'
IDENTITY_KEYS = ('PatientName', 'PatientID', 'OtherPatientIDs', 'OtherPatientNames', 'PatientBirthName', 'AccessionNumber',
                 'ResponsiblePerson', 'InstitutionName', 'StationName', 'ReferringPhysicianName', 'PerformingPhysicianName', 'OperatorsName',
                 'NameOfPhysiciansReadingStudy', 'PhysiciansOfRecord', 'RequestingPhysician')
_SEPARATOR = re.compile(r'[\W_]+')
_DATE_OR_NUMBER = re.compile(
    r'\d+(?:\.\d+){2,}'                                   # UIDs and other dotted numbers
    r'|\d{4}[-_./ ]\d{1,2}[-_./ ]\d{1,2}'                 # 2025-03-17
    r'|\d{1,2}[-_./ ]\d{1,2}[-_./ ]\d{2,4}'               # 03.17.2025
    r'|\d{1,2}[-_. ]?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-_. ]?\d{2,4}'
    r'|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-_. ]?\d{1,2}[-_., ]+\d{2,4}'
    r'|\d{6,}',                                           # compact dates, times and record numbers
    re.IGNORECASE)


def name_terms(text):
    """The words of a source name or number, in every form in which a folder or file name is searched for them."""
    text = unicodedata.normalize('NFC', str(text))
    numbers = re.findall(r'[0-9]{5,}', text)            # a record number without its letters or leading zeros
    terms = {number.lstrip('0') if len(number.lstrip('0')) >= 5 else number for number in numbers}
    for form in {text, text.translate(patient_words.SPELL_OUT)}:
        terms.update(fold(form[start:end]) for start, end in words(form))
        for group in form.split('='):
            family, given, *_ = *(''.join(fold(part[start:end]) for start, end in words(part)) for part in group.split('^')), '', ''
            if family and given and max(len(family), len(given)) < 3:       # LI^NA written as LINA
                terms.update((family + given, given + family))
    return {term for term in terms if len(term) > 1}


def identifying(word, terms):
    """True if a folded word contains a source name/ID term, or is a fragment (3+ letters) of one."""
    fragment = len(word) >= 3 and not word.isdigit()
    for term in terms:
        # Short Latin terms (such as a two-letter surname) must match a whole word; CJK names have no separators.
        if word == term or ((len(term) >= 3 or not term.isascii()) and term in word) or (fragment and word in term):
            return True
    return False


def _mask(text, terms):
    """The text in composed (NFC) form and, for each character, whether it must be hidden."""
    text = unicodedata.normalize('NFC', str(text))
    hidden, named = [False] * len(text), [False] * len(text)
    for match in _DATE_OR_NUMBER.finditer(text):
        start, end = match.span()
        hidden[start:end] = [True] * (end - start)
    found = words(text)
    for index, (start, end) in enumerate(found):
        word = text[start:end]
        if any(identifying(fold(form), terms) for form in {word, word.translate(patient_words.SPELL_OUT)}):
            hidden[start:end] = named[start:end] = [True] * (end - start)
        # A number or short name may be written in groups: 123-456 for 123456.
        joined = fold(word)
        for first, stop in found[index + 1:index + 5]:
            joined += fold(text[first:stop])
            if joined in terms:
                hidden[start:stop] = named[start:stop] = [True] * (stop - start)
    # A one- or two-letter word between two name words is hidden too: an initial, or the rest of a name whose
    # accented letter an exporter replaced with '_' (GARC_A^JOS_).
    for (_, before), (start, end), (after, _) in zip(found, found[1:], found[2:]):
        if end - start <= 2 and named[before - 1] and named[after]:
            hidden[start:end] = [True] * (end - start)
    for match in _SEPARATOR.finditer(text):
        start, end = match.span()
        if 0 < start and end < len(text) and hidden[start - 1] and hidden[end]:
            hidden[start:end] = [True] * (end - start)
    return text, hidden


def redact(text, terms):
    """Mask words containing or forming part of a source name/ID, and anything shaped like a date, long number or UID."""
    text, hidden = _mask(text, terms)
    out, previous = [], False
    for flag, char in zip(hidden, text):
        if not flag:
            out.append(char)
        elif not previous:
            out.append(MASK)
        previous = flag
    return ''.join(out)


def lead(text, terms):
    """The folded hidden text a name starts with (such as a patient name and record number), or None. Never shown."""
    text, hidden = _mask(text, terms)
    if not hidden or not hidden[0]:
        return None
    return fold(text[:hidden.index(False)] if False in hidden else text)


_PUNCTUATION = ' _-,;:!?.\'"()[]{}@*/\\&#%`^+<=>|~$'


def finder_order(name):
    """Sorts names as macOS does: punctuation in its own order, numbers by value, letters without case or accents.

    Names equal in all that are sorted by their leading zeros, then by accents and case. macOS computes numbers in
    64 bits, so the long ones in UIDs overflow and are not in order of value.
    """
    runs = re.findall(r'\d+|\D', fold(name))
    order = [(1, int(run) % 2 ** 64, '') if run[0].isdecimal() else (2, 0, run) if run.isalpha()
             else (0, _PUNCTUATION.find(run) % 1000, run) for run in runs]
    return order, [len(run) for run in runs if run[0].isdecimal()], unicodedata.normalize('NFC', str(name)).swapcase()


def natural_order(name):
    """IM2 before IM10, and always the same order for the same names."""
    return finder_order(name), name


def instance_number(ds):
    try:
        number = float(ds.get('InstanceNumber'))
    except (TypeError, ValueError):
        return math.inf
    return number if math.isfinite(number) else math.inf


def ordinal(number):
    return f'{number}{"th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")}'


def join_words(items):
    items = [str(item) for item in items]
    return ', '.join(items[:-1]) + ' and ' + items[-1] if len(items) > 1 else ''.join(items)


def plural(count, noun, nouns=None):
    return f'{count} {noun if count == 1 else nouns or noun + "s"}'


FOLDERS_NAMED = 8       # in a sentence
FOLDERS_LISTED = 40     # in the list of all patient folders involved


def folder_list(folders, limit=FOLDERS_NAMED):
    folders = list(folders)
    if len(folders) > limit:
        return ', '.join(folders[:limit]) + f' and {len(folders) - limit} more'
    return join_words(folders)


def name_difference(names):
    """How differently recorded source patient names differ, described without showing any of them."""
    def components(name):
        groups = [[' '.join(part.split()) for part in group.split('^')] for group in str(name).split('=')]
        for group in groups:
            while group and not group[-1]:
                group.pop()
        while groups and not groups[-1]:
            groups.pop()
        return groups
    forms = [components(name) for name in names]
    if all(form == forms[0] for form in forms):
        return 'the names differ only in spaces or empty ^ components'
    folded = [[[fold(part) for part in group] for group in form] for form in forms]
    if all(form == folded[0] for form in folded):
        return 'the names differ only in capitalization or accents'
    if all(len(form) == 1 and len(form[0]) >= 2 and form[0][:2] == folded[0][0][:2] for form in folded):
        cased = '' if all(form[0][:2] == forms[0][0][:2] for form in forms) else ' and in capitalization or accents'
        return f'the names differ after the family and given names, such as a middle name, prefix or suffix{cased}'
    return 'the names are spelled differently'


SAME_UID_DIFFERS = ('Some files share an instance UID but differ: if the Finder finds a file of the same name, keep both. The next '
                    'check asks to compare them.')
DETAILS_DIFFER = 'The patient IDs or names in these folders differ, so the folders cannot be combined.'
SOURCE_FIRST = 'correct them in the source system first and export again'
MOVES_TRIED = 5         # a fix that moves files is looked for only if at most this many patient folders are involved


class FolderConflicts:
    """Collects folder-assignment problems while scan() walks the batch and explains them in one message.

    Seven problems stop a batch: one study in several patient folders, one source patient ID in several
    patient folders, more than one source patient ID or name inside one folder, the same SOP instance
    stored twice, one series in several patient folders, a file that refers to a file, series or study in
    another patient folder, and one patient frame of reference in several patient folders. The message reports the most fundamental of these in detail (folders,
    batch-relative locations, file counts, series and a suggested fix) and names the other problems briefly.

    A problem does not count if every patient folder involved is left out as a whole on request. If only some of
    them are, the others may hold files of the same patients.
    """

    def __init__(self, source, left_out=()):
        self.source = source
        self.left_out = frozenset(left_out)     # patient folders to be left out as a whole
        self.terms = set()      # folded fragments of source names and IDs, used only for masking
        self.named = set()      # folders in or below which a file named its patient
        self.unnamed = set()    # files that could not be read far enough for that, and the folders they are in
        self.series = {}        # series UID -> (modality, series number, description)
        self.studies = {}       # study UID -> {patient folder}
        self.ids = {}           # source PatientID -> {patient folder: [records]}
        self.names = {}         # source PatientName -> {patient folder: [records]}
        self.stored = {}        # SOP instance UID -> [records]
        self.duplicates = []    # (first record, repeated record)
        self.compared = {}      # two paths -> whether the files are the same
        self.parted = {}        # study or series UID -> {patient folder: [records]}
        self.frames = {}        # patient frame of reference UID -> {patient folder: [records]}
        self.references = []    # (record, the UIDs it names other than its own)
        self.mixed = {}         # patient folder -> ('id' or 'name', {source value: [records]})
        self.folder = []        # (record, PatientName) for the patient folder being walked
        self.unidentified = set()       # patient folders with a file without a patient ID
        self.shown = {}         # location of a file or folder -> its name, masked
        self.listings = {}      # folder -> the names Finder shows in it, in its order
        self.ranks = {}         # folder -> {name: (position in the folder, position in its group, group)}

    def learn(self, ds):
        """Remember the names and numbers in a dataset that must not be shown."""
        values = [value for key in IDENTITY_KEYS for value in value_list(ds.get(key) or '')]
        values += [item.get('PatientID') or '' for item in ds.get('OtherPatientIDsSequence') or ()]
        for value in values:
            self.terms.update(name_terms(value))
        # Exports name folders with these numbers too. As in labels, only long ones count: a study ID such as 10 hides nothing.
        for key in ('StudyID', 'AdmissionID', 'MedicalRecordLocator'):
            for value in value_list(ds.get(key) or ''):
                for number in re.findall('[0-9]{5,}', str(value)):
                    self.terms.update(name_terms(number))
        for key in ('ClinicalTrialSubjectID', 'ClinicalTrialSubjectReadingID'):
            for value in value_list(ds.get(key) or ''):
                value = unicodedata.normalize('NFC', str(value))
                for text in {value, value.split('^')[0]}:           # HN-012^^^HOSPITAL, as in labels
                    if sum(char.isdigit() for char in text) < 4:
                        continue
                    # Only the whole ID, so that the other words of an ID stay unless they are part of it. Four digits may be a setting or dose.
                    whole = ''.join(fold(text[start:end]) for start, end in words(text))
                    if not (len(whole) == 4 and whole.isdigit() and not int(whole) % 50):
                        self.terms.add(whole)
                    for number in re.findall('[0-9]{5,}', text):
                        self.terms.update(name_terms(number))

    def add(self, record, ds, name):
        self.learn(ds)
        self.enter(record, name, (str(ds.Modality), str(ds.get('SeriesNumber') or '').strip(),
                                  str(ds.get('SeriesDescription') or '').strip()))
        self.relate(record, ds)

    def relate(self, record, ds, damaged=False):
        """Note what else of the same patient a file names: frames of reference, and other files, series and studies."""
        frames, others = linked_uids(ds, damaged)
        for uid in frames:
            self.frames.setdefault(uid, {}).setdefault(record.patient, []).append(record)
        if others := others.difference(record.series, (record.sop,)):
            self.references.append((record, tuple(map(sys.intern, others))))     # many files name the same ones

    def vouch(self, location, known):
        """Note a file. known means that its patient's name and ID can be masked, in its location as well."""
        marked, levels = (self.named, len(location)) if known else (self.unnamed, len(location) + 1)
        marked.update(location[:level] for level in range(1, levels))

    def add_partial(self, record, ds, name, known):
        """Enter a file that cannot be processed, as far as it could be read. BlockedFiles.known() has learned from it."""
        try:
            modality, *label = (str(ds.get(key) or '').strip() for key in ('Modality', 'SeriesNumber', 'SeriesDescription'))
        except Exception:       # damaged values
            modality, label = '', ('', '')
        if not known:           # the label may hold a name that nobody has read
            label = '', ''
        self.enter(record, name, (modality if modality in POLICY['modalities'] or modality in TYPE_NAMES else '', *label), known)
        self.relate(record, ds, damaged=True)

    def enter(self, record, name, label, known=True):
        self.vouch(self.parts(record), known)
        study, series = record.series
        self.series.setdefault(series, label if series else ('', '', ''))       # '' stands for all unknown series
        if study:
            self.studies.setdefault(study, set()).add(record.patient)
        for uid in {study, series} - {''}:
            self.parted.setdefault(uid, {}).setdefault(record.patient, []).append(record)
        if record.sop:
            stored = self.stored.setdefault(record.sop, [])
            stored.append(record)
            first = stored[0]
            # Copies inside one patient folder do no harm if none of them is written.
            if first is not record and not (first.left_out and record.left_out and first.patient == record.patient):
                self.duplicates.append((first, record))
        self.folder.append((record, name))

    @staticmethod
    def name_form(name):
        """A patient name as it is compared: empty components at the end and extra blanks do not make another name."""
        groups = [[' '.join(part.split()) for part in group.split('^')] for group in name.split('=')]
        for group in groups:
            while group and not group[-1]:
                group.pop()
        while groups and not groups[-1]:
            groups.pop()
        return '='.join('^'.join(group) for group in groups)

    @staticmethod
    def name_count(names, one_id):
        """How many names these are. Under one patient ID capitals do not count: the output replaces the name anyway."""
        return len({name.lower() for name in names} if one_id else set(names))

    def close_folder(self, patient):
        entries, self.folder = [(record, self.name_form(name)) for record, name in self.folder], []
        for record, name in entries:
            if record.identity:
                self.ids.setdefault(record.identity, {}).setdefault(patient, []).append(record)
            if name:
                self.names.setdefault(name, {}).setdefault(patient, []).append(record)
        ids = {record.identity for record, _ in entries if record.identity}
        # Reports and captures often spell a name in their own way. If all files carry one patient ID, those left out
        # are not compared by name.
        same = all(record.identity for record, _ in entries)
        if not same:
            self.unidentified.add(patient)
        names = [name for record, name in entries if name and not (same and record.left_out)]
        if len(ids) > 1 or self.name_count(names, same and len(ids) == 1) > 1:
            grouping, groups, spelled = 'id' if len(ids) > 1 else 'name', {}, {}
            for record, name in entries:
                if grouping == 'name' and same and ids:     # capitals alone do not make another identity
                    name = spelled.setdefault(name.lower(), name)
                groups.setdefault(record.identity if grouping == 'id' else name, []).append(record)
            self.mixed[patient] = (grouping, groups)

    # -- Locations and series, always masked -----------------------------------------------------------
    def parts(self, record):
        return record.path.relative_to(self.source).parts

    def hidden(self, location):
        """True for a file or folder that may be named after a patient whose name nobody has read."""
        return location in self.unnamed and location not in self.named and not _PLAIN_NAME.fullmatch(location[-1])

    def masked(self, location):
        """The name of a file or folder as it can be shown."""
        if location not in self.shown:
            self.shown[location] = MASK if self.hidden(location) else redact(location[-1], self.terms)
        return self.shown[location]

    def listing(self, folder):
        """The names Finder shows in a folder, in its order. The folder is given as the parts of its location."""
        parent = self.source.joinpath(*folder)
        if parent not in self.listings:
            try:
                # Finder hides dot files (.DS_Store, AppleDouble companions), so they cannot be confused.
                names = [name for name in os.listdir(parent) if not name.startswith('.')]
                self.listings[parent] = sorted(names, key=lambda name: (finder_order(name), name))
            except OSError:
                self.listings[parent] = []
        return self.listings[parent]

    def rank(self, location):
        """(position in its folder, position in its group, group) of a file or folder, or None if Finder hides it.

        A group is all names in one folder that look the same once masked.
        """
        folder, name = location[:-1], location[-1]
        if folder not in self.ranks:
            groups = {}
            for other in self.listing(folder):
                groups.setdefault(self.masked((*folder, other)), []).append(other)
            within = {other: (position, group) for group in groups.values() for position, other in enumerate(group, 1)}
            self.ranks[folder] = {other: (position, *within[other]) for position, other in enumerate(self.listing(folder), 1)}
        return self.ranks[folder].get(name)

    def twins(self, location):
        """(level, position, group) for each part of a location that looks the same as a sibling once masked.

        The group of a hidden name is everything in its folder, since nothing tells what it looks like.
        """
        found = []
        for level in range(1, len(location)):
            part = location[:level + 1]
            if rank := self.rank(part):
                position, group = (rank[0], self.listing(part[:-1])) if self.hidden(part) else rank[1:]
                if len(group) > 1:
                    found.append((level, position, group))
        return found

    def tell_apart(self, location, level, position, group, like=None):
        """(hint, certain) telling one part of a location from look-alike siblings, without showing what was masked.

        like = (patient folder, folder locations of the same patient's files). Misfiled files usually carry that
        patient's name and record number at the start of their folder name, which the look-alikes do not.
        Otherwise the hint gives the position in name order, which is less certain.
        """
        name = location[level]
        if self.hidden(location[:level + 1]):
            return f'the {ordinal(position)} of {len(group)} items there, sorted by name', False
        kind = 'folders' if self.source.joinpath(*location[:level + 1]).is_dir() else 'files'
        if like:
            folder, references = like
            keys = {lead(part, self.terms) for reference in references for part in reference[1:]} - {None}
            if lead(name, self.terms) in keys and not any(lead(other, self.terms) in keys for other in group if other != name):
                return (f'of {len(group)} {kind} that look alike here, the one whose full name starts like the '
                        f'folder names in {folder}'), True
        return f'the {ordinal(position)} of {len(group)} {kind} that look alike here, sorted by name', False

    def locate(self, location, like=None):
        """(masked location, hint, certain). The hint tells look-alike folders or files apart."""
        if len(location) == 1:
            return f'directly inside {location[0]}', '', True
        shown = '/'.join([location[0]] + [self.masked(location[:level + 1]) for level in range(1, len(location))])
        hints = [self.tell_apart(location, *twin, like) for twin in self.twins(location)]
        return shown, '; '.join(hint for hint, _ in hints), all(certain for _, certain in hints)

    def where(self, location, like=None):
        shown, hint, _ = self.locate(location, like)
        return f'{shown} ({hint})' if hint else shown

    def clear(self, locations, like=None):
        """True if every location can be found without guessing: unique once masked, or told apart by like."""
        return all(self.locate(location, like)[2] for location in locations)

    def file_path(self, record, hint=True):
        return self.where(self.parts(record)) if hint else self.locate(self.parts(record))[0]

    def only(self, location, count, below=True):
        """True if a folder holds nothing but the given number of files, so that deleting them loses nothing else."""
        def stop(error):
            raise error
        found = 0
        try:
            for _, folders, files in os.walk(self.source.joinpath(*location), onerror=stop):
                # Finder's own files and the AppleDouble companions of files do not count.
                found += sum(name != '.DS_Store' and not (name.startswith('._') and name[2:] in files) for name in files)
                if not below:
                    folders.clear()
        except OSError:
            return False
        return found == count

    def by_location(self, records):
        groups = {}
        for record in records:
            groups.setdefault(self.parts(record)[:-1], []).append(record)
        return sorted(groups.items())

    def series_label(self, uid):
        modality, number, description = self.series[uid]
        number, description = redact(number, self.terms), redact(description, self.terms).strip()
        if len(description) > 40:
            description = description[:39].rstrip() + MASK
        label = (f'{modality} series {number}' if number else f'{modality} series').lstrip()
        return f'{label} "{description}"' if description else label

    def details(self, records, count=True):
        counts = {}
        for record in records:
            if record.series[1]:
                counts[record.series[1]] = counts.get(record.series[1], 0) + 1
        def order(uid):
            number = self.series[uid][1]
            return (int(number) if number.isascii() and number.isdigit() else float('inf'), self.series[uid][2])
        labels = {}             # identical labels (same modality, number and description) are merged
        for uid in sorted(counts, key=order):
            label = self.series_label(uid)
            labels[label] = labels.get(label, 0) + 1
        shown = [label if n == 1 else f'{n} {label}' for label, n in list(labels.items())[:2]]
        rest = sum(list(labels.values())[2:])
        if rest:
            shown.append(f'and {rest} more series')
        return ', '.join(([plural(len(records), 'file')] if count else []) + shown) or 'unknown series'

    def describe(self, records, like=None):
        """Where a group of files is, how many there are and which series, e.g. '60002/RT (1 file, RTSTRUCT series 1)'."""
        groups = self.by_location(records)
        details = self.details(records)
        if len(groups) == 1:
            shown, hint, _ = self.locate(groups[0][0], like)
            return f'{shown} ({details}; {hint})' if hint else f'{shown} ({details})'
        if len(groups) <= 3:
            return f'{join_words(self.where(location, like) for location, _ in groups)} ({details})'
        return f'{records[0].patient}, {len(groups)} locations ({details})'

    def bullet(self, records, label='', note='', like=None):
        return f'• {label}{self.describe(records, like)}{note}'

    def places(self, locations, like=None):
        """Prose form of locations: 'in 60002/RT and directly inside 60002'."""
        return join_words(self.where(location) if len(location) == 1 else f'in {self.where(location, like)}'
                          for location in locations)

    def same_content(self, first, again):
        """Whether two files are byte for byte the same. Equal UIDs do not show that: a corrected image can keep its UID."""
        pair = first.path, again.path
        if pair not in self.compared:
            same = first.signature[2] == again.signature[2]
            if same:
                with _regular_input(first.path, first.signature) as one, _regular_input(again.path, again.signature) as other:
                    while same and (block := one.read(1 << 20)):
                        same = block == other.read(1 << 20)
            self.compared[pair] = same
        return self.compared[pair]

    def differ(self, first, again):
        """Whether two files that can both be processed have the same UID but not the same content."""
        return first.accepted and again.accepted and not self.same_content(first, again)

    def copies_in(self, records, folder):
        """Those of the files that are byte for byte the same as a file that stays in a patient folder."""
        return [record for record in records
                if any(other is not record and other.patient == folder and other.accepted and self.same_content(other, record)
                       for other in self.stored.get(record.sop, ()))]

    def linked(self, *indexes):
        """[(patient folder, [records]) of each thing files have in common: study, series, frame of reference, reference or what indexes add]"""
        found = [folders.items() for index in (self.parted, self.frames, *indexes) for folders in index.values()]
        named = {}              # UID -> the files that name it
        for record, uids in self.references:
            for uid in uids:
                named.setdefault(uid, []).append(record)
        for uid, records in named.items():
            if owners := self.owners(uid):
                found.append([*owners.items(), *((record.patient, [record]) for record in records)])
        return found

    def same_person(self, records, target=''):
        """True if these files, moved into the target folder (or a new one), record at most one patient ID and one name."""
        moved = {id(record) for record in records}
        ids, names = ([value for value, found in index.items()
                       if target in found or any(id(record) in moved for files in found.values() for record in files)]
                      for index in (self.ids, self.names))
        one_id = len(ids) == 1 and target not in self.unidentified and all(record.identity for record in records)
        return len(ids) < 2 and self.name_count(names, one_id) < 2

    # -- The seven problems -----------------------------------------------------------------------------
    def split_report(self, split, records):
        files, folder_ids = {}, {}
        for record in records:
            if record.series[0] in split:
                files.setdefault(record.series[0], {}).setdefault(record.patient, []).append(record)
            if record.identity:
                folder_ids.setdefault(record.patient, {}).setdefault(record.series[0], set()).add(record.identity)
        studies = sorted(split, key=lambda study: (sorted(split[study]), str(files[study][min(files[study])][0].path)))
        single, blocks, unclear = len(studies) == 1, [], False
        # For several studies: whether files are marked as copies, whether some copies are not, and studies not to be moved.
        marked, unmarked, clash, held = False, False, False, []
        for number, study in enumerate(studies, 1):
            folders = files[study]
            def foreign(folder):
                # The study's source patient IDs appear nowhere else in this folder.
                ids = folder_ids.get(folder, {})
                others = set().union(*(values for key, values in ids.items() if key != study))  # noqa: B023 - closure runs inside its own loop iteration
                return bool(ids.get(study) and others and not ids[study] & others)  # noqa: B023 - closure runs inside its own loop iteration
            def weight(folder):
                # Hedged heuristic for the study's home: consistent patient ID, then images (not only RT files), then most files.
                return (not foreign(folder), any(self.series[r.series[1]][0] not in RT_MODALITIES for r in folders[folder]),  # noqa: B023 - closure runs inside its own loop iteration
                        len(folders[folder]))  # noqa: B023 - closure runs inside its own loop iteration
            ranked = sorted(folders, key=weight, reverse=True)
            home = ranked[0] if weight(ranked[0]) > weight(ranked[1]) else None
            unclear |= home is None
            clash |= any(self.differ(other, r) for group in folders.values() for r in group for other in self.stored.get(r.sop, ())
                         if other.patient != r.patient and other.patient == (home or other.patient))
            if home is None:
                lines = [] if single else [f'Study {number}, in {join_words(sorted(folders))} (unclear which folder is right):']
                lines += [self.bullet(folders[folder]) for folder in sorted(folders)]
                blocks.append((sorted(folders), lines))
                continue
            # Misfiled files are named like the home folder's files, which tells them from look-alike folders.
            like = (home, [self.parts(record)[:-1] for record in folders[home]])
            shown = self.describe(folders[home])
            lines = ([self.bullet(folders[home])] if single else
                     [f'Study {number} {"" if shown.startswith("directly") else "in "}{shown}, also in:'])
            strays = [folder for folder in sorted(folders) if folder != home]
            found, all_copies = [], True            # found: [(location, its files, those of them that are copies)]
            for folder in strays:
                groups = self.by_location(folders[folder])
                for index, (location, group) in enumerate(groups):
                    copied = self.copies_in(group, home)
                    found.append((location, group, copied))
                    all_copies &= len(copied) == len(group) and index < 3
                    if index >= 3:
                        unmarked |= bool(copied)
                        continue
                    note = ''
                    if len(copied) == len(group):
                        note = ' (a copy of a file in {})' if len(copied) == 1 else ' (copies of files in {})'
                        # Only a place that cannot be mistaken may be marked for deletion.
                        if not single and not self.clear([location], like):
                            note = ' (also in {})'
                    elif copied:
                        note = f' ({len(copied)} of them {"is a copy of a file" if len(copied) == 1 else "are copies of files"} in {{}})'
                    # The fix says to delete what is marked as copies only; other copies show up as duplicates later.
                    whole = len(copied) == len(group) and note != ' (also in {})'
                    marked |= whole
                    unmarked |= bool(copied) and not whole
                    lines.append(self.bullet(group, note=', likely misfiled' + note.format(home), like=like))
                if len(groups) > 3:
                    lines.append(f'• and {plural(len(groups) - 3, "more location")} in {folder}, also likely misfiled')
            blocks.append((sorted(folders), lines))
            stray_locations = [location for location, _, _ in found]
            few = len(stray_locations) <= 3
            # Never suggest deleting a folder the user cannot tell apart from a look-alike: the other one may be the patient's own.
            gone = [location for location, group, copied in found
                    if few and len(copied) == len(group) and self.clear([location], like)]
            moved = [record for location, group, _ in found if location not in gone for record in group]
            movable = self.same_person(moved, home)
            partial = [record for location, _, copied in found if location not in gone for record in copied]
            if not single and moved and not movable:
                held.append(number)
        if not single:
            headline = (f'Images from {len(studies)} studies are split across patient folders '
                        f'{folder_list(sorted(set().union(*split.values())))}.')
            combine = (' If a study\'s folders are the same person, combine them under one number instead.'
                       if all(self.alike(set(files[study])) for study in studies) else
                       ' Do not combine folders whose recorded patient IDs or names differ; correct them in the source system first.')
            fix = ('To fix: for each study, move the files marked "likely misfiled" into the folder named on that study\'s '
                   '"Study N" line. They are marked because they hold fewer of the study\'s files, only its RT files, '
                   'or a source patient ID that differs from the rest of their folder.'
                   + (' Do not move files marked "likely misfiled (copies of files in …)" or "(a copy of a file in …)": '
                      'delete them and keep all other files there.' if marked else '')
                   + (f' {"Other copies" if marked else "Copies"} are listed as duplicates at the next check.' if unmarked else '')
                   + (f' Do not move the files of stud{"y" if len(held) == 1 else "ies"} {join_words(held)}: the recorded patient '
                      f'IDs or names differ, so {SOURCE_FIRST}.' if held else '')
                   + combine
                   + (' Where nothing is marked, decide which patient the study belongs to.' if unclear else '')
                   + (f' {SAME_UID_DIFFERS}' if clash else '')
                   + ' Then choose Check Again.')
            return headline, blocks, None, fix, 'split studies'
        everyone = join_words(sorted(files[studies[0]]))
        headline = f'Patient folders {everyone} contain images from the same study.'
        if len(files[studies[0]]) > 3:
            everyone = 'these folders'
        why = 'One study must stay in one patient folder, or the output would link different patient numbers.'
        alike = self.alike(set(files[studies[0]]))
        differ = f'Do not combine {everyone}, because their recorded patient IDs or names differ; if they are the same person, {SOURCE_FIRST}.'
        clashing = f' {SAME_UID_DIFFERS}' if clash else ''
        if home is None:
            # Deleting is safe only if whichever folder is kept holds every one of these files.
            if all(len(self.copies_in(group, other)) == len(group)
                   for folder, group in folders.items() for other in folders if other != folder):
                combine = f'If {everyone} are the same person, also combine the folders under one number.' if alike else differ
                fix = (f'To fix: {everyone} hold copies of the same images. Keep them only in the folder of the patient they '
                       f'belong to and delete the other copies. {combine} Then choose Check Again.')
            elif self.same_person([record for group in folders.values() for record in group]):
                combine = 'If they are the same person, combine the folders under one number. Otherwise move' if alike else f'{differ} Otherwise move'
                fix = (f'To fix: decide which patient this study belongs to; {everyone} hold equal parts of it, so it is unclear. '
                       f'{combine} the study\'s files into the folder of the patient it belongs to.{clashing} Then choose Check Again.')
            else:
                fix = (f'To fix: decide which patient this study belongs to; {everyone} hold equal parts of it, so it is unclear. '
                       f'Their recorded patient IDs or names differ, so do not move or combine anything: {SOURCE_FIRST}. '
                       'Then choose Check Again.')
            return headline, blocks, why, fix, 'split studies'

        def there(locations):
            """(where the study's files at these stray locations are, whether nothing else is there)"""
            sizes = Counter(self.parts(record)[:-1] for folder in strays for record in folders[folder])
            # The patient's own subfolders are no reason to hesitate about files directly inside a patient folder.
            alone = all(self.only(location, sizes[location], below=len(location) > 1) for location in locations)
            where = self.places(locations, like) if len(locations) <= 3 else f'in {join_words(strays)}'
            return (where if alone and len(locations) <= 3 else f'of this study {where}'), alone

        delete = ''
        if gone:
            where, alone = there(gone)
            one = sum(len(group) for location, group, _ in found if location in gone) == 1
            delete = (f'delete the file{"" if one else "s"} {where}; {"it is a copy of a file" if one else "they are copies of files"} already in '
                      f'{home}.' + ('' if alone else ' Keep all other files there.'))
        combine = f'If {everyone} are the same person, also combine the folders under one number.' if alike else differ
        if not moved:
            fix = f'To fix: {delete} {combine} Then choose Check Again.'
        elif not movable:
            where, _ = there([location for location in stray_locations if location not in gone])
            fix = (f'To fix: {delete}{" The" if delete else "the"} recorded patient IDs or names differ, so do not move the files '
                   f'{where} into {home}; {SOURCE_FIRST}. Then choose Check Again.')
        else:
            where, _ = there([location for location in stray_locations if location not in gone])
            # State every signal that favours the main folder, not only the one that decided it.
            reasons, foreigners = [], [f for f in strays if foreign(f)]
            if len(folders[home]) > max(len(folders[f]) for f in strays):
                reasons.append(f'{home} holds more of this study\'s files')
            elif weight(home)[1] and not all(weight(f)[1] for f in strays):
                reasons.append(f'{home} holds this study\'s images')
            if foreigners and not foreign(home):
                reasons.append(('they carry' if foreigners == strays else f'this study\'s files in {join_words(foreigners)} carry')
                               + ' a different source patient ID from the other files in '
                               + (join_words(foreigners) if len(foreigners) <= 3 else 'their folders'))
            if all_copies:
                reasons.append(f'they are copies of files already in {home}')
            reason = join_words(reasons) or f'{home} holds more of this study\'s files than {ranked[1]}'
            fix = f'To fix: move the files {where} into {home}. They most likely belong there, because {reason}.'
            if delete:
                fix += f' {delete[0].upper()}{delete[1:]}'
            # Copies in a place that also holds other files are named one by one, as far as that can be done.
            if partial and len(partial) <= 3 and self.clear([self.parts(record) for record in partial]):
                one = len(partial) == 1
                fix += (f' Do not move {join_words(self.file_path(record) for record in partial)}: delete {"it" if one else "them"}, '
                        f'because {"it is a copy of a file" if one else "they are copies of files"} already in {home}.')
            elif partial:
                fix += f' Copies of files already in {home} that are moved there are listed as duplicates at the next check.'
            combine = f'If {everyone} are the same person, combine the folders under one number instead.' if alike else differ
            fix += f'{clashing} {combine} Then choose Check Again.'
        return headline, blocks, why, fix, 'split studies'

    def shared_report(self, shared, records):
        files = {}
        for record in records:
            if record.identity in shared:
                files.setdefault(record.identity, {}).setdefault(record.patient, []).append(record)
        keys = sorted(shared, key=lambda value: sorted(shared[value]))
        blocks = []
        for value in keys:
            folders = sorted(files[value])
            lines = [] if len(keys) == 1 else [f'Same source patient ID in {join_words(folders)}:']
            blocks.append((folders, lines + [self.bullet(files[value][folder]) for folder in folders]))
        if len(keys) == 1:
            everyone = join_words(blocks[0][0])
            headline = f'Patient folders {everyone} contain images with the same source patient ID.'
            why = 'One source patient ID in more than one folder would give one person more than one patient number.'
            combine = ('combine the folders under one number' if self.alike(set(blocks[0][0])) else
                       f'do not combine the folders yet: their recorded patient names or IDs differ, so {SOURCE_FIRST}')
            fix = (f'To fix: if {everyone} are the same person, {combine}. If they are different '
                   'people, the source export gave two patients the same patient ID, so check the export. Then choose Check Again.')
        else:
            headline = (f'{len(keys)} source patient IDs each appear in more than one patient folder: '
                        f'{folder_list(sorted(set().union(*shared.values())))}.')
            why = None
            differ = ('' if all(self.alike(set(folders)) for folders, _ in blocks) else
                      f', but where their recorded patient names or IDs differ, {SOURCE_FIRST}')
            fix = (f'To fix: for each group, if its folders are the same person, combine them under one number{differ}; if they are '
                   'different people, the source export gave two patients the same patient ID, so check the export. '
                   'Then choose Check Again.')
        return headline, blocks, why, fix, 'shared patient IDs'

    def units(self, values, groups, links):
        """The identities of a folder in groups that cannot be moved apart: their files are linked, directly or in a chain."""
        owner = {id(record): value for value in values for record in groups[value]}
        joined = {value: {value} for value in values}
        for found in links:
            touched = [owner[id(record)] for _, records in found for record in records if id(record) in owner]
            for other in touched[1:]:
                if other not in joined[touched[0]]:
                    merged = joined[touched[0]] | joined[other]
                    joined.update(dict.fromkeys(merged, merged))
        units = []
        for value in values:
            if not any(value in unit for unit in units):
                units.append([other for other in values if other in joined[value]])
        return units

    def mixed_report(self, folders):
        labels = {}
        def label(grouping, value):
            if not value:
                return 'no patient ID' if grouping == 'id' else 'no patient name'
            return labels.setdefault((grouping, value), f'identity {len(labels) + 1}')
        def study_link(groups, unit):
            """'one' if the identities of a unit share one study, 'chain' if shared studies connect them, else ''."""
            studies = [{r.series[0] for r in groups[value] if r.series[0]} for value in unit if value]
            if set.intersection(*studies):
                return 'one'
            reached = studies.pop()
            while more := [found for found in studies if found & reached]:
                studies = [found for found in studies if not found & reached]
                reached = reached.union(*more)
            return '' if studies else 'chain'
        links = self.linked()
        found = {}              # folder -> (grouping, groups, elsewhere, named, values, units)
        for folder in folders:
            grouping, groups = self.mixed[folder]
            index = self.ids if grouping == 'id' else self.names
            elsewhere = {value: sorted(set(index.get(value, {})) - {folder}) for value in groups if value}
            # Keep the identity not found in any other folder, then the one with the most files.
            named = sorted(elsewhere, key=lambda value: (bool(elsewhere[value]), -len(groups[value])))
            values = named + ([''] if '' in groups else [])
            shared_id = grouping == 'name' and len({r.identity for records in groups.values() for r in records if r.identity}) == 1
            found[folder] = grouping, groups, elsewhere, named, values, [values] if shared_id else self.units(values, groups, links)

        def keeps(index, value, other):
            """True if another folder keeps this identity, so that its files can be moved there. index is what value is from."""
            if other not in found:
                return True
            _, groups, _, _, _, units = found[other]
            return any(id(record) in {id(r) for kept in units[0] for r in groups[kept]} for record in index.get(value, {}).get(other, ()))

        blocks, variants, likely, notes, headline, why, fix = [], [], [], [], '', None, ''
        for folder in folders:
            grouping, groups, elsewhere, named, values, units = found[folder]
            index = self.ids if grouping == 'id' else self.names
            what = 'patient name' if grouping == 'name' else 'patient ID'
            shared_id = grouping == 'name' and len({r.identity for records in groups.values() for r in records if r.identity}) == 1
            # One person recorded two ways. Moving files apart would only trade this stop for a shared-ID or split-study one.
            whole = next((unit for unit in units if set(named) <= set(unit)), None)
            study = 'one' if shared_id else study_link(groups, whole) if whole else ''
            if whole:
                variants.append(folder)
            if study:
                likely.append(folder)
            lines = [] if len(folders) == 1 else [f'In {folder}' + (' (likely one patient recorded two ways):' if study else ':')]
            limit = 10 if len(folders) == 1 else 4      # keeps a folder of many patients within the message's line budget
            rest = values[limit - 1:] if len(values) > limit else []
            for value in values[:len(values) - len(rest)]:
                note, like = '', None
                if value and (also := [other for other in elsewhere[value] if len(folders) == 1 or keeps(index, value, other)]):
                    note = f', also in {join_words(also)}'
                    like = (also[0], [self.parts(r)[:-1] for r in index[value][also[0]]])
                lines.append(self.bullet(groups[value], label=f'{label(grouping, value)}: ', note=note, like=like))
            if rest:
                lines.append(f'• and {len(rest)} more identities in {folder} '
                             f'({plural(sum(len(groups[value]) for value in rest), "file")})')
            blocks.append(([folder], lines))
            kind = 'IDs' if grouping == 'id' else 'names'
            linked = ('are linked to each other (one refers to another, or they share a study, series or frame of reference), '
                      f'so they cannot be moved apart: correct the {what} in the source system if they are one person, and '
                      'otherwise export them again for the right patient')
            if len(folders) == 1:
                headline = f'Patient folder {folder} contains images with {len(named)} different source patient {kind}'
            if whole:
                if len(folders) > 1:
                    if not study:
                        notes.append(f'In {folder}, the files {linked}.')
                    continue
                why = 'The app cannot tell whether differently recorded patient details belong to one person, so it stops.'
                if not study:
                    headline += '.'
                    fix = f'To fix: the files of these identities {linked}. Then choose Check Again.'
                    continue
                headline += (' under one source patient ID.' if shared_id else
                             ' in one study.' if study == 'one' else ' in shared studies.')
                detail = f' ({name_difference(named)})' if grouping == 'name' else ''
                blocked = ('the same ID would then be in two folders' if shared_id
                           else 'the study would then be split across folders')
                belong = ('share one source patient ID' if shared_id else
                          'belong to the same study' if study == 'one' else 'are connected through shared studies')
                fix = (f'To fix: these files {belong}, so they are most likely one person whose {what} was recorded '
                       f'differently{detail}. Moving files into another folder will not clear this, because {blocked}. Correct '
                       f'the {what} in the source system so all files match and re-export this patient'
                       + ('; if they are different people, correct the patient ID instead' if shared_id else '')
                       + '. Then choose Check Again.')
                continue

            def names_of(unit):
                return join_words(label(grouping, value) for value in unit)  # noqa: B023 - called only in this iteration
            def files_of(unit):
                return [record for value in unit for record in groups[value]]  # noqa: B023 - called only in this iteration
            together, moves, joint, new, after = [], [], [], [], []
            for unit in units:
                if len(people := [value for value in unit if value]) > 1:
                    if study_link(groups, unit):
                        together.append(f'{names_of(people)} share a study, so they are most likely one person whose {what} was '
                                        f'recorded differently: keep their files together and correct the {what} in the source '
                                        'system so that they match.')
                    else:
                        together.append(f'the files of {names_of(people)} {linked}.')
            if grouping == 'id':
                for value in named:
                    if not self.same_person(groups[value]):
                        after.append(f'The files of {label(grouping, value)} also record different patient names; {SOURCE_FIRST}.')
            for number, unit in enumerate(units):
                people = [value for value in unit if value]
                if not people:
                    continue
                targets = sorted(set().union(*(elsewhere[value] for value in people)))
                if len(folders) > 1:
                    targets = [other for other in targets if any(keeps(index, value, other) for value in people)]
                # A folder that is mixed itself will lose its other identities.
                fits = not targets or self.same_person(
                    files_of(unit) + [r for value in people for r in index[value].get(targets[0], ())] if targets[0] in found
                    else files_of(unit), '' if targets[0] in found else targets[0])
                move = ''
                if not fits:
                    after.append(f'{names_of(people).capitalize()} {"is" if len(people) == 1 else "are"} also in '
                                 f'{join_words(targets)}, but the recorded patient names or IDs differ, so {SOURCE_FIRST}.')
                elif not number:
                    if targets:
                        after.append(f'{names_of(people).capitalize()} {"is" if len(people) == 1 else "are"} also in '
                                     f'{join_words(targets)}: if that is the same person, combine {folder} and '
                                     f'{join_words(targets)} under one number.')
                elif targets:
                    target = (f'{targets[0]} (which already holds that patient)' if len(targets) == 1
                              else f'one of {join_words(targets)} (which already hold that patient)')
                    move = f'the {names_of(unit)} files into {target}'
                elif len(unit) == 1:
                    new.append(label(grouping, unit[0]))
                else:
                    move = f'the {names_of(unit)} files together into a new numeric folder'
                if move:
                    moves.append(move)
                    if number and len(unit) > 1:
                        joint.append(f'move {move}.')
            if len(folders) > 1:
                # The step for all folders moves identities one by one, so what must stay together is said here.
                notes += [f'In {folder}, {text[0].lower()}{text[1:]}' for text in together + joint + after]
                continue
            headline += '.'
            why = 'Every file in a patient folder receives that folder\'s number, so each folder must hold one patient.'
            if len(new) == 1:
                moves.append(f'the {new[0]} files into a new numeric folder')
            elif new:
                span = join_words(new) if len(new) <= 3 else f'{new[0]} to {new[-1]}'
                moves.append(f'the files of {span} each into a new numeric folder of its own')
            steps = together if together else ['give each identity its own numeric folder.'] if moves else []
            if moves:
                keep = f'Keep {names_of(units[0])} in {folder} and move {join_words(moves)}.'
                steps = [*steps, keep]
            steps += after
            if '' in groups:
                steps.append(f'Check which patient the files with {label(grouping, "")} belong to.')
            counts = Counter(location for unit in units for location in {self.parts(r)[:-1] for r in files_of(unit)})
            shared_places = [location for location in sorted(counts) if counts[location] > 1]
            if moves and shared_places:
                steps.append(f'The files {self.places(shared_places[:2])} are of more than one identity, so separate those files '
                             'by series first.')
            steps = [steps[0]] + [step[0].upper() + step[1:] for step in steps[1:]]
            fix = f'To fix: {steps[0][0].lower()}{steps[0][1:]} ' + ' '.join([*steps[1:], 'Then choose Check Again.'])
        if len(folders) > 1:
            headline = f'Patient folders {folder_list(folders)} each contain images with more than one source patient identity.'
            steps = []
            if likely:
                steps.append(f'In {join_words(likely)}, the files are most likely one patient whose details were recorded '
                             'differently; moving files will not clear this, so correct the patient details in the source system '
                             'and re-export.')
            steps += notes
            if len(variants) < len(folders):
                steps.append(('In the other folders' if variants else 'In each folder') + (', unless said otherwise above,' if notes else ',')
                             + ' keep the first identity listed and move each of the others into a new numeric folder of its own, or into '
                             'the "also in" folder that already holds that patient. An identity listed in several of these folders goes '
                             'into one folder only.')
            fix = 'To fix: ' + ' '.join(steps) + ' Then choose Check Again.'
            fix = fix[:8] + fix[8].lower() + fix[9:]
        return headline, blocks, why, fix, 'folders'

    def duplicate_report(self, duplicates):
        pairs = {}
        for first, again in duplicates:
            pairs.setdefault((self.parts(first)[:-1], self.parts(again)[:-1]), []).append((first, again))
        blocks, spare = [], []
        for (original, repeat), group in sorted(pairs.items()):
            first, again = group[0]
            differing = any(not self.same_content(*pair) for pair in group)
            images = len({id(pair[0]) for pair in group})     # one image can be stored more than twice
            series = self.details([r for pair in group for r in pair], count=False)
            # In a group the example only illustrates the pattern; the folders locate the files.
            example = f'{self.file_path(first, hint=False)} and {self.file_path(again, hint=False)}'
            if len(group) == 1:
                paths = f'{self.file_path(first)} and {self.file_path(again)}'
                # Look-alike file names carry a position hint in parentheses, so the series goes first.
                line = f'• {series}: {paths}' if paths != example else f'• {paths} ({series})'
            elif original == repeat:
                if images == len(group):
                    what = f'{len(group)} images {"have two files each" if differing else "are stored twice"}'
                elif images == 1:
                    what = f'1 image {"has" if differing else "is stored in"} {len(group) + 1} files'
                else:
                    what = f'{images} images {"have several files each" if differing else "are stored more than once"}'
                line = f'• {what} {self.places([original])} ({series}), for example {example}'
            else:
                theirs = 'a file' if images == 1 else 'files'
                what = f'have the UID{"" if images == 1 else "s"} of {theirs}' if differing else f'repeat {theirs}'
                line = (f'• {len(group)} files {self.places([repeat])} {what} {self.places([original])} ({series}), '
                        f'for example {example}')
            # A location holding nothing but these copies can simply be deleted, if it cannot be mistaken for another.
            for location, others in ((repeat, 0), (original, 1)) if original != repeat else ():
                # Every file there must be a copy of one that stays, byte for byte; a file can stand in several pairs.
                if (self.only(location, len({id(pair[1 - others]) for pair in group})) and self.clear([location])
                        and all(pair[others].accepted and self.same_content(*pair) for pair in group)):
                    spare.append(self.where(location) if len(location) > 1 else f'patient folder {location[0]}')
                    break
            blocks.append((sorted({first.patient, again.patient}), [line]))
        folders = sorted({r.patient for pair in duplicates for r in pair})
        unlike = [pair for pair in duplicates if not self.same_content(*pair)]
        if differing := len(unlike):
            where = f'Patient folder {folders[0]} contains' if len(folders) == 1 else f'Patient folders {folder_list(folders)} contain'
            if len(duplicates) == 1:
                headline = f'{where} two files with the same instance UID but different content.'
                fix = 'To fix: compare the two files and remove the wrong one'
            else:
                headline = (f'{where} {len(duplicates)} pairs of files with the same instance UID, '
                            f'{"all" if differing == len(duplicates) else differing} with different content.')
                fix = 'To fix: compare the files of each pair and remove the wrong one'
            fix += f', or export the images again if {"both" if len(duplicates) == 1 else "all"} are needed'
            # A file that cannot be processed is not compared and not deleted: moving it out loses nothing.
            if unusable := sum(not all(record.accepted for record in pair) for pair in unlike):
                out = 'move the file that cannot be processed' if unusable == 1 else 'move the files that cannot be processed'
                fix = f'To fix: {out} out of the batch' if unusable == differing else f'{fix}; {out} out of the batch'
            return headline, blocks, None, fix + '. Then choose Check Again.', 'duplicate groups'
        images = len({id(first) for first, _ in duplicates})
        twice = images == len(duplicates)
        if twice:
            what = 'the same image twice' if images == 1 else f'{images} duplicate images'
        else:
            what = f'the same image {len(duplicates) + 1} times' if images == 1 else f'{images} images that are each stored more than once'
        headline = (f'Patient folder {folders[0]} contains {what}.' if len(folders) == 1
                    else f'Patient folders {folder_list(folders)} contain {what}.')
        fix = ('To fix: remove one of the two copies' + (' of each image' if images > 1 else '') if twice
               else 'To fix: keep one copy of each image')
        if spare:
            fix += (f' ({join_words(spare[:3])} {"holds" if len(spare) == 1 else "hold"} only copies, so '
                    f'{"it" if len(spare) == 1 else "they"} can be deleted)')
        return headline, blocks, None, fix + ', then choose Check Again.', 'duplicate groups'

    def alike(self, folders):
        """True if patient folders could be one: together they hold at most one source patient ID and one name."""
        ids, names = ([value for value, found in index.items() if not folders.isdisjoint(found)] for index in (self.ids, self.names))
        return len(ids) < 2 and self.name_count(names, len(ids) == 1 and folders.isdisjoint(self.unidentified)) < 2

    def movable(self, records, target):
        """True if files can be moved into another patient folder without causing another folder problem."""
        moved = {id(record) for record in records}
        def within(folders):
            return any(id(record) in moved for _, found in folders for record in found)
        def elsewhere(folders):
            return any(id(record) not in moved for folder, found in folders if folder != target for record in found)
        return (not any(within(folders) and elsewhere(folders) for folders in self.linked(self.ids))
                and self.same_person(records, target))

    def noun(self, records):
        """What to call these files: 'structure set', or 'file' if they are of several kinds."""
        nouns = {FILE_NOUNS.get(self.series[record.series[1]][0], 'file') for record in records}
        return nouns.pop() if len(nouns) == 1 else 'file'

    def link(self, foreign):
        """(what refers, to what) for files that refer to others: ('structure set', 'images')."""
        targets = self.all_targets(foreign)
        noun = self.noun(targets)
        return self.noun([record for record, _ in foreign]), f'a {noun}' if len(targets) == 1 and noun != 'image' else f'{noun}s'

    def foreign_report(self, foreign):
        def own(record):        # what it refers to in its own folder
            found = self.targets(record.patient, [uid for uid in named[id(record)] if uid in self.stored])
            return f' and to {plural(len(found), self.noun(found))} in its own folder' if found else ''
        def line(what, verb, folders, note=''):
            places = [self.describe(self.targets(folder, folders[folder])) for folder in others[:3]]
            if len(others) > 3:
                places.append(plural(len(others) - 3, 'more folder'))
            if any(place.startswith('directly') for place in places):
                return f'• {what} {verb} to {things} {join_words(p if p.startswith("directly") else f"in {p}" for p in places)}{note}'
            return f'• {what} {verb} to {things} in {join_words(places)}{note}'
        named = {id(record): uids for record, uids in self.references}
        noun, things = self.link(foreign)
        groups = {}             # (folder of the files, *folders of what they refer to) -> [(record, {folder: UIDs})]
        for record, folders in sorted(foreign, key=lambda item: str(item[0].path)):
            groups.setdefault((record.patient, *sorted(folders)), []).append((record, folders))
        blocks = []
        for (patient, *others), found in sorted(groups.items()):
            # A whole series can refer to the same file, so images share a line.
            images = [item for item in found if self.noun([item[0]]) == 'image']
            single = [item for item in found if self.noun([item[0]]) != 'image'] if len(images) > 1 else found
            lines = [line(f'{self.file_path(record)} ({self.details([record], count=False)})', 'refers', folders, own(record))
                     for record, folders in single[:3]]
            if len(single) > 3:
                lines.append(f'• and {len(single) - 3} more in {patient}')
            if len(images) > 1:
                lines.append(line(self.describe([record for record, _ in images]), 'refer',
                                  {folder: {uid for _, folders in images for uid in folders[folder]} for folder in others}))
            blocks.append((sorted({patient, *others}), lines))
        drawn = (noun, things) == ('structure set', 'images')
        why = ('A structure set must be in the folder of the patient whose images it was drawn on, or the output would link '
               'different patient numbers.' if drawn else
               'Files that refer to each other must be in the folder of one patient, or the output would link different patient numbers.')
        again = (f'Otherwise export {{}} again with the right patient and {"images" if drawn else "references"}, or take {{}} out of the '
                 'batch. Then choose Check Again.')
        if len(groups) > 1:
            headline = (f'{len(foreign)} {noun}s refer to {things} in another patient folder: '
                        f'{folder_list(sorted(set().union(*groups)))}.')
            fix = ('To fix: if the folders on one line are the same person and their patient IDs and names do not differ, combine '
                   'them under one number. ' + again.format(f'the {noun}', 'it'))
            return headline, blocks, why, fix, 'groups'
        (patient, *others), found = next(iter(groups.items()))
        one = len(found) == 1
        article = 'An' if noun[0] in 'aeiou' else 'A'
        headline = (f'{f"{article} {noun}" if one else f"{len(found)} {noun}s"} in patient folder {patient} {"refers" if one else "refer"} '
                    f'to {things} in patient folder{"" if len(others) == 1 else "s"} {folder_list(others)}.')
        alike = things.removeprefix('a ').rstrip('s') == noun       # then the folder tells the two sides apart
        what, it = f'the {noun}{"" if one else "s"}{f" listed in {patient}" if alike else ""}', 'it' if one else 'them'
        single = things.startswith('a ')
        target = f'the {things.removeprefix("a ")}{f" listed in {join_words(others)}" if alike else ""}'
        steps = []
        if len(others) == 1 and self.movable([record for record, _ in found], others[0]):
            steps.append(f'If {what} {"belongs" if one else "belong"} to the patient in {others[0]}, move {it} there.')
        if len(others) < MOVES_TRIED and self.movable(self.all_targets(found), patient):
            steps.append(f'If {target} {"belongs" if single else "belong"} to the patient in {patient}, move {"it" if single else "them"} there.')
        if self.alike({patient, *others}):
            steps.append(f'If {folder_list(sorted({patient, *others}))} are the same person, combine the folders under one number.')
        if not steps:
            steps.append(DETAILS_DIFFER)
            again = again.replace('Otherwise export', 'Export')
        fix = ' '.join([*steps, again.format(what, it)])
        return headline, blocks, why, f'To fix: {fix[0].lower()}{fix[1:]}', 'groups'

    def series_report(self, series):
        return self.common_report(series, 'series', 'files of the same series', 'share series',
                                  'One series belongs to one patient. In one batch it would link different patient numbers.')

    def frames_report(self, frames):
        return self.common_report(frames, 'frame of reference', 'files with the same patient frame of reference',
                                  'share patient frames of reference',
                                  'A frame of reference belongs to one patient, or to a template that images were registered to. In one '
                                  'batch it would link different patient numbers.')

    def common_report(self, found, what, same, share, why):
        """A report on something that files in several patient folders have in common. found: UID -> {patient folder: [records]}."""
        groups = {}             # folders -> {folder: {id(record): record}}, so that a file counts once
        for folders in found.values():
            group = groups.setdefault(tuple(sorted(folders)), {})
            for folder, records in folders.items():
                group.setdefault(folder, {}).update((id(record), record) for record in records)
        files = {everyone: {folder: list(records.values()) for folder, records in group.items()} for everyone, group in sorted(groups.items())}
        blocks = []
        for everyone, group in files.items():
            lines = [] if len(files) == 1 else [f'Same {what} in {folder_list(everyone)}:']
            blocks.append((list(everyone), lines + [self.bullet(group[folder]) for folder in everyone]))
        again = 'Otherwise process these patients in separate batches. Then choose Check Again.'
        if len(files) > 1:
            headline = f'Patient folders {folder_list(sorted(set().union(*files)))} {share}.'
            fix = ('To fix: if the folders of a group are the same person and their patient IDs and names do not differ, combine them '
                   'under one number. ' + again)
            return headline, blocks, why, fix, 'groups'
        everyone, group = next(iter(files.items()))
        headline = f'Patient folders {folder_list(everyone)} contain {same}.'
        steps = []
        if len(everyone) <= MOVES_TRIED:
            for target in reversed(everyone):
                others = [folder for folder in everyone if folder != target]
                if self.movable([record for folder in others for record in group[folder]], target):
                    steps.append(f'If the files listed in {join_words(others)} belong to the patient in {target}, move them there.')
        if self.alike(set(everyone)):
            steps.append(f'If {folder_list(everyone)} are the same person, combine the folders under one number.')
        if not steps:
            steps.append(f'{DETAILS_DIFFER} If they are the same person, correct the patient details in the source system and export again.')
        fix = ' '.join([*steps, again])
        return headline, blocks, why, f'To fix: {fix[0].lower()}{fix[1:]}', 'groups'

    # -- What counts --------------------------------------------------------------------------------------
    def owners(self, uid):
        """{patient folder: [records]} of the file, series or study with this UID, as far as it is in the batch."""
        files = {}
        for record in self.stored.get(uid, ()):
            files.setdefault(record.patient, []).append(record)
        return {**self.parted.get(uid, {}), **files}

    def targets(self, folder, uids):
        """The files in a patient folder that these UIDs name. A study or series counts only if none of its files is named."""
        files = [record for uid in uids for record in self.stored.get(uid, ()) if record.patient == folder]
        known = {uid for record in files for uid in record.series}
        files += [record for uid in uids if uid not in known for record in self.parted.get(uid, {}).get(folder, ())]
        return list({id(record): record for record in files}.values())

    def all_targets(self, foreign):
        """The files that any of these files refers to. Files that name the same study are not worth a search each."""
        named = {(folder, frozenset(uids)) for _, folders in foreign for folder, uids in folders.items()}
        return list({id(record): record for folder, uids in named for record in self.targets(folder, uids)}.values())

    def foreign(self):
        """[(record, {other patient folder: [UIDs of the files, series and studies there that it refers to]})]"""
        found = []
        for record, uids in self.references:
            folders = {}
            for uid in uids:
                owners = self.owners(uid)
                if record.patient not in owners:    # otherwise a copy, a shared series or a split study is reported
                    for folder in owners:
                        folders.setdefault(folder, []).append(uid)
            if folders:
                found.append((record, folders))
        return found

    def open(self):
        """The problems that stop the batch, by kind."""
        def counts(folders):
            return not self.left_out.issuperset(folders)
        return dict(
            split={study: folders for study, folders in self.studies.items() if len(folders) > 1 and counts(folders)},
            mixed=sorted(folder for folder in self.mixed if counts([folder])),
            shared={value: set(folders) for value, folders in self.ids.items() if len(folders) > 1 and counts(folders)},
            duplicates=[pair for pair in self.duplicates if counts(record.patient for record in pair)],
            series={uid: folders for uid, folders in self.parted.items() if uid in self.series and len(folders) > 1 and counts(folders)},
            foreign=[(record, folders) for record, folders in self.foreign() if counts([record.patient, *folders])],
            frames={uid: folders for uid, folders in self.frames.items() if len(folders) > 1 and counts(folders)})

    def folders(self):
        """The patient folders involved in any of these problems that are not left out yet."""
        found = self.open()
        involved = [*found['split'].values(), found['mixed'], *found['shared'].values(), *found['series'].values(), *found['frames'].values(),
                    *([record.patient for record in pair] for pair in found['duplicates']),
                    *([record.patient, *folders] for record, folders in found['foreign'])]
        return set().union(*involved) - self.left_out

    # -- One message -------------------------------------------------------------------------------------
    def report(self, records):
        """(folders of the problem to describe, its report, notes on the other problems), or None if there are none."""
        split, mixed, shared, duplicates, series, foreign, frames = self.open().values()
        # Report the most fundamental problem in full. Problems it causes are not repeated.
        if split:
            report, covered = self.split_report(split, records), set().union(*split.values())
            mixed = [folder for folder in mixed if folder not in covered]
            shared = {value: folders for value, folders in shared.items() if not folders <= covered}
            duplicates = [(a, b) for a, b in duplicates if a.patient == b.patient or a.series[0] not in split]
        elif mixed:
            report, covered = self.mixed_report(mixed), set(mixed)
            shared = {value: folders for value, folders in shared.items() if len(folders - covered) > 1}
            mixed = []
        elif shared:
            report, covered = self.shared_report(shared, records), set().union(*shared.values())
            shared = {}
        elif duplicates:
            report, covered = self.duplicate_report(duplicates), {record.patient for pair in duplicates for record in pair}
            duplicates = []
        elif series:
            report, covered = self.series_report(series), set().union(*series.values())
        elif foreign:
            report, covered = self.foreign_report(foreign), set().union(*({record.patient, *folders} for record, folders in foreign))
            foreign = []
        elif frames:
            report, covered = self.frames_report(frames), set().union(*frames.values())
        else:
            return None
        foreign = [(record, folders) for record, folders in foreign if not {record.patient, *folders} <= covered]
        series, frames = ([folders for folders in {frozenset(folders) for folders in shared_by.values()} if not folders <= covered]
                          for shared_by in (series, frames))
        return covered, report, self.also_found(mixed, shared, duplicates, series, foreign, frames)

    def message(self, records):
        """Return one plain-text report of the batch's folder-assignment problems, or None if there are none."""
        if not (found := self.report(records)):
            return None
        folders, (headline, blocks, why, fix, noun), notes = found
        if gone := sorted(folders & self.left_out):
            why = ' '.join(filter(None, (why, f'Leaving out {folder_list(gone)} is not enough, because the other folders may hold '
                                              'files of the same patients.')))
        also = [f'Also found: {"; ".join(note for note, _ in notes)}. Choose Check Again after the fix above to see the details.'] if notes else []
        if more := self.not_shown(folders, notes):
            also.append(f'{more[0].upper()}{more[1:]}.')
        return self.compose(headline, blocks, why, fix, noun, ' '.join(also))

    def summary(self, records):
        """The problems in one sentence that names every folder involved, for a message about something else."""
        if not (found := self.report(records)):
            return None
        named, (headline, *_), notes = found
        text = '; '.join([headline.rstrip('.'), *(note for note, _ in notes)])
        return '; '.join(filter(None, (text, self.not_shown(named, notes)))) + '.'

    def not_shown(self, named, notes):
        """The folders involved that a headline on the folders in named and the notes do not show, in words."""
        if len(named) > FOLDERS_NAMED:
            return f'patient folders involved: {folder_list(sorted(self.folders()), FOLDERS_LISTED)}'
        more = self.folders().difference(named, *(folders for _, folders in notes))
        return f'also involved: {folder_list(sorted(more), FOLDERS_LISTED)}' if more else ''

    def also_found(self, mixed, shared, duplicates, series, foreign, frames):
        """[(a note on one kind of problem, the patient folders it names)]"""
        notes = []
        def note(text, found):
            found = sorted({tuple(sorted(folders)) for folders in found})
            notes.append((f'{text} ({"; ".join(join_words(folders) for folders in found[:3])}'
                          + (f'; and {plural(len(found) - 3, "more group")}' if len(found) > 3 else '') + ')',
                          set().union(*found[:3])))
        if mixed:
            notes.append((f'{folder_list(mixed)} {"holds" if len(mixed) == 1 else "each hold"} more than one source patient identity', set(mixed[:FOLDERS_NAMED])))
        if shared:
            note(f'{plural(len(shared), "source patient ID")} shared between folders', shared.values())
        if duplicates:
            folders = sorted({record.patient for pair in duplicates for record in pair})
            notes.append((f'duplicate images in {folder_list(folders)}', set(folders[:FOLDERS_NAMED])))
        if series:
            note('a series shared between folders', series)
        if foreign:
            noun, things = self.link(foreign)
            note(f'{plural(len(foreign), noun)} referring to {things} in another patient folder',
                 ({record.patient, *folders} for record, folders in foreign))
        if frames:
            note('a patient frame of reference shared between folders', frames)
        return notes

    @staticmethod
    def compose(headline, blocks, why, fix, noun, also=None):
        budget = MESSAGE_LINES - 2 - bool(why) - bool(also)
        shown = []
        for index, (_, lines) in enumerate(blocks):
            reserve = 1 if index + 1 < len(blocks) else 0
            if shown and (len(shown) == CONFLICT_LIMIT or sum(map(len, shown)) + len(lines) + reserve > budget):
                break
            if len(lines) > budget - reserve:       # only the first group can be that long
                lines = [*lines[:budget - reserve - 1], f'• and {len(lines) - (budget - reserve - 1)} more']
            shown.append(lines)
        text = [headline] + [line for lines in shown for line in lines]
        rest = blocks[len(shown):]
        if rest:
            separator = '; ' if any(len(folders) > 1 for folders, _ in rest) else ', '
            if len(rest) == 1:
                noun = noun[:-3] + 'y' if noun.endswith('ies') else noun[:-1]
            text.append(f'• and {len(rest)} more {noun}: ' + separator.join(join_words(folders) for folders, _ in rest[:6])
                        + (separator + MASK if len(rest) > 6 else ''))
        return '\n'.join(text + [line for line in (why, fix, also) if line])


# What a message calls the files of the supported types; any other file is a 'file'.
FILE_NOUNS = {'MR': 'image', 'CT': 'image', 'RTSTRUCT': 'structure set', 'RTPLAN': 'treatment plan', 'RTDOSE': 'dose file',
              'REG': 'registration'}
# What macOS and Windows store in folders and at the top of a disk, in capitals.
SYSTEM_ITEMS = frozenset({
    '.DS_STORE', '.LOCALIZED', 'ICON\r', '.SPOTLIGHT-V100', '.FSEVENTSD', '.TRASHES', '.TEMPORARYITEMS', '.DOCUMENTREVISIONS-V100',
    '.VOLUMEICON.ICNS', 'THUMBS.DB', 'DESKTOP.INI', '$RECYCLE.BIN', 'SYSTEM VOLUME INFORMATION'})
# Plain names for the modality codes a batch export is most likely to hold; any other code is 'other type'.
TYPE_NAMES = {
    'PT': 'PET', 'SR': 'structured report', 'RTPLAN': 'RT Ion Plan', 'RTIMAGE': 'RT Image',
    'RTRECORD': 'RT treatment record', 'SEG': 'segmentation', 'PR': 'presentation state',
    'KO': 'key image note', 'US': 'ultrasound', 'NM': 'nuclear medicine', 'CR': 'computed radiography',
    'DX': 'digital radiography', 'MG': 'mammography', 'XA': 'angiography', 'RF': 'fluoroscopy', 'SC': 'secondary capture',
    'DOC': 'document', 'ECG': 'ECG', 'RWV': 'real-world value map', 'FID': 'fiducials',
}
DICOMDIR_AT_ROOT = ('The batch folder contains a DICOMDIR file, the index of an exported disc. The numbered folders beside it are '
                    'usually the disc\'s own numbering, not patient numbers. Put each patient\'s files into a folder named with that '
                    'patient\'s number, move the DICOMDIR file out of the batch folder, then retry.')
# File names that say nothing about a patient: a number of at most four digits, alone or after a common export prefix,
# where a second number may follow. Two numbers with a year among them (IM1960_0102) could be a date.
_PLAIN_NAME = re.compile(r'(?:(?:IMAGE|IMG|IM|I|MR|CT|RS|RTSS|SLICE)[-_]?(?:0*[0-9]{1,4}'
                         r'|0*(?!(?:19|20)[0-9]{2}[-_])[0-9]{1,4}[-_]0*(?!(?:19|20)[0-9]{2}(?![0-9]))[0-9]{1,4})|0*[0-9]{1,4})'
                         r'(?:\.(?:dcm|dicom|ima|json))?', re.IGNORECASE)
PLACES_SHOWN = 3          # locations named for each kind of problem in the message
PLACES_LISTED = 5000      # and in the error event,
PLACES_BYTES = 4 << 20    # as far as they fit: the app reads lines of up to 8 MiB


@dataclass
class Place:
    """One location in a problem report."""
    text: str
    parts: tuple        # the location itself: patient folder, subfolders, file name
    folders: set        # the folders its files are in
    types: Counter      # modality code -> files; the code is None unless the type is the problem

    @property
    def files(self):
        return sum(self.types.values())

    def fields(self, kind):
        """This place in the error event. path is given only if nothing in the location had to be hidden."""
        path = '/'.join(self.parts)
        return dict(kind=kind, files=self.files, place=self.text, patient=self.parts[0],
                    **({'path': path} if path == self.text else {}), **({'types': self.types} if kind == 'unsupported' else {}))


@dataclass
class Blocked:
    """One file that cannot be processed."""
    location: tuple     # patient folder, subfolders, file name
    known: bool         # vouches for its own location: its patient's name and ID can be masked
    code: str | None    # modality code, if the type is the problem
    series: str         # SeriesInstanceUID, or ''
    option: str | None = None       # what leaves out this file alone, 'unsupported' or 'annotated'


class BlockedFiles:
    """Files that cannot be processed and patient folders without DICOM files, reported together in one message.

    A file that was read at least up to the patient's details lets redact() mask them. Any other file cannot vouch
    for its own location, so that is shown only where a readable file in the same folder makes it safe.
    """
    # kind -> (what is wrong with 1 file, with more files, what to do). Kinds with the same remedy share its text.
    AGAIN = 'Copy or export damaged files again, or move them out of the batch.'
    CLEAN = 'Clean images that have burned-in annotations or overlays, or move them out of the batch.'
    WORDING = {
        'unsupported': ('1 file is of an unsupported type', '{} files are of an unsupported type',
                        'Move files of an unsupported type out of the batch (this version accepts MR, CT, RTSTRUCT, RT Dose, RT Plan and registration files).'),
        'incomplete': ('1 file is incomplete', '{} files are incomplete', AGAIN),
        'no_image': ('1 image or dose file holds no readable image data', '{} image or dose files hold no readable image data', AGAIN),
        'surplus': ('1 image or dose file holds more image frames than it declares',
                    '{} image or dose files hold more image frames than they declare', AGAIN),
        'unreadable': ('1 file could not be read', '{} files could not be read', AGAIN),
        'identifiers': ('1 file lacks a valid required class, instance, study or series UID',
                        '{} files lack a valid required class, instance, study or series UID', AGAIN),
        'transfer_syntax': ('1 file lacks a valid transfer syntax', '{} files lack a valid transfer syntax', AGAIN),
        'no_header': ('1 file lacks the DICOM file header', '{} files lack the DICOM file header',
                      'Export files without the DICOM file header again as DICOM files (Part 10).'),
        'burned_in': ('Burned-in annotations are declared in 1 file', 'Burned-in annotations are declared in {} files', CLEAN),
        'overlay': ('An overlay was found in 1 file', 'An overlay was found in {} files', CLEAN),
        'screen_capture': ('1 image is a screen capture or a dose or protocol page', '{} images are screen captures or dose or protocol pages',
                           'Move screen captures and pages out of the batch: they can show the name of the patient.'),
        'compression': ('1 image is compressed in a way that is not accepted', '{} images are compressed in a way that is not accepted',
                        'Export such images again uncompressed or as JPEG, JPEG-LS, JPEG 2000 or RLE.'),
    }

    def __init__(self, conflicts):
        self.conflicts = conflicts
        self.files = {}         # kind -> [Blocked]
        self.folder = []        # (kind, Blocked) for the patient folder being walked
        self.kept_series = 0    # files not left out on request, because others of their series are written
        self.empty = []         # patient folders without any DICOM file but those without an image
        self.raw_only = set()   # those of them that hold such files
        self.beneath = {}       # folder -> DICOM files in and below it, accepted or not

    def __bool__(self):
        return bool(self.files or self.empty)

    def count(self, location):
        """Note one DICOM file."""
        for level in range(1, len(location)):
            self.beneath[location[:level]] = self.beneath.get(location[:level], 0) + 1

    def known(self, ds):
        """Learn what a file that cannot be processed must not show. True if its patient's name and ID were read whole."""
        try:
            if ds is None:
                return False
            # Elements come in the order of their tags: one beyond the patient's group shows that the name and ID
            # were read whole, not cut short.
            known = ('PatientName' in ds or 'PatientID' in ds) and any(tag.group > 0x0010 for tag in ds.keys())
            self.conflicts.learn(ds)
            return known
        except BatchError:
            raise
        except Exception:       # damaged values
            return False

    def add(self, problem, path):
        """Note one file of the patient folder being walked. Returns known()."""
        location, ds = path.relative_to(self.conflicts.source).parts, problem.dataset
        known = self.known(ds)
        code = str(ds.get('Modality', '')) if problem.kind == 'unsupported' else None
        if code == 'RTPLAN' and ds.SOPClassUID != pydicom.uid.RTIonPlanStorage:
            code = 'other'
        self.count(location)
        self.conflicts.vouch(location, known)
        self.folder.append((problem.kind, Blocked(
            location, known, code if code is None or code in TYPE_NAMES else 'other',
            file_uid(ds, 'SeriesInstanceUID') if problem.kind in LeaveOut.KINDS else '')))
        return known

    def close_folder(self, written, leave_out):
        """Leave out what was asked for among the files of the folder just walked. Returns how many still stop the batch.

        written holds the series UIDs of the folder's accepted files. A file goes alone only if nothing of its series
        is written: a series with a missing image looks complete. A file without an image always goes.
        """
        entries, self.folder, stopped = self.folder, [], 0
        for kind, file in entries:
            if kind == 'raw_data':
                leave_out.files += 1
                leave_out.raw_data += 1
                continue
            option = LeaveOut.KINDS.get(kind)
            if file.series not in written:
                file.option = option
            if file.option and option in leave_out.kinds:
                leave_out.files += 1
                if option == 'unsupported':
                    leave_out.unsupported_types[file.code] += 1
                else:
                    leave_out.annotated += 1
            else:
                self.files.setdefault(kind, []).append(file)
                self.kept_series += option in leave_out.kinds
                stopped += 1
        return stopped

    def can_leave_out(self, patients):
        """What would let the rest go on: files that can go alone, and patient folders with any other problem.

        A conflict takes all patient folders involved. patients holds the folders with accepted files.
        """
        files = [file for found in self.files.values() for file in found]
        alone = Counter(file.option for file in files)
        folders = {file.location[0] for file in files if not file.option}.union(self.empty, self.conflicts.folders())
        return dict(unsupported=alone['unsupported'], annotated=alone['annotated'],
                    patients=sorted(folders, key=finder_order), patients_left=len(set(patients) - folders))

    def place(self, location, known):
        """Where one file is, without showing what may identify its patient."""
        if known:
            return self.conflicts.where(location)
        folder = location[:-1]
        if folder not in self.conflicts.named and len(folder) > 1:
            return self.unread_folder(folder)
        inside = self.conflicts.where(folder) if len(folder) > 1 else folder[0]
        if self.conflicts.masked(location) == location[-1]:
            return f'{inside}/{location[-1]}'
        rank = self.conflicts.rank(location)
        if rank is None:
            return f'a hidden file in {inside}'
        return f'the {ordinal(rank[0])} of {plural(len(self.conflicts.listing(folder)), "item")} in {inside}, sorted by name'

    def unreadable(self, path):
        """Where a file or folder is that cannot be read. Nothing was read of it, so it does not vouch for its own name."""
        location = path.relative_to(self.conflicts.source).parts
        if len(location) == 1:
            return location[0]          # a patient folder, named with its number
        self.conflicts.vouch(location, False)
        self.conflicts.shown.clear()
        self.conflicts.ranks.clear()
        return self.place(location, False)

    def unread_folder(self, folder):
        while len(folder) > 1 and folder not in self.conflicts.named:
            folder = folder[:-1]
        inside = self.conflicts.where(folder) if len(folder) > 1 else folder[0]
        return f'a subfolder of {inside} where no file could be read'

    def places(self, kind):
        """[Place] of one problem. A folder stands for its files if every DICOM file in it has the problem."""
        files, beneath, found = self.files[kind], Counter(), {}
        for file in files:
            beneath.update(file.location[:level] for level in range(1, len(file.location)))
        for file in sorted(files, key=lambda file: [finder_order(part) for part in file.location]):
            location, known, code = file.location, file.known, file.code
            whole = next((location[:level] for level in range(1, len(location))
                          if beneath[location[:level]] == self.beneath[location[:level]] > 1), None)
            if whole is None:
                text = self.place(location, known)
            elif len(whole) == 1:
                text = whole[0]
            else:
                text = self.conflicts.where(whole) if whole in self.conflicts.named else self.unread_folder(whole)
            place = found.setdefault(text, Place(text, whole or location, set(), Counter()))
            place.folders.add(whole or location[:-1])
            place.types[code] += 1
        return list(found.values())

    def bullet(self, kind, places):
        total = len(self.files[kind])
        what = self.WORDING[kind][total > 1].format(total)
        if kind == 'unsupported':
            types = sum((place.types for place in places), Counter())
            names = [(TYPE_NAMES.get(code) or ('of other types' if len(types) > 1 else 'other type'), types[code])
                     for code in sorted(types, key=lambda code: (code == 'other', -types[code], code))]
            if len(names) > 5:
                names[4:] = [('of other types', sum(count for _, count in names[4:]))]
            what += f' ({", ".join(name if len(names) == 1 else f"{count} {name}" for name, count in names)})'
        shown, rest = [place.text for place in places[:PLACES_SHOWN]], places[PLACES_SHOWN:]
        if rest:
            folders = len(set().union(*(place.folders for place in rest)))
            shown.append(plural(sum(place.files for place in rest), 'more file') + (f' in {folders} folders' if folders > 1 else ''))
        return f'• {what}: {join_words(shown)}'

    def error(self, patients, also=None):
        """The BatchError for everything found, with one message of at most MESSAGE_LINES lines."""
        places = {kind: self.places(kind) for kind in self.WORDING if kind in self.files}
        lines, steps = [], list(dict.fromkeys(self.WORDING[kind][2] for kind in places))
        if places:
            folders = sorted({file.location[0] for files in self.files.values() for file in files}, key=finder_order)
            where = f'{len(folders)} patient folders' if len(folders) > 1 else f'patient folder {folders[0]}'
            lines.append(f'{plural(sum(map(len, self.files.values())), "file")} in {where} cannot be processed.')
            lines += [self.bullet(kind, places[kind]) for kind in places]
        without = sorted(set(self.empty) - self.raw_only, key=finder_order)
        for folders, verb, what in ((without, 'contain', 'no readable DICOM files.'),
                                    (sorted(self.raw_only, key=finder_order), 'hold', 'only files without an image, such as raw data, which are always left out.')):
            if folders:
                one = len(folders) == 1
                lines.append(('• ' if places or (without and self.raw_only) else '') + f'Patient folder{"" if one else "s"} {folder_list(folders)} '
                             f'{verb}{"s" if one else ""} {what}')
        if self.empty:
            steps.append('Add DICOM files to folders that have none, or move those folders out of the batch.' if not self.raw_only else
                         'Add images or RT files to folders that have none, or move those folders out of the batch.')
        if self.kept_series:
            lines.append(f'Not left out: {plural(self.kept_series, "file")} in series whose other images are kept, because those '
                         'series would look complete. Leave out the whole patient folder instead.')
        steps[0] = steps[0][0].lower() + steps[0][1:]
        lines.append('To fix: ' + ' '.join(steps) + ' Then choose Check Again.')
        if also:
            lines.append(f'Also found: {also[0].lower()}{also[1:]} Choose Check Again after the fix above to see the details.')
        problems = [(kind, place) for kind in places for place in places[kind]]
        listed, size = [], 0
        for kind, place in problems[:PLACES_LISTED]:
            fields = place.fields(kind)
            size += len(json.dumps(fields))
            if size > PLACES_BYTES:
                break
            listed.append(fields)
        return BatchError('\n'.join(lines), blocked=dict(
            blocked_files={kind: len(self.files[kind]) for kind in places},
            unsupported_types=Counter(file.code for file in self.files.get('unsupported', ())), empty_folders=len(self.empty),
            problems=listed, problems_not_listed=len(problems) - len(listed),
            **({'can_leave_out': self.can_leave_out(patients)} if patients else {})))


class Companions:
    """What a scan tells about files beside the images, such as JSON sidecars: whose they are, and where they are for a message."""
    # What a sidecar can say about its patient -> how patient_words.py takes it up
    KEYS = {'PatientName': 'name', 'PatientBirthName': 'name', 'OtherPatientNames': 'name', 'PatientID': 'id', 'OtherPatientIDs': 'id',
            'AccessionNumber': 'numbers', 'StudyID': 'numbers', 'PatientBirthDate': 'date', 'StudyDate': 'date', 'SeriesDate': 'date',
            'AcquisitionDate': 'date', 'AcquisitionDateTime': 'date', 'PatientAge': 'age', 'ReferringPhysicianName': 'staff',
            'PerformingPhysicianName': 'staff', 'OperatorsName': 'staff', 'OperatorName': 'staff', 'PhysicianName': 'staff'}

    def __init__(self, blocked, records, aside):
        self.blocked, self.conflicts = blocked, blocked.conflicts
        self.words = {record.patient: record.words for record in records}
        self.uids, self.ids = {}, {}            # value -> the patient folders whose files have it
        self.names = {name: set(folders) for name, folders in self.conflicts.names.items()}
        self.also_named = {patient: words.learned('name') for patient, words in self.words.items()}     # birth names and the like
        self.other_names = {}                   # (patient folder, name in a sidecar) -> whether it is another patient's name
        for record in (*records, *aside):
            for uid in filter(None, record.series):
                self.uids.setdefault(uid, set()).add(record.patient)
        for value, folders in self.conflicts.ids.items():
            self.ids.setdefault(self.plain_id(value), set()).update(folders)

    @staticmethod
    def plain_id(text):
        text = fold(text)
        return ''.join(text[start:end] for start, end in words(text)).lstrip('0')

    def learn(self, patient, document):
        """Note what a sidecar says about the patient, for the labels in the images and for messages."""
        for key, kind in self.KEYS.items():
            values = document.get(key)
            for value in filter(None, map(str, values if isinstance(values, list) else [values if values is not None else ''])):
                if patient in self.words:
                    self.words[patient].learn(kind, value)
                if kind in ('name', 'staff', 'id', 'numbers'):
                    self.conflicts.terms.update(name_terms(value))
                    self.conflicts.shown.clear()
                    self.conflicts.ranks.clear()

    def foreign(self, patient, document):
        """Whether a sidecar belongs to another patient than the folder it is in. The surest sign decides."""
        def text(key):
            value = document.get(key)
            if isinstance(value, list) and len(value) == 1:
                value = value[0]
            return '' if value is None or isinstance(value, (list, dict)) else str(value).strip()
        name, identity = text('PatientName'), self.plain_id(text('PatientID'))
        for owners in (*(self.uids.get(text(key)) for key in ('SeriesInstanceUID', 'StudyInstanceUID')),
                       self.ids.get(identity) if identity else None):
            if owners:
                return patient not in owners
        own_ids, number = {value for value, folders in self.ids.items() if patient in folders}, self.plain_id(patient)
        if identity and own_ids and number not in own_ids | {identity}:      # it would be the ID of pseudonymized images
            return True
        if (patient, name) not in self.other_names:
            self.other_names[patient, name] = self.names_another(patient, name)
        return self.other_names[patient, name]

    def names_another(self, patient, name):
        """Whether a name in a sidecar is not the name of the patient of its folder."""
        number = self.plain_id(patient)
        if patient_words.says_nobody(name) or self.plain_id(name) == number:
            return False
        def best(names):
            return max((patient_words.name_match(name, known) or () for known in names), default=())
        own = best(known for known, folders in self.names.items() if patient in folders)
        other = best(known for known, folders in self.names.items() if patient not in folders)
        also = best(self.also_named.get(patient, ()))
        if own or other or also:
            return other > own and other >= also
        if any(patient in folders and not patient_words.says_nobody(known) and self.plain_id(known) != number
               for known, folders in self.names.items()):
            return True
        # The images do not name their patient, so only another patient's name can tell.
        others = [known for known, folders in self.names.items() if patient not in folders]
        others += [known for folder, names in self.also_named.items() if folder != patient for known in names]
        return any(patient_words.name_match(name, known) or patient_words.names_alike(name, known) for known in others)

    def place(self, path, document=None):
        """Where a file is, without showing what may identify its patient. Only a document with a name vouches for its own location."""
        location = path.relative_to(self.conflicts.source).parts
        known = bool(document) and bool(str(document.get('PatientName') or '').strip())
        self.conflicts.vouch(location, known)
        self.conflicts.shown.clear()
        self.conflicts.ranks.clear()
        return self.blocked.place(location, known)


def holds_dicom(item):
    """Whether an item at the root is a file that looks like DICOM. One that cannot be read does not count by its content."""
    if not item.is_file():
        return False
    if item.suffix.lower() in ('.dcm', '.dicom'):
        return True
    try:
        return _read_header(item, 132)[128:132] == b'DICM'
    except (OSError, BatchError):       # it must not replace the message about the root
        return False


ONE_PATIENT = ('The chosen folder holds DICOM files itself. The folder of one patient is not a batch: '
               'choose the folder that holds the patient folders.')


def root_items_message(others, patient_folders):
    """Why the batch stops for what is beside the numeric patient folders, without any of the names."""
    def counted(items):
        folders, hidden = sum(item.is_dir() for item in items), sum(item.name.startswith('.') for item in items)
        found = [plural(count, noun) for count, noun in ((folders, 'folder'), (len(items) - folders, 'file')) if count]
        return join_words(found) + (f', {hidden} of them hidden (in the Finder, Command-Shift-Period shows hidden items).' if hidden else '.')

    # A visible folder here is most often a patient folder under another name.
    named = [item for item in others if item.is_dir() and not item.name.startswith('.')]
    if not named:
        # Only files: most often the folder of one patient was chosen, and moving its files away would be wrong.
        if not patient_folders and any(map(holds_dicom, others)):
            return ONE_PATIENT
        return f'The batch folder must contain only numeric patient folders. Move unrelated root items elsewhere: {counted(others)}'
    rest = [item for item in others if item not in named]
    message = ('Each patient folder must be named with that patient\'s study number, digits only (for example 00001). '
               f'{plural(len(named), "folder")} in the batch folder {"is" if len(named) == 1 else "are"} not named that way. '
               'Rename patient folders with their study numbers. Other files and folders belong outside the batch folder.')
    if rest:
        message += f' Also there: {counted(rest)}'
    if any(map(holds_dicom, rest)):
        message += f' {ONE_PATIENT}'
    return message


def folder_number_hint(names):
    """One more sentence if a folder name only looks like a number: the general message cannot help to find the fault."""
    for name in names:
        seen = [char for char in name.strip() if unicodedata.category(char) not in ('Cc', 'Cf') and not '\ufe00' <= char <= '\ufe0f']
        if seen and all(char.isdigit() for char in seen) and not re.fullmatch('[0-9]+', name):
            return (' A folder name contains a blank or another character that looks like nothing or like a digit. '
                    'Type the number of that folder again.')
    return ''


def scan(source, progress=None, leave_out=None, intervals=None):
    """Read and check the whole batch; returns the files to write, their patient folders and the number of excluded files.

    leave_out says what to leave out and takes the counts, so each scan needs a new one. Files without an image are left out in
    any case; a patient folder with nothing else stops the batch, so that no patient goes missing unasked. Everything is
    read all the same: what is left out still takes part in the checks between patient folders. A conflict stops the
    batch unless all patient folders involved are left out. intervals takes the dates and ages of the files.
    """
    source = Path(source).absolute()
    leave_out = LeaveOut() if leave_out is None else leave_out
    if source.is_symlink() or not source.is_dir():
        raise BatchError('Select an existing local batch folder, without symbolic links.')
    files_examined, folders_examined = 0, 1
    last_progress = None

    def scan_progress(*, force=False):
        nonlocal last_progress
        if progress is None:
            return
        now = time.monotonic()
        if force or last_progress is None or now - last_progress >= 0.1:
            progress('scan_progress', files_examined=files_examined,
                     folders_examined=folders_examined)
            last_progress = now

    # Counts describe traversal work already encountered, including excluded files.
    # There is no known total while the single input walk is still in progress.
    scan_progress(force=True)
    records, aside, excluded, patients = [], [], 0, {}
    # Folder-assignment problems are collected over the whole batch and reported together after the walk.
    conflicts = FolderConflicts(source, leave_out.patients)
    blocked = BlockedFiles(conflicts)
    current = None          # the file being read, which is named if reading it fails
    def lost_content(path, header):
        """Whether a file that shows no sign of DICOM may be a DICOM file whose content is missing.

        header holds its first 132 bytes. Interrupted copies leave empty files and files of zeros.
        """
        if re.fullmatch(r'\..+\.icloud', path.name):        # stands for a file that is only in iCloud
            path = Path(path.name[1:-len('.icloud')])
        elif path.name.startswith('.') or path.name == 'Icon\r' or any(header):
            return False
        # A name of another kind, such as .txt or .json. The end of a UID is no such suffix.
        return not re.search('[A-Za-z]', path.suffix) or path.suffix.lower() in ('.dcm', '.dicom', '.ima')

    def appledouble(path, header=None):
        # macOS writes "._<name>" resource-fork companions on exFAT/FAT/SMB volumes.
        if not path.name.startswith('._'):
            return False
        if header is None:
            header = _read_header(path, 4)
        return header[:4] == APPLEDOUBLE
    try:
        children = sorted(source.iterdir(), key=lambda p: p.name)
        absent = sorted(leave_out.patients - {child.name for child in children}, key=finder_order)
        if absent:
            raise BatchError(f'Patient folder {absent[0]} cannot be left out, because it is not in the batch folder. Check the number and retry.'
                             if len(absent) == 1 else f'Patient folders {folder_list(absent)} cannot be left out, because they are not in '
                             'the batch folder. Check the numbers and retry.')
        others = [child for child in children if not (
            child.is_symlink() or child.name.upper() in SYSTEM_ITEMS or child.is_dir() and re.fullmatch('[0-9]+', child.name) or
            child.is_file() and (child.name.upper() == 'DICOMDIR' or appledouble(child)))]
        for patient in children:
            if patient.is_symlink():
                raise BatchError('Symbolic links are not supported. Use a local copy of the input folders.')
            root_file = patient.is_file()
            if root_file:
                files_examined += 1
                scan_progress()
            if patient.name.upper() in SYSTEM_ITEMS or root_file and appledouble(patient):
                excluded += 1
                continue
            if root_file and patient.name.upper() == 'DICOMDIR':
                raise BatchError(DICOMDIR_AT_ROOT)
            if others:
                numbered = any(child.is_dir() and re.fullmatch('[0-9]+', child.name) for child in children)
                raise BatchError(root_items_message(others, numbered) + folder_number_hint(other.name for other in others if other.is_dir()))
            if len(patient.name) > 64:
                raise BatchError('A patient folder identifier exceeds 64 characters. Use a numeric identifier that fits DICOM patient fields.')
            raw_before = leave_out.raw_data
            local, dicom_files, own = [], 0, patient_words.PatientWords(patient.name)
            whole = patient.name in leave_out.patients
            def walk_error(error):
                raise BatchError('An input folder cannot be listed. Check read permissions and retry. '
                                 f'Folder: {blocked.unreadable(Path(error.filename))}.')
            for root, dirs, files in os.walk(patient, followlinks=False, onerror=walk_error):
                folders_examined += 1
                scan_progress()
                dirs.sort(key=natural_order); files.sort(key=natural_order)
                if any((Path(root) / d).is_symlink() for d in dirs):
                    raise BatchError('Symbolic links are not supported. Use a local copy of the input folders.')
                for filename in files:
                    files_examined += 1
                    scan_progress()
                    path = current = Path(root) / filename
                    if path.is_symlink():
                        raise BatchError('Symbolic links are not supported. Use a local copy of the input folders.')
                    if not stat.S_ISREG(path.stat(follow_symlinks=False).st_mode):
                        raise BatchError(INPUT_UNREADABLE)
                    signature = fingerprint(path)
                    header = _read_header(path, 132, signature)
                    # A Finder alias stands where files or folders should be, and is not followed.
                    if header[:4] == b'book' and header[8:12] == b'mark' and not any(
                            part.upper() in SYSTEM_ITEMS for part in path.relative_to(patient).parts):
                        raise BatchError(ALIAS_FOUND)
                    if appledouble(path, header):
                        excluded += 1
                        continue
                    missing = lost_content(path, header)
                    if not missing and header[128:132] != b'DICM' and path.suffix.lower() not in ('.dcm', '.dicom'):
                        # A valid DICOM dataset can lack both extension and Part 10 preamble.
                        try:
                            with _regular_input(path, signature) as stream:
                                probe = pydicom.dcmread(stream, force=True, stop_before_pixels=True)
                                candidate = any(probe.get(k) for k in ('SOPClassUID', 'SOPInstanceUID', 'StudyInstanceUID', 'SeriesInstanceUID'))
                        except BatchError:
                            raise
                        except RecursionError:      # nested too deep to be read: DICOM all the same, and reported below
                            candidate = True
                        except Exception:
                            candidate = False
                        if not candidate:
                            excluded += 1
                            continue
                    try:
                        if missing:
                            raise FileProblem('incomplete')
                        ds = stable_read(path, signature)
                        if (getattr(ds, 'file_meta', None) or {}).get('MediaStorageSOPClassUID') == pydicom.uid.MediaStorageDirectoryStorage:
                            # A DICOMDIR is an index of the disc the files came from, not image data.
                            excluded += 1
                            continue
                        validate(ds)
                    except FileProblem as problem:
                        dicom_files += 1
                        ds, by_kind = problem.dataset, leave_out.takes(problem.kind)
                        known = blocked.known(ds) if whole else blocked.add(problem, path)
                        if ds is not None and (whole or by_kind):
                            record, name = partial_record(ds, path, patient.name, signature, known)
                            conflicts.add_partial(record, ds, name, known)
                            aside.append(record)
                            if by_kind:         # it was read whole, and may spell the name in another way
                                learn(own, ds)
                                if intervals is not None and not whole:
                                    intervals.add(patient.name, ds, False)
                        continue
                    dicom_files += 1
                    name = str(ds.get('PatientName', '')).strip()
                    identity = str(ds.get('PatientID', '')).strip()
                    study, series, sop = (file_uid(ds, keyword) for keyword in ('StudyInstanceUID', 'SeriesInstanceUID', 'SOPInstanceUID'))
                    record = Record(path, patient.name, (study, series), sop, identity, signature, words=own, left_out=whole)
                    conflicts.add(record, ds, name)
                    if whole:
                        aside.append(record)
                        continue
                    learn(own, ds)
                    if intervals is not None:
                        intervals.add(patient.name, ds, True)
                    record.loses_diffusion, record.loses_slice_count = loses_diffusion(ds), loses_slice_count(ds)
                    record.timing = timed_frames(ds, record.loses_diffusion)
                    record.number = instance_number(ds)
                    record.clears_unused_bits, record.keeps_unused_bits = pixel_bits(ds)
                    record.estimated_output_bytes = estimate_output_bytes(ds, record.signature[2], patient.name)
                    blocked.count(conflicts.parts(record))
                    local.append(record)
            current = None
            # Inside a series the images follow their numbers. Series follow the first of their files.
            rank = {}
            for record in local:
                rank.setdefault(record.series, len(rank))
            local.sort(key=lambda record: (rank[record.series], record.number))
            if intervals is None:       # moved dates are planned after the scan, and they decide what is lost
                mark_lost_time_steps(local)
            conflicts.close_folder(patient.name)
            stopped = blocked.close_folder({record.series[1] for record in local}, leave_out)
            if whole:
                leave_out.files += dicom_files
            elif not dicom_files:
                blocked.empty.append(patient.name)
                continue
            elif leave_out.raw_data - raw_before == dicom_files:
                blocked.empty.append(patient.name)
                blocked.raw_only.add(patient.name)
                continue
            if local:
                records.extend(local)
                patients[patient.name] = {'id': patient.name, 'files': len(local), 'series': len({r.series for r in local})}
            elif not stopped:
                leave_out.folders[patient.name] = dicom_files
    except BatchError as error:
        if current is None or str(error) != INPUT_UNREADABLE:
            raise
        raise BatchError(f'{INPUT_UNREADABLE} File: {blocked.unreadable(current)}.') from None
    except OSError:
        place = '' if current is None else f' File: {blocked.unreadable(current)}.'
        raise BatchError(INPUT_UNREADABLE + place) from None
    scan_progress(force=True)
    problem = conflicts.message(records + aside)
    if blocked:
        raise blocked.error(patients, also=conflicts.summary(records + aside))
    if not records:
        raise BatchError('Nothing is left to process, because every DICOM file of the batch would be left out. Leave out less and retry.'
                         if leave_out.folders else 'No numeric patient folders containing DICOM data were found.')
    if problem:
        # Fail closed: nothing has been written yet, and run() never starts staging.
        raise BatchError(problem, blocked={'can_leave_out': blocked.can_leave_out(patients)})
    leave_out.companions = Companions(blocked, records, aside)
    return records, list(patients.values()), excluded

# Free text with potential identity; ROI labels and observation labels intentionally retained.
REMOVE_KEYS = {
    'AccessionNumber', 'StudyID', 'InstitutionName', 'InstitutionAddress',
    'InstitutionalDepartmentName', 'StationName', 'DeviceSerialNumber',
    'StudyDescription', 'ImageComments',
    'DerivationDescription', 'AdditionalPatientHistory', 'PatientComments',
    'RequestAttributesSequence', 'IssuerOfPatientID', 'IssuerOfPatientIDQualifiersSequence',
    'OtherPatientIDsSequence', 'OtherPatientIDs', 'PatientAddress', 'PatientTelephoneNumbers',
    'PatientTelecomInformation', 'MedicalRecordLocator', 'EthnicGroup', 'Occupation',
    'MilitaryRank', 'BranchOfService', 'CountryOfResidence', 'RegionOfResidence',
    'AdmittingDiagnosesDescription', 'RequestedProcedureDescription',
    'PerformedProcedureStepDescription', 'ScheduledProcedureStepDescription',
    'RequestedProcedureID', 'ScheduledProcedureStepID', 'PerformedProcedureStepID',
    'ClinicalTrialSponsorName', 'ClinicalTrialProtocolID', 'ClinicalTrialProtocolName',
    'ClinicalTrialSiteID', 'ClinicalTrialSiteName', 'ClinicalTrialSubjectID',
    'ClinicalTrialSubjectReadingID', 'DigitalSignaturesSequence', 'MACParametersSequence',
    'OriginalAttributesSequence', 'EncryptedAttributesSequence', 'DataSetTrailingPadding',
    'CommentsOnThePerformedProcedureStep', 'ImagingServiceRequestComments',
    'OrderCallbackPhoneNumber', 'OrderEntererLocation', 'PerformedLocation',
    'PerformedStationAETitle', 'PerformedStationName', 'PerformedProcedureTypeDescription',
    'ReasonForTheImagingServiceRequest', 'ReasonForTheRequestedProcedure',
    'RequestedProcedureComments', 'RequestedProcedureLocation', 'RequestingService',
    'SecondaryCaptureDeviceID', 'StudyComments', 'StructureSetName', 'StructureSetDescription',
    'ROIDescription', 'ROIObservationDescription', 'PositionReferenceIndicator',
    # Build 4: remaining PS3.15 Annex E Table E.1-1 Basic Profile identifiers (X/Z/D/U).
    'AdmissionID', 'IssuerOfAdmissionIDSequence', 'ServiceEpisodeID', 'ServiceEpisodeDescription',
    'CurrentPatientLocation', 'PatientInstitutionResidence', 'PatientState', 'SpecialNeeds',
    'VisitComments', 'DischargeDiagnosisDescription', 'AdmittingDiagnosesCodeSequence',
    'ReferencedPatientAliasSequence', 'ScheduledPatientInstitutionResidence',
    'ReferringPhysicianAddress', 'ReferringPhysicianTelephoneNumbers',
    'PersonAddress', 'PersonTelephoneNumbers', 'PersonTelecomInformation',
    'InstitutionCodeSequence', 'InstitutionalDepartmentTypeCodeSequence',
    'ReferringPhysicianIdentificationSequence', 'ConsultingPhysicianIdentificationSequence',
    'PerformingPhysicianIdentificationSequence', 'PhysiciansOfRecordIdentificationSequence',
    'PhysiciansReadingStudyIdentificationSequence', 'RequestingPhysicianIdentificationSequence',
    'OperatorIdentificationSequence', 'ScheduledPerformingPhysicianIdentificationSequence',
    'HumanPerformerCodeSequence', 'HumanPerformerOrganization', 'ActualHumanPerformersSequence',
    'AuthorObserverSequence', 'ParticipantSequence', 'CustodialOrganizationSequence',
    'VerifyingObserverIdentificationCodeSequence', 'ContentCreatorIdentificationCodeSequence',
    'InterpretationApproverSequence', 'DistributionAddress',
    'ReasonForStudy', 'RequestedContrastAgent', 'ScheduledStationName',
    'ScheduledProcedureStepLocation', 'FillerOrderNumberImagingServiceRequest',
    'PlacerOrderNumberImagingServiceRequest', 'InterpretationText',
    'InterpretationDiagnosisDescription', 'InterpretationID', 'ResultsID', 'ResultsIDIssuer',
    'ResultsComments', 'TopicTitle', 'TopicSubject', 'TopicAuthor', 'TopicKeywords',
    'ModifiedAttributesSequence', 'ContentSequence', 'IconImageSequence',
    'AcquisitionComments', 'AcquisitionDeviceProcessingDescription', 'ROIGenerationDescription',
    'FrameComments', 'DeviceDescription', 'DetectorID', 'GantryID', 'PlateID', 'CassetteID',
    'StorageMediaFileSetID', 'TextValue', 'TextString', 'TextComments', 'LabelText',
    'ContainerIdentifier', 'ContainerDescription', 'IssuerOfTheContainerIdentifierSequence',
    'SpecimenAccessionNumber', 'SpecimenDescriptionSequence', 'ProtocolContextSequence',
    'RetrieveURL', 'RetrieveURI', 'ClinicalTrialCoordinatingCenterName', 'ClinicalTrialSeriesID',
    'ClinicalTrialSeriesDescription', 'ClinicalTrialTimePointID',
    'ClinicalTrialTimePointDescription', 'ClinicalTrialProtocolEthicsCommitteeName',
    'ClinicalTrialProtocolEthicsCommitteeApprovalNumber',
    'TimezoneOffsetFromUTC', 'ModifyingDeviceID', 'ModifyingDeviceManufacturer',
    'ModifiedImageDescription', 'AuthorizationEquipmentCertificationNumber',
    'ReferencedDigitalSignatureSequence', 'ReferencedSOPInstanceMACSequence',
    'PatientTransportArrangements', 'ScheduledHumanPerformersSequence', 'ScheduledStudyLocation',
    'SourceSerialNumber', 'ContributionDescription', 'IdentifyingComments'
}


# Structural dictionary identifiers are not patient-specific identifiers.
PRESERVE_UID_KEYS = {
    'TransferSyntaxUID', 'ImplementationClassUID', 'CodingSchemeUID',
    'ContextGroupExtensionCreatorUID', 'MappingResourceUID', 'ContextUID',
    'SOPClassesInStudy', 'SOPClassesSupported', 'RelatedGeneralSOPClassUID',
    'OriginalSpecializedSOPClassUID'
}


# Numeric policy additions: PS3.15 2026d E.1-1, resolved against the shipped
# README, except ContrastBolusAgent retains the existing product behavior.
# Numeric tags also cover entries absent from pydicom 3.0.2.
# This selected tag set defines the runtime behavior; no external proposal is imported.
CLEAR_TAGS = {
    0x00081088,  # PyramidDescription
    0x00120022,  # IssuerOfClinicalTrialProtocolID
    0x00120032,  # IssuerOfClinicalTrialSiteID
    0x00120041,  # IssuerOfClinicalTrialSubjectID
    0x00120043,  # IssuerOfClinicalTrialSubjectReadingID
    0x00120055,  # IssuerOfClinicalTrialTimePointID
    0x00120073,  # IssuerOfClinicalTrialSeriesID
    0x00160071,  # GPSLatitudeRef
    0x00160072,  # GPSLatitude
    0x00160073,  # GPSLongitudeRef
    0x00160074,  # GPSLongitude
    0x00160075,  # GPSAltitudeRef
    0x00160076,  # GPSAltitude
    0x00160079,  # GPSStatus
    0x0016007A,  # GPSMeasureMode
    0x0016007B,  # GPSDOP
    0x0016007C,  # GPSSpeedRef
    0x0016007D,  # GPSSpeed
    0x0016007E,  # GPSTrackRef
    0x0016007F,  # GPSTrack
    0x00160080,  # GPSImgDirectionRef
    0x00160081,  # GPSImgDirection
    0x00160083,  # GPSDestLatitudeRef
    0x00160084,  # GPSDestLatitude
    0x00160085,  # GPSDestLongitudeRef
    0x00160086,  # GPSDestLongitude
    0x00160087,  # GPSDestBearingRef
    0x00160088,  # GPSDestBearing
    0x00160089,  # GPSDestDistanceRef
    0x0016008A,  # GPSDestDistance
    0x0016008E,  # GPSDifferential
    0x0016004E,  # LensSpecification
    0x00181005,  # GeneratorID
    0x00181011,  # HardcopyCreationDeviceID
    0x001811BB,  # AcquisitionFieldOfViewLabel
    0x00189367,  # XRaySourceID
    0x00189371,  # XRayDetectorID
    0x00189937,  # RequestedSeriesDescription
    0x00200027,  # PyramidLabel
    0x002000AA,  # ReportNumber
    0x00201020,  # Reference
    0x00201070,  # OtherStudyNumbers
    0x00320012,  # StudyIDIssuer
    0x00380011,  # IssuerOfAdmissionID
    0x00380061,  # IssuerOfServiceEpisodeID
    0x003A0020,  # MultiplexGroupLabel
    0x003A0203,  # ChannelLabel
    0x003A020C,  # ChannelDerivationDescription
    0x00400012,  # PreMedication
    0x00400551,  # SpecimenIdentifier
    0x00400600,  # SpecimenShortDescription
    0x004006FA,  # SlideIdentifier
    0x00401006,  # PlacerOrderNumberProcedure
    0x00401007,  # FillerOrderNumberProcedure
    0x00401060,  # RequestedProcedureDescriptionTrial
    0x00402006,  # PlacerOrderNumberImagingServiceRequestRetired
    0x00402007,  # FillerOrderNumberImagingServiceRequestRetired
    0x00403001,  # ConfidentialityConstraintOnPatientDataDescription
    0x0040A027,  # VerifyingOrganization
    0x0040A354,  # TelephoneNumberTrial
    0x0040B03F,  # MontageChannelLabel
    0x0050001B,  # ContainerComponentID
    0x006A0005,  # AnnotationGroupLabel
    0x0072005F,  # SelectorASValue
    0x00720066,  # SelectorLOValue
    0x0072006C,  # SelectorSHValue
    0x04000563,  # ModifyingSystem
    0x04000564,  # SourceOfPreviousValues
    0x04000565,  # ReasonForTheAttributeModification
    0x04000600,  # InstanceOriginStatus
    0x30020121,  # PositionAcquisitionTemplateName
    0x3004007F,  # DoseCalculationModelName
    0x300600C8,  # FrameOfReferenceTransformationComment
    0x300A0003,  # RTPlanName
    0x300A000B,  # TreatmentSites
    0x300A0016,  # DoseReferenceDescription
    0x300A0072,  # FractionGroupDescription
    0x300A00B2,  # TreatmentMachineName
    0x300A0216,  # SourceManufacturer
    0x300A0608,  # TreatmentPositionGroupLabel
    0x300A0611,  # RTAccessoryHolderSlotID
    0x300A0615,  # RTAccessoryDeviceSlotID
    0x300A0619,  # RadiationDoseIdentificationLabel
    0x300A0623,  # RadiationDoseInVivoMeasurementLabel
    0x300A062A,  # RTToleranceSetLabel
    0x300A067C,  # RadiationGenerationModeLabel
    0x300A079A,  # DisplacementReferenceLabel
    0x300C0113,  # ReasonForOmissionDescription
    0x3010001B,  # DeviceAlternateIdentifier
    0x30100033,  # UserContentLabel
    0x30100034,  # UserContentLongLabel
    0x30100035,  # EntityLabel
    0x30100036,  # EntityName
    0x30100054,  # RTPrescriptionLabel
    0x30100056,  # RTTreatmentApproachLabel
    0x30100077,  # TreatmentSite
    0x40080202,  # InterpretationIDIssuer
}
REMOVE_TAGS = {
    0x00080300,  # PrivateDataElementCharacteristicsSequence
    0x00081301,  # PrincipalDiagnosisCodeSequence
    0x00081302,  # PrimaryDiagnosisCodeSequence
    0x00081303,  # SecondaryDiagnosesCodeSequence
    0x00081304,  # HistologicalDiagnosesCodeSequence
    0x00120023,  # OtherClinicalTrialProtocolIDsSequence
    0x00120064,  # DeidentificationMethodCodeSequence
    0x0016002B,  # MakerNote
    0x0016004B,  # DeviceSettingDescription
    0x00160070,  # GPSVersionID
    0x0016008B,  # GPSProcessingMethod
    0x0016008C,  # GPSAreaInformation
    0x0018100A,  # UDISequence
    0x00185011,  # TransducerIdentificationSequence
    0x00321067,  # ReasonForVisitCodeSequence
    0x00340001,  # FlowIdentifierSequence
    0x00380064,  # IssuerOfServiceEpisodeIDSequence
    0x00400562,  # IssuerOfTheSpecimenIdentifierSequence
    0x00400610,  # SpecimenPreparationSequence
    0x0040100A,  # ReasonForRequestedProcedureCodeSequence
    0x00401011,  # IntendedRecipientsOfResultsIdentificationSequence
    0x00401101,  # PersonIdentificationCodeSequence
    0x00404025,  # ScheduledStationNameCodeSequence
    0x00404027,  # ScheduledStationGeographicLocationCodeSequence
    0x00404028,  # PerformedStationNameCodeSequence
    0x00404030,  # PerformedStationGeographicLocationCodeSequence
    0x0040A073,  # VerifyingObserverSequence
    0x0040A358,  # VerbalSourceIdentifierCodeSequenceTrial
    0x0040B020,  # WaveformAnnotationSequence
    0x00440110,  # RTAssertionsSequence
    0x00700001,  # GraphicAnnotationSequence
    0x04000310,  # CertifiedTimestamp
    0x04000404,  # MAC
    0x04000551,  # NonconformingModifiedAttributesSequence
    0x04000552,  # NonconformingDataElementValue
    0x3006004D,  # ROICreatorSequence
    0x3006004E,  # ROIInterpreterSequence
    0x30100081,  # PrescriptionNotesSequence
    0x40080118,  # ResultsDistributionListSequence
    0xFFFCFFFC,  # DataSetTrailingPadding
}


# Groups that never belong inside an image or structure-set dataset: command, file meta, directory and
# file-set elements. Directory records can hold source file names.
FOREIGN_GROUPS = frozenset({0x0000, 0x0002, 0x0004, 0x0006})
RETAINED_PATIENT_KEYS = frozenset({'PatientSex', 'PatientAge', 'PatientSize', 'PatientWeight'})

# Short text (LO, SH, UC) is kept only for these attributes, at every nesting level; all other short text is
# cleared. The list is what PS3.3 2026e defines for the accepted objects, less what can name a person, a site,
# a device or an order. docs/DATA-HANDLING.md repeats it for readers and every report carries it.
RETAINED_TEXT_TAGS = {
    # Series and structure labels
    0x0008103E,  # SeriesDescription
    0x00180010,  # ContrastBolusAgent
    0x00180024,  # SequenceName
    0x00181030,  # ProtocolName
    0x30060026,  # ROIName
    0x30060085,  # ROIObservationLabel
    # Equipment make, model and software
    0x00080070,  # Manufacturer
    0x00081090,  # ManufacturerModelName
    0x00181016,  # SecondaryCaptureDeviceManufacturer
    0x00181018,  # SecondaryCaptureDeviceManufacturerModelName
    0x00181019,  # SecondaryCaptureDeviceSoftwareVersions
    0x00181020,  # SoftwareVersions
    0x00189041,  # ReceiveCoilManufacturerName
    0x00189050,  # TransmitCoilManufacturerName
    0x00660031,  # AlgorithmVersion
    0x00660036,  # AlgorithmName
    0x3010001A,  # ManufacturerModelVersion
    # Acquisition and display
    0x00180085,  # ImagedNucleus
    0x00181022,  # VideoImageFormatAcquired
    0x00181023,  # DigitalImageFormatAcquired
    0x00181040,  # ContrastBolusRoute
    0x00181061,  # TriggerSourceOrType
    0x00181064,  # CardiacFramingType
    0x00181085,  # PVCRejection
    0x00181160,  # FilterType
    0x00181210,  # ConvolutionKernel
    0x00181250,  # ReceiveCoilName
    0x00181251,  # TransmitCoilName
    0x00189005,  # PulseSequenceName
    0x00189046,  # MultiCoilConfiguration
    0x00189047,  # MultiCoilElementName
    0x00189175,  # ApplicableSafetyStandardDescription
    0x00189252,  # ASLTechniqueDescription
    0x0018925B,  # ASLCrusherDescription
    0x0018925E,  # ASLBolusCutoffTechnique
    0x00189320,  # ImageFilter
    0x00209056,  # StackID
    0x00209213,  # DimensionIndexPrivateCreator
    0x00209238,  # FunctionalGroupPrivateCreator
    0x00209421,  # DimensionDescriptionLabel
    0x00209453,  # FrameLabel
    0x00281054,  # RescaleType
    0x00281055,  # WindowCenterWidthExplanation
    0x00283003,  # LUTExplanation
    0x00283004,  # ModalityLUTType
    0x00409210,  # LUTLabel
    # Radiotherapy
    0x30020052,  # FluenceModeID
    0x300A0226,  # SourceIsotopeName
    # Coded entries
    0x00080100,  # CodeValue
    0x00080102,  # CodingSchemeDesignator
    0x00080103,  # CodingSchemeVersion
    0x00080104,  # CodeMeaning
    0x00080112,  # CodingSchemeRegistry
    0x00080119,  # LongCodeValue
    0x00080122,  # MappingResourceName
}
# Kept text that a program writes or that comes from a published list. The other kept texts are labels that people can
# type: names, numbers and dates of the patient are replaced in them.
FIXED_TEXT_TAGS = {
    0x00080070,  # Manufacturer
    0x00081090,  # ManufacturerModelName
    0x00181016,  # SecondaryCaptureDeviceManufacturer
    0x00181018,  # SecondaryCaptureDeviceManufacturerModelName
    0x00181019,  # SecondaryCaptureDeviceSoftwareVersions
    0x00181020,  # SoftwareVersions
    0x00189041,  # ReceiveCoilManufacturerName
    0x00189050,  # TransmitCoilManufacturerName
    0x00660031,  # AlgorithmVersion
    0x00660036,  # AlgorithmName
    0x3010001A,  # ManufacturerModelVersion
    0x00180085,  # ImagedNucleus
    0x00209056,  # StackID
    0x00209213,  # DimensionIndexPrivateCreator
    0x00209238,  # FunctionalGroupPrivateCreator
    0x00281054,  # RescaleType
    0x00283004,  # ModalityLUTType
    0x30020052,  # FluenceModeID
    0x300A0226,  # SourceIsotopeName
    0x00080100,  # CodeValue
    0x00080102,  # CodingSchemeDesignator
    0x00080103,  # CodingSchemeVersion
    0x00080104,  # CodeMeaning
    0x00080112,  # CodingSchemeRegistry
    0x00080119,  # LongCodeValue
    0x00080122,  # MappingResourceName
}
LABEL_TAGS = RETAINED_TEXT_TAGS - FIXED_TEXT_TAGS
# What a label could repeat, besides person names and dates, and how patient_words.py takes it up.
LEARNED_TAGS = {
    0x00100020: 'id',           # PatientID
    0x00101000: 'id',           # OtherPatientIDs
    0x00120040: 'id',           # ClinicalTrialSubjectID
    0x00120042: 'id',           # ClinicalTrialSubjectReadingID
    0x00101010: 'age',          # PatientAge
    0x00080050: 'numbers',      # AccessionNumber
    0x00200010: 'numbers',      # StudyID
    0x00380010: 'numbers',      # AdmissionID
    0x00101090: 'numbers',      # MedicalRecordLocator
    0x00080070: 'equipment',    # Manufacturer
    0x00081090: 'equipment',    # ManufacturerModelName
    0x00081010: 'equipment',    # StationName
    0x30060026: 'structure',    # ROIName
}
# Binary values are kept only for these attributes: image, lookup-table, spectroscopy and field-outline data. Anything else
# (documents, signatures, certificates, color profiles) is opaque to this policy and is removed.
RETAINED_BINARY_TAGS = {
    0x00181638,  # VerticesOfThePolygonalOutline
    0x00281201,  # RedPaletteColorLookupTableData
    0x00281202,  # GreenPaletteColorLookupTableData
    0x00281203,  # BluePaletteColorLookupTableData
    0x00281204,  # AlphaPaletteColorLookupTableData
    0x00281221,  # SegmentedRedPaletteColorLookupTableData
    0x00281222,  # SegmentedGreenPaletteColorLookupTableData
    0x00281223,  # SegmentedBluePaletteColorLookupTableData
    0x00281224,  # SegmentedAlphaPaletteColorLookupTableData
    0x00283006,  # LUTData
    0x00640009,  # VectorGridData
    0x56000010,  # FirstOrderPhaseCorrectionAngle
    0x56000020,  # SpectroscopyData
    0x7FE00001,  # ExtendedOffsetTable
    0x7FE00002,  # ExtendedOffsetTableLengths
    0x7FE00008,  # FloatPixelData
    0x7FE00009,  # DoubleFloatPixelData
    0x7FE00010,  # PixelData
}
# Fixed text written over whatever the source file held.
REPLACED_VALUES = {
    'StructureSetLabel': 'Structures',
    'RTPlanLabel': 'Plan',
    # Text that a plan must hold but that people type.
    'ApplicatorID': 'REMOVED', 'GeneralAccessoryID': 'REMOVED', 'DeviceLabel': 'REMOVED', 'EntityLongLabel': 'REMOVED',
    'PatientAdditionalPosition': 'REMOVED',
    'ContentLabel': 'REMOVED',
    # PS3.15 E.2: the value when no date-retention option applies.
    'LongitudinalTemporalInformationModified': 'REMOVED',
}
# Written at the top level of every output file, so a file separated from its report still says what was done.
OUTPUT_MARKERS = {
    'PatientIdentityRemoved': 'YES',
    'DeidentificationMethod': f"DICOM Anonymizer policy {POLICY['version']}; review retained content",
    'LongitudinalTemporalInformationModified': 'REMOVED',
}

IDENTITY_VRS = frozenset({'PN', 'DA', 'DT', 'TM', 'AE'})
FREE_TEXT_VRS = frozenset({'LT', 'ST', 'UT', 'UR'})
SHORT_TEXT_VRS = frozenset({'LO', 'SH', 'UC'})
BINARY_VRS = frozenset({'OB', 'OD', 'OF', 'OL', 'OV', 'OW'})
NUMERIC_VRS = frozenset({'AT', 'DS', 'FD', 'FL', 'IS', 'SL', 'SS', 'SV', 'UL', 'US', 'UV'})
_AGE = re.compile(r'([0-9]{1,3})([DWMY])')
# One number or nothing. A UID, date or telephone number written with several separators is not one number.
_NUMBER = re.compile(r' *(?:[-+]?(?:[0-9]+[.,]?[0-9]*|[.,][0-9]+)(?:[eE][-+]?[0-9]+)?)? *')
_UID = re.compile(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*')
_SOURCE_UID = re.compile(r'[0-9]+(?:\.[0-9]+)*')


@lru_cache(maxsize=None)
def split_vr(vr):
    """One VR as a set, or both where implicit encoding or the dictionary leaves the choice open ('US or SS')."""
    return frozenset(vr.split(' or '))


@lru_cache(maxsize=None)
def dictionary_vrs(tag):
    """The VR(s) the DICOM dictionary gives a public tag; empty for a private or unknown tag."""
    if tag.is_private:
        return frozenset()
    try:
        return split_vr(pydicom.datadict.dictionary_VR(tag))
    except KeyError:
        return frozenset()


def _read_unknown_vr(raw, data, **kwargs):
    """Read a public value stored as UN under the VR the dictionary gives its tag, whatever its length.

    UN does not only mean unknown. Explicit encodings have 16-bit lengths for number VRs, so a longer list, such as
    a contour over 64 KB, must be stored as UN (PS3.5 section 6.2.2). The library leaves values that long as bytes,
    and clean() would remove them.
    """
    pydicom.hooks.raw_element_vr(raw, data, **kwargs)
    if data['VR'] == 'UN':
        known = dictionary_vrs(raw.tag)
        # UN content is little endian in every file. In a big endian file other binary values would need swapping;
        # a number list this long is written back as UN with the same bytes.
        if known and (raw.is_little_endian or known <= NUMERIC_VRS | {'SQ'}):
            data['VR'] = pydicom.datadict.dictionary_VR(raw.tag)


def _read_unknown_value(raw, data, **kwargs):
    """Read a value stored as UN the way the standard encodes it, in every file: little endian, sequences with implicit VR."""
    if raw.VR == 'UN' and data['VR'] == 'SQ':
        raw = raw._replace(is_implicit_VR=True, is_little_endian=True)
    elif raw.VR == 'UN' and len(raw.value or b'') < 0xFFFF:
        # A longer number list is written back as UN with the same bytes, so it must not be swapped here.
        raw = raw._replace(is_little_endian=True)
    if data['VR'] in TEXT_VRS and raw.value and not raw.value.isascii() and b'\x1b' not in raw.value:
        declared = kwargs.get('encoding') or 'iso8859'
        declared = declared if isinstance(declared, str) else declared[0]
        encoding = text_encoding(raw.value, declared)
        if encoding != declared:
            kwargs['encoding'] = [encoding]
            if kwargs.get('ds') is not None:
                kwargs['ds'].misdeclared = True
    pydicom.hooks.raw_element_value(raw, data, **kwargs)


pydicom.hooks.hooks.register_callback('raw_element_vr', _read_unknown_vr)
pydicom.hooks.hooks.register_callback('raw_element_value', _read_unknown_value)


def effective_vrs(element):
    """Return the file-declared VR plus the dictionary VR(s) for a standard tag.

    A file can declare a different VR than the dictionary for an identity-bearing
    tag; both are considered so that the declared VR cannot hide the tag's meaning.
    """
    return dictionary_vrs(element.tag) | split_vr(element.VR)


def value_list(value):
    return value if isinstance(value, (list, tuple, pydicom.multival.MultiValue)) else [value]


def parsed_decimals(value):
    """Whether pydicom holds every item of a list as a DSfloat, as in contours: then one look at them all gives the verdict."""
    return type(value) is pydicom.multival.MultiValue and set(map(type, value)) == {pydicom.valuerep.DSfloat}


def allowed_value(declared, known, value):
    """Whether a coded or numeric value is in a VR the dictionary allows and, for numbers, holds only numbers.

    One numeric VR in place of another is harmless. A damaged or mislabelled IS or DS value can hold any text.
    """
    if declared <= NUMERIC_VRS and known & NUMERIC_VRS:
        if parsed_decimals(value):
            return '_' not in ''.join(map(getattr, value, repeat('original_string'), repeat('')))
        return all(item is None or (_NUMBER.fullmatch(item) if isinstance(item, str) else
                                    # Python alone also reads digits joined by '_' as a number, such as the date 1980_01_01.
                                    isinstance(item, (int, float, Decimal)) and '_' not in getattr(item, 'original_string', ''))
                   for item in value_list(value))
    return declared <= known


def whole_list(element):
    """Whether an element holds only finite numbers, without a gap before the last one. An empty element does."""
    values = value_list(element.value)
    allowed = allowed_value(split_vr(element.VR), dictionary_vrs(element.tag), values)
    if parsed_decimals(values):         # no item is a gap
        return allowed and all(map(math.isfinite, values))
    return (allowed and
            all(isinstance(item, str) or item is None or math.isfinite(item) for item in values) and
            not any(item is None or (isinstance(item, str) and not item.strip()) for item in values[:-1]))


def preserves_uid(keyword):
    """Class, transfer-syntax and coding-scheme UIDs identify definitions, not patients or files."""
    return 'SOPClassUID' in keyword or keyword in PRESERVE_UID_KEYS


def valid_uid(value):
    return len(value) <= 64 and _UID.fullmatch(value) is not None


def valid_source_uid(value):
    """An instance, series or study UID of a source file, which never reaches the output; zeros may lead its components."""
    return len(value) <= 64 and _SOURCE_UID.fullmatch(value) is not None


def kept_orientation_type(element):
    """Says which frame the positions and orientation refer to, so it stays if it is one of the two defined terms."""
    return element.keyword == 'AnatomicalOrientationType' and element.VR == 'CS' and element.value in ('BIPED', 'QUADRUPED')


def required_serial(ds):
    """The serial number element of a file whose class requires it with a value (Enhanced General Equipment), or None."""
    return ds['DeviceSerialNumber'] if ds.get('SOPClassUID') in SERIAL_NUMBER_CLASSES and 'DeviceSerialNumber' in ds else None


def published_age(value):
    """One patient age with everything above 89 years recorded as 90; empty if the value is not an age."""
    match = _AGE.fullmatch(str(value).strip())
    if match is None:
        return ''
    return '090Y' if match[2] == 'Y' and int(match[1]) > 89 else match[1].zfill(3) + match[2]


def rewrite(ds, tag, value):
    """Store a value in the VR the DICOM dictionary gives the tag, whatever VR the file declared."""
    ds[tag] = pydicom.dataelem.DataElement(tag, pydicom.datadict.dictionary_VR(tag), value)


# A stored number passes these tests only if it can be what its attribute is for, so that nothing else is carried along.
B_VALUE_LIMIT = 100_000
GE_B_VALUE_OFFSET = 1_000_000_000      # GE adds this to some b-values
SIEMENS_DIRECTIONALITIES = frozenset({'DIRECTIONAL', 'BMATRIX', 'ISOTROPIC', 'NONE'})     # terms of (0018,9075) in PS3.3


def one_number(values):
    return len(values) == 1 and math.isfinite(values[0])


def one_b_value(values):
    return len(values) == 1 and 0 <= values[0] < B_VALUE_LIMIT


def numbers_within(count, limit):
    return lambda values: len(values) == count and all(abs(value) <= limit for value in values)


def ge_b_value(values):
    """The b-value, then up to three small numbers of the pulse sequence."""
    b_value = values[0] - GE_B_VALUE_OFFSET if values[0] >= GE_B_VALUE_OFFSET else values[0]
    return len(values) <= 4 and 0 <= b_value < B_VALUE_LIMIT and all(abs(value) < 10_000 for value in values[1:])


# The only private values that stay: (group, maker's block) -> element number -> VR, test of the list of values, and the
# size below which a number is rounding noise. Noise is written as zero, because text stored in place of a number
# reads as such tiny numbers.
# DICOM PS3.15 Table E.3.10-1 lists all of them as safe but one: the number of slices in a Siemens mosaic image, a small
# whole number without which no program can divide the image.
# Philips MR scanners store the scale intercept and slope apart from the public rescale values, and signal cannot be
# compared between scans without them. The others are diffusion values that the public attributes may lack.
PHILIPS_GROUP = 0x2005
SCALE_CREATOR = 'Philips MR Imaging DD 001'
KEPT_PRIVATE = {
    (PHILIPS_GROUP, SCALE_CREATOR): {0x0D: ('FL', one_number, 0), 0x0E: ('FL', one_number, 0)},      # scale intercept, scale slope
    (0x0019, 'SIEMENS MR HEADER'): {
        0x0A: ('US', lambda values: len(values) == 1 and 1 <= values[0] <= 1024, 0),       # slices in a mosaic
        0x0C: ('IS', one_b_value, 0),
        0x0D: ('CS', lambda values: len(values) == 1 and values[0] in SIEMENS_DIRECTIONALITIES, 0),
        0x0E: ('FD', numbers_within(3, 1.01), 1e-10),               # direction, a unit vector
        0x27: ('FD', numbers_within(6, B_VALUE_LIMIT), 1e-10),      # b-matrix
    },
    (0x0043, 'GEMS_PARM_01'): {0x39: ('IS', ge_b_value, 0)},
    (0x2001, 'Philips Imaging DD 001'): {
        0x03: ('FL', one_b_value, 1e-3),
        0x04: ('CS', lambda values: len(values) == 1 and re.fullmatch('[A-Z]', values[0]) is not None, 0),  # code of the direction
    },
}
KEPT_GROUPS = frozenset(group for group, _ in KEPT_PRIVATE)
KEPT_TYPES = {'IS': int, 'US': int, 'FL': float, 'FD': float, 'CS': str}
# Multi-frame files hold such values in a private sequence of each frame.
FRAME_CREATOR, FRAME_NUMBER = 'Philips MR Imaging DD 005', 0x0F

# Where scanners keep diffusion values: (group, maker's block in capitals) -> element numbers of the b-value and of the
# direction or matrix. The directions of GE and Philips are not in the table of safe attributes, so they do not stay.
PRIVATE_DIFFUSION = {
    (0x0019, 'SIEMENS MR HEADER'): ((0x0C,), (0x0E, 0x27)),
    (0x0043, 'GEMS_PARM_01'): ((0x39,), ()),
    (0x0019, 'GEMS_ACQU_01'): ((), (0xBB, 0xBC, 0xBD)),
    (0x2001, 'PHILIPS IMAGING DD 001'): ((0x03,), ()),
    (PHILIPS_GROUP, SCALE_CREATOR.upper()): ((), (0xB0, 0xB1, 0xB2)),
    (0x0065, 'IMAGE PRIVATE HEADER'): ((0x09,), (0x37,)),       # United Imaging
}
# Older Siemens software keeps them only in a block of named values.
CSA_HEADER = (0x0029, 'SIEMENS CSA HEADER', 0x10)
_CSA_NUMBER = re.compile(rb'\s*([-+0-9.eE]+)')


def csa_number(data, name):
    """The first number of a named value in a Siemens CSA header, or None."""
    at = data.find(name + b'\0')
    if at < 0:
        return None
    # The name takes 64 bytes, five fields 20 more, and each item begins with 16 bytes that give its length.
    found = _CSA_NUMBER.match(data[at + 100:at + 164])
    try:
        return float(found[1]) if found else None
    except ValueError:
        return None
DIFFUSION_DIRECTION_KEYS = {'DiffusionGradientOrientation', 'DiffusionBMatrixSequence'}


def has_diffusion_number(element, is_b):
    """Whether a private diffusion attribute says more than zero. A value that is no number may hold one, so it counts."""
    values = [value for value in value_list(element.value) if value not in (None, '', b'')]
    try:
        numbers = [float(str(value)) for value in values]
    except ValueError:
        return True
    if is_b:
        return bool(numbers) and numbers[0] % GE_B_VALUE_OFFSET != 0
    return any(numbers)


def diffusion_kinds(elements):
    """Which of 'b-value' and 'direction' the private ones among these elements of one dataset hold."""
    kinds, creators = set(), {}
    for element in elements:        # creators come before the elements of their block
        tag = element.tag
        if tag.is_private_creator:
            creators[tag.group, tag.element & 0xFF] = str(element.value).strip().upper()
        elif (tag.group, creators.get((tag.group, tag.element >> 8)), tag.element & 0xFF) == CSA_HEADER and isinstance(element.value, bytes):
            if csa_number(element.value, b'B_value'):
                kinds.add('b-value')
                if csa_number(element.value, b'DiffusionGradientDirection') is not None:
                    kinds.add('direction')
        elif tag.is_private and element.VR != 'SQ':
            b_values, directions = PRIVATE_DIFFUSION.get((tag.group, creators.get((tag.group, tag.element >> 8))), ((), ()))
            for kind, numbers in (('b-value', b_values), ('direction', directions)):
                if tag.element & 0xFF in numbers and has_diffusion_number(element, kind == 'b-value'):
                    kinds.add(kind)
    return kinds


def loses_diffusion(ds):
    """Whether an MR image has a b-value, and holds it or its direction only in private attributes that are removed."""
    if ds.get('Modality') != 'MR':
        return False
    present, staying = set(), set()

    def visit(level, stays):
        """stays: whether private values that may stay do so here. In a private sequence, that depends on the sequence."""
        present.update(diffusion_kinds(level))
        if stays:
            staying.update(diffusion_kinds(kept_elements(level)))
        for element in level:
            kind = 'b-value' if element.keyword == 'DiffusionBValue' else 'direction' if element.keyword in DIFFUSION_DIRECTION_KEYS else None
            if kind and stays:
                staying.add(kind)
            if kind and (element.value if element.VR == 'SQ' else has_diffusion_number(element, kind == 'b-value')):
                present.add(kind)       # a public b-value counts too: the direction can be private beside it
            if element.VR == 'SQ':
                for item in element.value:
                    visit(item, stays and not element.tag.is_private)
        if stays:
            for element in kept_elements(level):
                if element.VR == 'SQ':
                    for item in element.value:
                        staying.update(diffusion_kinds(item))

    visit(ds, True)
    # Some makers fill the direction fields of every image; without a b-value they mean nothing.
    return 'b-value' in present and not present <= staying


def loses_slice_count(ds):
    """Whether an MR image is a mosaic of slices whose number stays unknown."""
    return ds.get('Modality') == 'MR' and 'MOSAIC' in value_list(ds.get('ImageType') or '') and not any(
        element.tag.group == 0x0019 and element.tag.element & 0xFF == 0x0A for element in kept_elements(ds))


_CLOCK = re.compile(r'(\d{8})?([01]\d|2[0-3])([0-5]\d)((?:[0-5]\d|60)(?:\.\d{1,6})?)(?:[+-]\d{4})?')
TIME_TOLERANCE = 0.1        # a step that agrees this well with the repetition time is known, as in functional MRI
# Where an image says when it was made, the surest first: single images, then the frames of multi-frame files.
CLOCKS = ('AcquisitionDateTime', 'AcquisitionTime', 'ContentTime', 'FrameAcquisitionDateTime', 'FrameReferenceDateTime')


def clock_seconds(value, dated):
    """A DICOM time, or a date and time if dated, in seconds; None if it is missing or not one."""
    match = _CLOCK.fullmatch(str(value or '').strip())
    if match is None or bool(match[1]) != dated:
        return None
    try:
        days = date(int(match[1][:4]), int(match[1][4:6]), int(match[1][6:])).toordinal() if dated else 0
    except ValueError:
        return None
    return days * 86400 + int(match[2]) * 3600 + int(match[3]) * 60 + float(match[4])


def kept_numbers(ds, keyword, count=1):
    """The count numbers of a public attribute, rounded, if they stay in the output; else None."""
    if keyword not in ds:
        return None
    element = ds[keyword]
    values = value_list(element.value)
    if len(values) != count or not allowed_value(split_vr(element.VR), dictionary_vrs(element.tag), element.value):
        return None
    try:
        numbers = tuple(round(float(value), 3) for value in values)
    except (TypeError, ValueError):
        return None
    return numbers if all(map(math.isfinite, numbers)) else None


def items(ds, keyword):
    """The items of a sequence; none if it is missing or holds something else."""
    return ds[keyword].value if keyword in ds and ds[keyword].VR == 'SQ' else ()


def moved_moments(ds):
    """{tag: (date, time)} of the clock values of one level that --keep-intervals could write, as they are in the source."""
    return {key: (day_text, time_text) for key, day_text, time_text in shift_dates.moments(shift_dates.level(ds), {}, False)
            if time_text is not None}


def timed_frames(ds, weighted=False):
    """(diffusion, frames) of an MR or CT image, for the time step of its series. Only small values are kept.

    Each frame that says where and when it was imaged gives (place and kind, clock readings, times that stay, repetition
    time, temporal resolution). Diffusion images repeat a place for other reasons, so their series are not judged.
    """
    if ds.get('Modality') not in ('MR', 'CT'):
        return None
    weighted = weighted or 'b-value' in diffusion_kinds(ds)
    multiframe = 'PerFrameFunctionalGroupsSequence' in ds
    shared = next(iter(items(ds, 'SharedFunctionalGroupsSequence')), pydicom.Dataset())
    found = []
    for frame in items(ds, 'PerFrameFunctionalGroupsSequence') if multiframe else (None,):
        def of(group):
            """Where the frame, or all frames, or a single image holds the attributes of one group."""
            if frame is None:
                return ds
            return next(iter(items(frame, group) or items(shared, group)), pydicom.Dataset())
        weighted = weighted or any(kept_numbers(of('MRDiffusionSequence'), 'DiffusionBValue') or ())
        position = kept_numbers(of('PlanePositionSequence'), 'ImagePositionPatient', 3)
        orientation = kept_numbers(of('PlaneOrientationSequence'), 'ImageOrientationPatient', 6)
        times = of('FrameContentSequence') if multiframe else ds
        moments = moved_moments(times)
        clocks = tuple((key, seconds, moments.get(pydicom.datadict.tag_for_keyword(key), ('', '')))
                       for key in (CLOCKS[3:] if multiframe else CLOCKS[:3])
                       if (seconds := clock_seconds(times.get(key), key.endswith('DateTime'))) is not None)
        if position is None or orientation is None or not clocks:
            continue
        frame_type = of('MRImageFrameTypeSequence' if ds.Modality == 'MR' else 'CTImageFrameTypeSequence').get('FrameType')
        kind = (kept_numbers(of('MREchoSequence'), 'EffectiveEchoTime' if multiframe else 'EchoTime'),
                kept_numbers(of('MRModifierSequence'), 'InversionTimes' if multiframe else 'InversionTime'),
                tuple(map(str, value_list(frame_type or ds.get('ImageType') or ''))))
        told = (kept_numbers(ds, 'TriggerTime'), kept_numbers(ds, 'FrameReferenceTime'),
                kept_numbers(of('TemporalPositionSequence'), 'TemporalPositionTimeOffset'),
                kept_numbers(of('CardiacSynchronizationSequence'), 'NominalCardiacTriggerDelayTime'))
        repetition = kept_numbers(of('MRTimingAndRelatedParametersSequence'), 'RepetitionTime')
        resolution = kept_numbers(ds, 'TemporalResolution')
        found.append(((position, orientation, kind), clocks, told, repetition and repetition[0],
                      bool(resolution and resolution[0] > 0)))
    return bool(weighted), tuple(found)


def clock_steps(key, readings):
    """The steps between the different times of one clock at one place."""
    times = sorted(readings)
    if len(times) > 1 and not key.endswith('DateTime') and times[-1] - times[0] > 43200:    # a time without a date, past midnight
        times = sorted(seconds + 86400 * (seconds < 43200) for seconds in times)
    return [after - before for before, after in zip(times, times[1:])]


def step_is_moved(frames, steps, shift):
    """Whether the moved dates and times of one place still give these steps: a clock that shows them is written for every
    image, all on one day, because the hours between days are lost."""
    for key in CLOCKS:
        found = [(seconds, moment) for clocks, *_ in frames for name, seconds, moment in clocks if name == key]
        other = clock_steps(key, {seconds for seconds, _ in found})
        if (len(other) == len(steps) and all(abs(one - two) <= TIME_TOLERANCE for one, two in zip(steps, other)) and
                len({day_text for _, (day_text, _) in found}) == 1 and
                all(shift.written(pydicom.datadict.tag_for_keyword(key), *moment) for _, moment in found)):
            return True
    return False


def time_step_lost(timings, shift=None):
    """Whether the images of one series repeat a place at times that are removed, and nothing that stays gives the step.

    shift is the shift_dates.Shift of a folder whose dates are moved.
    """
    if any(weighted for weighted, _ in timings):
        return False
    places = {}
    for _, frames in timings:
        for key, *values in frames:
            places.setdefault(key, []).append(values)
    steps, repetitions, moved = [], [], shift is not None
    for frames in places.values():
        readings = {}
        for clocks, *_ in frames:
            for key, seconds, _ in clocks:
                readings.setdefault(key, set()).add(seconds)
        # Some series repeat one acquisition time and state their time points in the next clock.
        key = next((key for key in CLOCKS if len(readings.get(key, ())) > 1), None)
        if key is None:
            continue
        here = clock_steps(key, readings[key])
        moved = moved and step_is_moved(frames, here, shift)
        _, told, repetition, resolution = zip(*frames)
        if any(resolution) or any(len(set(values) - {None}) > 1 for values in zip(*told)):
            return False
        steps += here
        repetitions += [value / 1000 for value in repetition if value and value > 0]
    if not steps or moved:
        return False
    repetition = statistics.median(repetitions) if repetitions else None
    return not (repetition and abs(statistics.median(steps) - repetition) <= TIME_TOLERANCE * repetition)


def mark_lost_time_steps(records, shift=None):
    """Mark every image of the series of one patient folder whose time step is lost, and drop what was read for that.

    shift is given if the dates of the folder are moved."""
    series = {}
    for record in records:
        if record.timing is not None:
            series.setdefault(record.series[1], []).append(record)
    for found in series.values():
        lost = time_step_lost([record.timing for record in found], shift)
        for record in found:
            record.loses_time_step, record.timing = lost, None


def may_stay(element, creator):
    """Whether a private element, no sequence, is one of the values that stay, in the form the table gives it."""
    vr, test, noise = KEPT_PRIVATE.get((element.tag.group, creator), {}).get(element.tag.element & 0xFF, (None, None, 0))
    if vr is None or element.VR != vr:
        return False
    values = value_list(element.value)
    return (bool(values) and all(isinstance(value, KEPT_TYPES[vr]) for value in values) and test(values) and
            not any(noise and 0 < abs(value) < noise for value in values))


def kept_elements(ds, frames=True):
    """New copies of the private elements of one dataset that stay, each block with its creator."""
    kept = []
    for block in sorted(tag for tag in ds.keys() if tag.group in KEPT_GROUPS and tag.is_private_creator):
        group, first = block.group, block.element << 8
        # The creator is written as a new text, whatever VR the file declares for it.
        stated = ds[block].value
        creator = next((known for known_group, known in KEPT_PRIVATE if known_group == group and known == stated and
                        (frames or known.startswith('Philips'))), None)
        found = []
        if creator:
            for last, (vr, _, noise) in KEPT_PRIVATE[group, creator].items():
                tag = (group, first | last)
                if tag not in ds or ds[tag].VR != vr:
                    continue
                values = value_list(ds[tag].value)
                if not values or not all(isinstance(value, KEPT_TYPES[vr]) for value in values):
                    continue
                values = [int(value) if vr == 'IS' else 0.0 if noise and abs(value) < noise else value for value in values]
                element = pydicom.dataelem.DataElement(tag, vr, values if len(values) > 1 else values[0])
                if may_stay(element, creator):
                    found.append(element)
        elif group == PHILIPS_GROUP and stated == FRAME_CREATOR and frames:
            creator, tag = FRAME_CREATOR, (group, first | FRAME_NUMBER)
            if tag in ds and ds[tag].VR == 'SQ':
                items = []
                for item in ds[tag].value:
                    items.append(pydicom.Dataset())
                    for element in kept_elements(item, frames=False):
                        items[-1].add(element)
                if any(items):
                    found = [pydicom.dataelem.DataElement(tag, 'SQ', items)]
        if found:
            kept += [pydicom.dataelem.DataElement(block, 'LO', creator), *found]
    return kept


# Sequences that multi-frame images must have, but may be empty. Their items can hold free text.
EMPTIED_SEQUENCES = {0x00400555}        # AcquisitionContextSequence


def standard_uid(uid):
    """Whether DICOM itself defines this UID, such as the frame of reference of a brain atlas. It says nothing about a patient."""
    return uid in pydicom.uid.UID_dictionary


def clean(ds, patient, uid_map, shift=None, key=None):
    """Apply the policy to one dataset and everything nested in it.

    The dictionary decides what a tag means; the VR a file declares can only make the treatment stricter.
    shift is a shift_dates.FileShift if the listed dates and times of this file are moved instead of emptied. New UIDs
    are random, or derived from key, a project_key.ProjectKey; patient is then the folder they belong to.
    """
    def remap(value):
        if value and value not in uid_map:
            uid_map[value] = key.uid(patient, value) if key else generate_uid()
        return uid_map[value] if value else ''

    moved = shift.values(ds) if shift else {}          # from the values as they are in the source
    inner = {name: option for name, option in (('shift', shift), ('key', key)) if option}     # for the items
    kept = kept_elements(ds)
    for tag in [tag for tag in ds.keys() if tag.is_private]:
        del ds[tag]
    for element in list(ds):
        tag, keyword, sequence = element.tag, element.keyword, element.VR == 'SQ'
        declared, known, meanings = split_vr(element.VR), dictionary_vrs(tag), effective_vrs(element)
        if tag in PIXEL_VALUE_TAGS and declared & (BINARY_VRS | {'UN', 'SQ'}):
            # Emptied, not removed: unused_bits must not find the written file clearer than it was.
            ds[tag] = pydicom.dataelem.DataElement(tag, 'US', None)
        elif tag in REMOVE_TAGS or tag.group in FOREIGN_GROUPS or tag.group & 0xFF00 == 0x5000:
            del ds[tag]
        elif tag in EMPTIED_SEQUENCES:
            rewrite(ds, tag, [])
        elif 'UN' in declared or not (known or tag in CLEAR_TAGS):
            # Uninterpreted bytes and tags without a known meaning may carry identity.
            del ds[tag]
        elif keyword in {'PatientName', 'PatientID'}:
            rewrite(ds, tag, patient)
        elif 'SQ' in meanings and meanings != {'SQ'}:
            # A sequence tag that holds something else, or the reverse.
            del ds[tag]
        elif keyword in REPLACED_VALUES:
            rewrite(ds, tag, REPLACED_VALUES[keyword])
        elif kept_orientation_type(element):
            pass
        elif (tag.group == 0x0010 and keyword not in RETAINED_PATIENT_KEYS) or keyword in REMOVE_KEYS or tag in CLEAR_TAGS or meanings & FREE_TEXT_VRS:
            # Free-text (LT/ST/UT) and URL (UR) values can carry identity; none is in the retention contract.
            if sequence:
                del ds[tag]
            else:
                # Keep required type-2 attributes present with empty values.
                element.value = ''
        elif 'UI' in known:
            values = uid_values(element)
            if values is None:
                del ds[tag]
            else:
                values = [(value if valid_uid(value) else '') if preserves_uid(keyword) else
                          value if standard_uid(value) and keyword not in OWN_UID_KEYS else remap(value) for value in values]
                rewrite(ds, tag, values if len(values) > 1 else ''.join(values))
        elif tag in moved:
            element.value = moved[tag]
        elif meanings & IDENTITY_VRS:
            element.value = ''
        elif sequence:
            for item in element.value:
                clean(item, patient, uid_map, **inner)
        elif 'AS' in known:
            rewrite(ds, tag, published_age(element.value))
        elif meanings & BINARY_VRS:
            if tag not in RETAINED_BINARY_TAGS or not declared <= BINARY_VRS | {'US', 'SS'}:
                del ds[tag]
        elif meanings & SHORT_TEXT_VRS:
            if tag not in RETAINED_TEXT_TAGS or not declared <= SHORT_TEXT_VRS | {'CS'}:
                element.value = ''
        elif not allowed_value(declared, known, element.value):
            element.value = ''
    for element in kept:
        ds.add(element)
    if getattr(ds, 'file_meta', None) is not None:      # the file itself, not an item in it
        for tag, value in cleaned_payload(ds).items():
            if value is None:
                del ds[tag]
            else:
                ds[tag].value = value
        serial = required_serial(ds)
        if serial is not None:      # the file's own equipment; a serial number in an item stays empty
            rewrite(ds, serial.tag, 'REMOVED')
        grids = deformation_grids(ds)

        def only_in_grids(item, element):
            if element.tag == VECTOR_GRID and not any(item is grid for grid in grids):
                del item[element.tag]
        ds.walk(only_in_grids)


def learn(own, ds):
    """Note the names, numbers and dates in a source file that a label of the same patient could repeat."""
    try:
        declared = pydicom.charset.convert_encodings(ds.get('SpecificCharacterSet') or '')[0]
    except (LookupError, TypeError, ValueError):
        declared = 'iso8859'
    output = str(ds.get('DeidentificationMethod') or '').startswith('DICOM Anonymizer policy ')
    for element in ds.iterall():
        if output and element.keyword in ('PatientID', 'PatientName') and str(element.value).lstrip('0') == own.patient.lstrip('0'):
            continue        # an earlier run wrote the folder number there; the source does not record it
        meanings = dictionary_vrs(element.tag) or split_vr(element.VR)      # private tags have only the declared VR
        if 'PN' in meanings:
            kind = 'name' if element.tag.group == 0x0010 else 'staff'
        else:
            kind = 'date' if meanings & {'DA', 'DT'} else LEARNED_TAGS.get(element.tag)
        if kind:
            for value in value_list(element.value):
                if value is not None:
                    own.learn(kind, value.decode('utf-8', 'replace') if isinstance(value, bytes) else str(value))
                if kind == 'name':
                    learn_other_readings(own, value, declared)


_NAME_PARTS = re.compile('[ -/:;=^_]+')      # what stands between the parts of a name: spaces and signs


def learn_other_readings(own, name, declared):
    """Note what else the bytes of a patient name can spell, because files of one patient can declare different character sets.

    text_encoding() judges each text by itself, so a label can be read in another way than the name although the same
    program wrote both. What the name looks like in each of these readings is looked for as it stands.
    """
    written = getattr(name, 'original_string', None)
    if not isinstance(written, bytes) or written.isascii() or b'\x1b' in written:
        return
    try:
        own.learn('name', written.decode('utf-8'))
    except UnicodeDecodeError:
        if set(name.encodings or ()) <= _LATIN:
            own.learn('unread', written.decode('iso8859'))
    right = {part.casefold() for part in _NAME_PARTS.split(str(name))}
    readings = [encoding for encoding in dict.fromkeys((declared, 'utf-8', 'iso8859')) if known_encoding(encoding)]
    for stored in readings:
        try:
            text = written.decode(stored)
        except UnicodeDecodeError:
            continue
        no_latin = re.search('[\x80-\x9f]', text)           # these are control characters there
        for part in {part for form in (text, text.upper(), text.lower(), text.title()) for part in _NAME_PARTS.split(form)}:
            for reading in readings:
                if part.isascii() or reading == stored and not no_latin:
                    continue
                try:
                    misread = part.encode(stored).decode(reading, 'replace')
                except UnicodeEncodeError:
                    continue
                if reading == stored or misread.casefold() not in right:
                    own.learn('misread', misread)


def known_encoding(name):
    try:
        codecs.lookup(name)
    except LookupError:
        return False
    return True


def hide_names(ds, own):
    """Replace what identifies the patient in the labels that clean() kept, at every nesting level."""
    for element in ds.iterall():
        if element.tag in LABEL_TAGS and element.value:
            labels = [str(label) for label in value_list(element.value)]
            hidden = [own.structure(label) if element.keyword == 'ROIName' else own.hide(label) for label in labels]
            if hidden != labels:
                element.value = hidden if len(hidden) > 1 else hidden[0]
                own.masked.update((element.keyword, label) for label, new in zip(labels, hidden) if new != label)


def markers(moved):
    """The statements of one file; moved says that its dates are moved instead of removed."""
    return {**OUTPUT_MARKERS, 'LongitudinalTemporalInformationModified': 'MODIFIED'} if moved else OUTPUT_MARKERS


def mark(ds, patient, moved=False):
    """Write the pseudonym and the de-identification statements at the top level, present in the source or not."""
    for keyword, value in {'PatientName': patient, 'PatientID': patient, **markers(moved)}.items():
        rewrite(ds, pydicom.datadict.tag_for_keyword(keyword), value)


def _sidecar_call(operation, *args, **kwargs):
    # Adapter for explicitly enabled sidecar processing. Default-mode inventory
    # checks use a separate adapter without invoking sidecar scanning/cleaning.
    import sidecar_deid
    try:
        return operation(*args, **kwargs)
    except sidecar_deid.SidecarDestinationError as error:
        raise output_error(error.os_error) from None
    except sidecar_deid.SidecarError as error:
        raise BatchError(str(error)) from None
    except OSError:
        raise BatchError('JSON sidecar files cannot be read or checked. Keep input unchanged and retry.') from None


def _seal_dicom_inventory(staging, identity, written, report_path, cancellation):
    """Reuse the strict inventory check without enabling JSON-sidecar processing."""
    sidecar_deid = _sibling('sidecar_deid')

    def require_owned_root():
        current = destination_operation(staging.lstat)
        if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != identity:
            raise BatchError('The staging location changed before publication. No output was published.')

    require_owned_root()
    try:
        sidecar_deid.seal_staging_inventory(
            staging, dicom_paths=[path for path, _patient in written],
            sidecar_paths=[], report_path=report_path,
            cancel_check=lambda: _sidecar_cancel(cancellation))
    except sidecar_deid.SidecarDestinationError as error:
        raise output_error(error.os_error) from None
    except sidecar_deid.SidecarError as error:
        raise BatchError(str(error)) from None
    except OSError as error:
        raise output_error(error) from None
    require_owned_root()


def _verify_module():
    return _sibling('verify_output')


def _sidecar_output_operation(operation, *args):
    import sidecar_deid
    try:
        return operation(*args)
    except OSError as error:
        raise output_error(error) from None
    except sidecar_deid.SidecarError as error:
        if isinstance(error.__cause__, OSError):
            raise output_error(error.__cause__) from None
        raise


def _sidecar_scan(source, cancellation, progress=None, leave_out=None):
    import sidecar_deid
    return _sidecar_call(sidecar_deid.scan_sidecars, source, cancel_check=lambda: _sidecar_cancel(cancellation), progress=progress,
                         leave_out=leave_out)


def check_batch(source, cancellation, progress, clean_json_sidecars=False, leave_out=None, intervals=None):
    """Check the input and announce what was found. Returns the files, patient folders and sidecars to write, the number of
    excluded files, the folders named with a recorded number and the state of each folder. intervals is planned here."""
    source = Path(source).absolute()
    leave_out = LeaveOut() if leave_out is None else leave_out
    sidecars, fields = [], {}
    try:
        options = {'intervals': intervals} if intervals is not None else {}
        records, patients, excluded = scan(source, progress=cancellation.watched(progress), leave_out=leave_out, **options)
        if intervals is not None:
            intervals.plan()
            for patient in patients:
                mark_lost_time_steps([record for record in records if record.patient == patient['id']], intervals.shifts[patient['id']])
        if clean_json_sidecars:
            sidecars = _sidecar_scan(source, cancellation, progress=progress, leave_out=leave_out)
        cancellation.check()
    except Exception:
        # A cancel in the middle of a file can look like a damaged file.
        cancellation.check()
        raise
    if clean_json_sidecars:
        excluded = max(0, excluded - len(sidecars) - leave_out.sidecars)
        fields['sidecar_files'] = len(sidecars)
    if leave_out:
        fields['left_out'] = leave_out.fields(folders=True)
    fields.update(values_lost(records))
    if intervals is not None:
        fields['time_intervals'] = intervals.fields()
    numbers, states = record_numbers(records), folder_states(source, records)
    if numbers:
        fields['record_numbers'] = {'patients': numbers}
    rows = [{**patient, 'state': states[patient['id']]} for patient in patients]
    progress('scan', patients=rows, total_files=len(records), excluded_files=excluded, **fields)
    return records, patients, excluded, sidecars, numbers, states


RECORD_NUMBERS = ('{}, for example as the patient ID. The folder number is written to the output as patient name and ID. '
                  'Rename such folders with study numbers, or confirm that these numbers may be in the output.')


def record_numbers(records):
    """The patient folders whose number their own files record, for example as the patient ID. It would be in the output."""
    return sorted({record.patient for record in records if record.words is not None and record.words.names_folder()}, key=finder_order)


def values_lost(records):
    """For the events and the report: how many images lose diffusion values, their slice count or the time step, or hold data above
    their stored bits, if any do."""
    counts = {'unused_bits_cleared': sum(record.clears_unused_bits for record in records),
              'unused_bits_unclear': sum(record.keeps_unused_bits for record in records),
              'diffusion_values_removed': sum(record.loses_diffusion for record in records),
              'mosaics_without_count': sum(record.loses_slice_count for record in records),
              'time_steps_removed': sum(record.loses_time_step for record in records)}
    return {name: count for name, count in counts.items() if count}


def folder_states(source, records):
    """A number for the DICOM files of each patient folder that are to be written. Another one means that they are no longer the same."""
    states = {}
    for record in sorted(records, key=lambda record: record.path.as_posix()):
        line = f'{record.path.relative_to(source).as_posix()}\0{record.signature[2]}\0{record.signature[3]}\n'
        states.setdefault(record.patient, hashlib.sha256()).update(line.encode('utf-8', 'surrogateescape'))
    return {patient: state.hexdigest()[:32] for patient, state in states.items()}


def _sidecar_cancel(cancellation):
    if cancellation.requested:
        cancellation.cancel()


def _journal_mark(operation, phase, **values):
    if operation is None:
        return
    from operation_journal import JournalError
    try:
        operation.mark(phase, **values)
    except (OSError, JournalError):
        raise BatchError('The local recovery record could not be saved. Check local storage and permissions before retrying.') from None


def run(source, destination, progress=emit, audit=True, *, cancellation=None, clean_json_sidecars=False, journal=None, leave_out=None,
        list_labels=False, accept_record_numbers=(), expect_folders=None, summary=False,
        keep_intervals=False, key_file=None):
    """accept_record_numbers: folders that may be named with a number of their files. expect_folders: folder -> its state in the check."""
    cancellation = cancellation or Cancellation()
    leave_out = LeaveOut() if leave_out is None else leave_out
    source = Path(source).absolute()
    destination = Path(destination).absolute()
    if destination_operation(destination.exists) or destination_operation(destination.is_symlink):
        raise BatchError('The output folder already exists. Choose a new output folder.', output_issue='conflict')
    src_real = source.resolve()
    dst_real = destination_operation(destination.resolve)
    if lies_in(dst_real, src_real) or lies_in(src_real, dst_real):
        raise BatchError('The output must be separate from the input folder, with neither inside the other.', output_issue='conflict')
    if not destination_operation(destination.parent.is_dir):
        raise BatchError('The output parent folder does not exist. Choose an existing location.', output_issue='unavailable')
    if journal is not None:
        journal_path = Path(journal).absolute().resolve()
        if lies_in(journal_path, src_real) or lies_in(journal_path, dst_real):
            raise BatchError('Recovery records must be stored separately from input and completed output.')
    project_key = None if key_file is None else read_project_key(key_file, src_real, dst_real)     # before the input is scanned
    progress = cancellation.watched(progress)
    intervals = shift_dates.Intervals(project_key.days if project_key else None) if keep_intervals else None
    records, patients, excluded, sidecars, numbers, states = check_batch(source, cancellation, progress, clean_json_sidecars, leave_out,
                                                                         intervals)
    if expect_folders is not None and expect_folders != states:
        raise BatchError('The files of the batch are no longer the ones that were checked. Check the batch again before processing it.',
                         blocked={'batch_changed': True})
    if refused := [number for number in numbers if number not in accept_record_numbers]:
        raise BatchError(RECORD_NUMBERS.format(f'Patient folder {refused[0]} is named with a number that its files record' if len(refused) == 1 else
                                               f'Patient folders {folder_list(refused)} are named with numbers that their files record'),
                         blocked={'record_numbers': {'patients': refused}})
    check_disk_space(records, destination.parent, **({'sidecars': sidecars} if clean_json_sidecars else {}))
    staging = None
    staging_identity = None
    publication_succeeded = False
    operation = None
    current = None          # the file being cleaned and written, which is named if that fails
    try:
        if journal is not None:
            from operation_journal import OperationJournal, JournalError
            try:
                operation = OperationJournal(journal, destination)
            except (OSError, JournalError):
                raise BatchError('A local recovery record could not be created. Check local storage and permissions before retrying.') from None
        # Capture ownership before honoring a signal delivered during allocation.
        cancellation.deferred = True
        staging = Path(destination_operation(tempfile.mkdtemp, prefix='.dicom-batch-', dir=destination.parent))
        created = destination_operation(staging.lstat)
        staging_identity = (created.st_dev, created.st_ino)
        _journal_mark(operation, "allocated", staging=staging, identity=staging_identity)
        cancellation.deferred = False
        if cancellation.requested:
            cancellation.cancel()
        # Each patient folder has its own new UIDs. A device or a missing file that two of them name would link them otherwise.
        uid_maps, series_map, counters = {}, {}, {}
        own_words = {}                          # patient folder -> what its labels must not hold
        forbidden_uids, written = set(), []
        sources = None if intervals is None else {}     # written file of a moved folder -> (folder, its listed source values)
        references = []                         # (patient folder, UIDs of the images) for each file, after cleaning
        registrations = Registrations()
        for index, record in enumerate(records, 1):
            current = record
            ds = stable_read(record.path, record.signature)
            validate(ds)
            if file_uid(ds, 'SOPInstanceUID') != record.sop or str(ds.get('PatientID', '')).strip() != record.identity:
                raise BatchError('The input changed during processing. Keep input files unchanged and retry.')
            if audit:
                source_uids(ds, forbidden_uids)
                forbidden_uids.update(str(v) for v in (ds.file_meta.get('MediaStorageSOPInstanceUID'),) if v)
            own = own_words.setdefault(record.patient, record.words or patient_words.PatientWords(record.patient))
            if record.words is None:
                learn(own, ds)
            shift = intervals.shifts[record.patient] if intervals is not None else None
            before = dict(shift_dates.levels(ds)) if shift and audit else None
            options = {'shift': shift.file(ds)} if shift else {}           # only what is asked for
            if project_key:
                options['key'] = project_key
            clean(ds, record.patient, uid_maps.setdefault(record.patient, {}), **options)
            references.append((record.patient, image_references(ds)))
            registrations.add(ds, record.patient)
            hide_names(ds, own)
            mark(ds, record.patient, shift is not None)
            ds.preamble = b'\0' * 128
            # Rebuild file meta to exclude original implementation identifiers and titles.
            transfer = ds.file_meta.TransferSyntaxUID
            ds.file_meta = pydicom.dataset.FileMetaDataset()
            ds.file_meta.TransferSyntaxUID = transfer
            ds.file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
            ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
            patient_series = series_map.setdefault(record.patient, {})
            if record.series not in patient_series:
                patient_series[record.series] = len(patient_series) + 1
            series_number = patient_series[record.series]
            key = (record.patient, series_number)
            counters[key] = counters.get(key, 0) + 1
            folder = staging / record.patient / f'Series_{series_number:04d}'
            # Not parents=True: under a renamed output parent it would make the staging folder a second time.
            destination_operation(folder.parent.mkdir, exist_ok=True)
            destination_operation(folder.mkdir, exist_ok=True)
            out_path = folder / f'Image_{counters[key]:06d}.dcm'
            destination_operation(ds.save_as, out_path, enforce_file_format=True)
            written.append((out_path, record.patient))
            if before is not None:
                sources[out_path] = (record.patient, before)
            current = None
            if index % 10 == 0 or index == len(records):
                progress('progress', patient_id=record.patient, processed=index, total_files=len(records))
        sidecar_written = []
        if clean_json_sidecars:
            import sidecar_deid
            sidecar_written, sidecar_summary = _sidecar_call(
                sidecar_deid.clean_sidecars_to_staging, sidecars, staging,
                progress=progress, cancel_check=lambda: _sidecar_cancel(cancellation),
                output_operation=_sidecar_output_operation)
        owners = {uid_maps[record.patient].get(record.sop): record.patient for record in records}
        references, linked = count_references(references, owners), registrations.counts(owners)
        labels = KeptLabels() if list_labels and audit else None
        audit_summary = (self_audit(staging, written, forbidden_uids, progress=progress, own_words=own_words, references=references, registrations=linked,
                                    labels=labels, **({} if sources is None else {'sources': sources}))
                         if audit else {'result': 'skipped', 'files_audited': 0})
        # How many different labels were changed, per attribute. The labels themselves are not reported.
        masked = Counter(keyword for own in own_words.values() for keyword, _label in own.masked)
        if clean_json_sidecars:
            sidecar_audit = _sidecar_call(sidecar_deid.audit_sidecars, staging, sidecar_written,
                                        progress=progress, cancel_check=lambda: _sidecar_cancel(cancellation))
            sidecar_summary = sidecar_summary.with_audit(sidecar_audit.files_audited)
        progress('phase', name='finalizing')
        forbidden_uids = None
        changed = {}                            # what an option says differently than POLICY
        if intervals is not None:
            changed['dates_times'] = ('listed dates moved back by a number of days that the private project key and the patient folder give'
                                      if project_key else 'listed dates moved back by a random number of days for each patient folder') + (
                                      '; times counted from the first of each day; all other dates and times cleared')
        if project_key:
            changed['uids'] = ('new non-class UIDs derived from a private project key, the patient folder and the source UID, never the same '
                               'in two patient folders; whoever holds the key and the original UIDs can match them. UIDs that DICOM itself '
                               'defines are kept, and the batch checks are those of every run')
        report = {'policy': {**POLICY, **changed} if changed else POLICY, 'software': environment_info(), 'patients': patients,
                  'patient_count': len(patients), 'total_files': len(records), 'excluded_files': excluded,
                  'masked_labels': dict(sorted(masked.items())), 'rtstruct_image_references': references, **linked, 'self_audit': audit_summary,
                  'audit_coverage': audit_coverage(audit_summary, len(written),
                                                   sidecar_summary if clean_json_sidecars else None)}
        if leave_out:
            report['left_out'] = leave_out.fields()
        report.update(values_lost(records))
        if intervals is not None:
            report['time_intervals'] = intervals.fields()
        if project_key:
            report['project_key'] = True
        if numbers:
            report['record_numbers_accepted'] = len(numbers)
        if clean_json_sidecars:
            report['json_sidecars'] = sidecar_deid.sidecar_report(sidecar_summary)
        text = summary_text(report) if summary else None      # before publication, so that a failure publishes nothing
        report_path = staging / 'anonymization-report.json'
        destination_operation(report_path.write_text, json.dumps(report, indent=2) + '\n')
        destination_operation(remove_companions, staging)
        if clean_json_sidecars:
            _sidecar_call(sidecar_deid.seal_staging_inventory, staging,
                          dicom_paths=[path for path, _patient in written],
                          sidecar_paths=[item.output for item in sidecar_written], report_path=report_path,
                          sidecar_expectations=sidecar_written,
                          cancel_check=lambda: _sidecar_cancel(cancellation))
        else:
            _seal_dicom_inventory(staging, staging_identity, written, report_path, cancellation)
        # Recheck before publication; rename is atomic. macOS exclusive rename prevents races.
        if destination_operation(destination.exists) or destination_operation(destination.is_symlink):
            raise BatchError('The output folder appeared during processing. Choose another output folder.', output_issue='conflict')
        _journal_mark(operation, "publishing")
        cancellation.begin_publication()
        publish(staging, destination)
        publication_succeeded = True
        _journal_mark(operation, "published")
        staging = None
        result = dict(processed=len(records), total_files=len(records), patients=len(patients), excluded_files=excluded, audited_files=audit_summary['files_audited'],
                      masked_labels=sum(masked.values()), rtstruct_image_references=references, **linked)
        if leave_out:
            result['left_out'] = leave_out.fields()
        result.update(values_lost(records))
        if intervals is not None:
            result['time_intervals'] = intervals.fields()
        if project_key:
            result['project_key'] = True
        if numbers:
            result['record_numbers_accepted'] = len(numbers)
        if clean_json_sidecars:
            result.update(sidecar_files=sidecar_summary.files_written, sidecar_audited_files=sidecar_summary.files_audited)
        if text is not None:
            progress('summary', text=text)
        if labels is not None:
            for fields in labels.events():
                progress('kept_labels', **fields)
        progress('complete', **result)
        return result
    except Exception as original:
        cancelled = cancellation.requested          # also if the library turned it into another error
        # A second Cancel must not interrupt cleanup or replace the first failure.
        cancellation.deferred = True
        if publication_succeeded:
            raise BatchError(
                'The completed output was published, but completion could not be confirmed. '
                'Check the output folder before retrying.', output_published=True) from original
        if cancelled and not getattr(original, 'cancelled', False):
            original = BatchError(CANCELLED, cancelled=True)
        elif current is not None and leave_out.companions is not None and (not isinstance(original, BatchError) or str(original) == INPUT_UNREADABLE):
            # Only the place of the file: the text of an exception can quote values from it.
            failure = INPUT_UNREADABLE if isinstance(original, BatchError) else PROCESSING_FAILURE
            try:
                original = BatchError(f'{failure} File: {leave_out.companions.blocked.conflicts.file_path(current)}.')
            except OSError:                         # the input folder went away: the staging folder must be removed all the same
                original = BatchError(failure)
        if staging is None:
            try:
                _journal_mark(operation, "cleaned")         # nothing was created
            except BatchError:
                pass
        else:
            try:
                remove_staging(staging, staging_identity)
                try:
                    _journal_mark(operation, "cleaned")
                except BatchError:
                    pass  # Preserve the primary failure; a stale record is conservative.
            except OSError as cleanup_error:
                owned_path = None if staging_identity is None or isinstance(cleanup_error, StagingOwnershipError) else str(staging)
                recovery = (
                    ' The staging folder ownership could not be confirmed. Inspect the output location before retrying.'
                    if staging_identity is None else
                    ' The staging folder could not be found. It may still be on the output drive or in a renamed folder, and only you can '
                    'remove it. Look there for a hidden folder whose name starts with .dicom-batch- before retrying.'
                    if isinstance(cleanup_error, StagingMissingError) else
                    ' The staging location changed and could not be cleaned safely. Inspect the output location before retrying.'
                    if owned_path is None else
                    ' Incomplete output could not be removed. Remove the staging folder before retrying.')
                message = str(original) if isinstance(original, BatchError) else PROCESSING_FAILURE
                raise BatchError(
                    message + recovery,
                    cancelled=isinstance(original, BatchError) and original.cancelled,
                    cleanup_failed=True, staging_path=owned_path,
                    output_issue=getattr(original, 'output_issue', None),
                    required_bytes=getattr(original, 'required_bytes', None),
                    available_bytes=getattr(original, 'available_bytes', None)) from original
        raise original


AUDIT_FAILURE = 'The pre-publication self-audit found retained identifying metadata. No output was published.'
REFERENCE_FAILURE = ('The pre-publication self-audit found structure sets or registrations that do not refer to the same images and frames '
                     'as before they were written. '
                     'No output was published.')
STAGED_UNREADABLE = 'A staged output file could not be re-read for the self-audit. No output was published.'
DISK_MARGIN_BYTES = 32 * 1024 * 1024
# Value representations that can carry a copied UID string; numeric VRs are excluded to avoid false positives.
UID_CARRYING_VRS = {'UI', 'LO', 'LT', 'SH', 'ST', 'UT', 'UC', 'UR', 'CS', 'AE'}


# Sequences whose items point to images. Other references of a structure set (the study, earlier structure sets,
# performed procedure steps) name objects that are not expected in the output.
IMAGE_REFERENCE_SEQUENCES = frozenset({'ContourImageSequence', 'ReferencedImageSequence'})


# The same for registrations: the registered images, the other instances they list and what a matrix was made from.
REGISTRATION_REFERENCE_SEQUENCES = frozenset({
    'ReferencedImageSequence', 'ReferencedInstanceSequence', 'SourceImageSequence', 'SourceInstanceSequence',
    'UsedFiducialsSequence', 'UsedSegmentsSequence', 'UsedRTStructureSetROISequence'})


def referenced_instances(ds, sequences):
    """The different instance UIDs in the items of these sequences, at every nesting level."""
    found = set()
    for element in ds.iterall():
        if element.keyword in sequences and element.VR == 'SQ':
            for item in element.value or ():
                if 'ReferencedSOPInstanceUID' in item:
                    found.update(uid for uid in uid_values(item['ReferencedSOPInstanceUID']) or () if uid)
    return found


def image_references(ds):
    """The UIDs of the different images a structure set refers to; nothing for other files."""
    return referenced_instances(ds, IMAGE_REFERENCE_SEQUENCES) if ds.get('Modality') == 'RTSTRUCT' else set()


def count_references(references, owners):
    """Where the images are that structure sets refer to.

    references: (patient folder, UIDs) of each structure set; owners: image UID -> patient folder, for all written files.
    """
    counts = dict(in_output=0, not_in_output=0, in_other_patient=0)
    for patient, uids in references:
        for owner in map(owners.get, uids):
            counts['not_in_output' if owner is None else 'in_output' if owner == patient else 'in_other_patient'] += 1
    return counts


class Registrations:
    """What the written registrations refer to, and the frames of reference of the written images and doses."""
    FIELDS = ('registration_references', 'registrations_without_frame')

    def __init__(self):
        self.files, self.frames = [], {}

    def add(self, ds, patient):
        if ds.get('Modality') in ('MR', 'CT', 'RTDOSE'):
            self.frames.setdefault(patient, set()).add(file_uid(ds, 'FrameOfReferenceUID'))
        elif is_registration(ds):       # the frames that DICOM defines, such as an atlas, are not among linked_uids()
            self.files.append((patient, referenced_instances(ds, REGISTRATION_REFERENCE_SEQUENCES), linked_uids(ds)[0]))

    def counts(self, owners):
        """The fields of the report; none if no registration was written."""
        if not self.files:
            return {}
        counts = {self.FIELDS[0]: count_references([(patient, uids) for patient, uids, _ in self.files], owners)}
        if without := sum(bool(frames - self.frames.get(patient, set())) for patient, _, frames in self.files):
            counts[self.FIELDS[1]] = without
        return counts


LABELS_LISTED = 5000            # different labels in one kept_labels event,
LABELS_BYTES = 4 << 20          # as far as they fit: the app reads lines of up to 8 MiB
LABELS_TOTAL = 100_000          # different labels in all these events
LABEL_FOLDERS = 20              # folder numbers named for each label


class KeptLabels:
    """The different texts kept in an output, collected for review on request. They are never stored."""
    def __init__(self):
        self.found = {}         # (attribute, text) -> [files, patient folders]
        self.complete = True

    def add(self, ds, patient):
        texts = {(element.keyword, str(value)) for element in ds.iterall() if element.tag in RETAINED_TEXT_TAGS
                 for value in value_list(element.value) if value}
        for entry in texts:
            if entry not in self.found:
                # One that cannot fit an event of its own, with its other fields and folder numbers, is not listed.
                if len(self.found) == LABELS_TOTAL or len(json.dumps(entry)) + 60 > LABELS_BYTES:
                    self.complete = False
                    continue
                self.found[entry] = [0, set()]
            self.found[entry][0] += 1
            self.found[entry][1].add(patient)

    def events(self):
        """The fields of the kept_labels events: the whole list, cut into parts that each fit one line."""
        parts, size = [[]], 0
        for (attribute, text), (files, patients) in sorted(self.found.items(), key=lambda item: (item[0][0], finder_order(item[0][1]))):
            label = dict(attribute=attribute, text=text, files=files, patients=len(patients),
                         folders=sorted(patients, key=finder_order)[:LABEL_FOLDERS])
            length = len(json.dumps(label)) + 2
            if length > LABELS_BYTES:
                self.complete = False
                continue
            if len(parts[-1]) == LABELS_LISTED or size + length > LABELS_BYTES:
                parts.append([])
                size = 0
            parts[-1].append(label)
            size += length
        return [dict(complete=self.complete, part=number, parts=len(parts), labels=labels) for number, labels in enumerate(parts, 1)]


def source_uids(ds, found):
    """Collect source non-class UID values (the ones clean() must remap), recursively."""
    for element in ds.iterall():
        if 'UI' not in effective_vrs(element) or preserves_uid(element.keyword):
            continue
        # UIDs that DICOM itself defines are not patient-specific and may legitimately recur.
        found.update(uid for uid in uid_values(element) or () if uid and not standard_uid(uid))
    return found


# Additive allowances avoid charging pixel payloads an arbitrary growth percentage.
FILE_METADATA_ALLOWANCE = 4096
REPORT_BASE_ALLOWANCE = 64 * 1024
REPORT_PATIENT_ALLOWANCE = 512
DIRECTORY_ENTRY_ALLOWANCE = 256
DEFAULT_ALLOCATION_UNIT = 4096
DEFLATED_TRANSFER_SYNTAX = '1.2.840.10008.1.2.1.99'


def estimate_output_bytes(ds, source_bytes, patient=None):
    """Estimate encoded growth from an already-decoded scan dataset, without cleaning it.

    All UI values are counted conservatively, even preserved/removed ones. This
    does not duplicate the metadata policy or create replacement UIDs. Pixel
    payloads are neither decoded nor serialized for this estimate.
    """
    growth = 0
    for element in ds.iterall():
        # These existing replacements also occur in nested datasets. Original
        # character count is a conservative lower bound on encoded text bytes;
        # source character sets need not be UTF-8. Targets are ASCII.
        replacement = REPLACED_VALUES.get(element.keyword)
        if element.keyword in ('PatientName', 'PatientID'):
            replacement = patient if patient is not None else '0' * 64
        if replacement is not None:
            values = element.value if element.VM > 1 else [element.value]
            original = sum(len(str(value)) if value is not None else 0 for value in values) + max(0, len(values) - 1)
            growth += max(0, ((len(replacement) + 1) // 2 - (original + 1) // 2) * 2)
        if 'UI' not in effective_vrs(element):
            continue
        values = element.value if element.VM > 1 else [element.value]
        lengths = [len(str(value).encode('utf-8')) if value is not None else 0 for value in values]
        original = sum(lengths) + max(0, len(lengths) - 1)
        projected = sum(max(64, length) for length in lengths) + max(0, len(lengths) - 1)
        # DICOM pads the entire value field to an even number of bytes.
        growth += ((projected + 1) // 2 - (original + 1) // 2) * 2
    transfer = str(getattr(getattr(ds, 'file_meta', None), 'TransferSyntaxUID', ''))
    # Recompressing a deflated dataset can change its ratio. Preserve the former
    # percentage allowance in this uncertain case; it is still not a bound.
    base = (source_bytes * 11 + 9) // 10 if transfer in ('', DEFLATED_TRANSFER_SYNTAX) else source_bytes
    return base + growth + FILE_METADATA_ALLOWANCE


def allocation_unit(destination_parent):
    try:
        geometry = os.statvfs(destination_parent)
        for size in (geometry.f_frsize, geometry.f_bsize):
            if type(size) is int and size > 0:
                return size
    except (OSError, AttributeError, NotImplementedError):
        pass
    # Geometry is advisory; inability to query it does not change access policy.
    return DEFAULT_ALLOCATION_UNIT


def estimate_disk_space(records, unit, *, sidecars=()):
    """Budget encoded files, allocation rounding, output directories and report."""
    def allocated(size):
        return ((size + unit - 1) // unit) * unit
    files = 0
    patients, series = set(), set()
    for index, record in enumerate(records):
        estimate = getattr(record, 'estimated_output_bytes', None)
        if type(estimate) is not int or estimate < record.signature[2]:
            # Compatibility for records constructed outside the scanner. Never
            # silently treat absent scan metadata as zero or discount source data.
            estimate = (record.signature[2] * 11 + 9) // 10 + FILE_METADATA_ALLOWANCE
        files += allocated(estimate)
        patient = getattr(record, 'patient', ('unknown', index))
        patients.add(patient)
        series.add((patient, getattr(record, 'series', ('unknown', index))))
    if sidecars:
        import sidecar_deid
        for record in sidecars:
            estimate = record.estimated_output_bytes
            files += allocated(estimate if type(estimate) is int and estimate > 0 else sidecar_deid.BatchLimits.max_output_bytes)
            patients.add(record.patient)
        sidecar_directories = len({record.patient for record in sidecars})
    else:
        sidecar_directories = 0
    directory_count = 1 + len(patients) + len(series) + sidecar_directories
    directories = directory_count * unit + allocated(
        (len(records) + len(sidecars) + directory_count + 1) * DIRECTORY_ENTRY_ALLOWANCE)
    report = allocated(REPORT_BASE_ALLOWANCE + REPORT_PATIENT_ALLOWANCE * len(patients))
    if sidecars:
        report += allocated(4096)
    return files + directories + report + DISK_MARGIN_BYTES


def check_disk_space(records, destination_parent, *, sidecars=()):
    required = estimate_disk_space(records, allocation_unit(destination_parent), sidecars=sidecars)
    try:
        free = shutil.disk_usage(destination_parent).free
    except OSError as error:
        raise output_error(error) from None
    if free < required:
        raise BatchError(
            f'Not enough free disk space at the output location. Estimated need: {approximate_storage(required)}; '
            f'available: {approximate_storage(free)}. This estimate is not a guarantee. '
            'Free space or choose another output location, then retry.',
            output_issue='space', required_bytes=required, available_bytes=free)
    return required


def audit_values(element):
    value = element.value
    if value is None:
        return []
    if isinstance(value, (list, tuple, pydicom.multival.MultiValue)):
        return [str(v).strip() for v in value if v is not None]
    return [str(value).strip()]


def audit_file_header(ds):
    """Check staged-file header guarantees without changing dataset-only policy checks."""
    if getattr(ds, 'preamble', None) != b'\0' * 128:
        raise BatchError(AUDIT_FAILURE)
    meta = getattr(ds, 'file_meta', None)
    if meta is None:
        raise BatchError(AUDIT_FAILURE)
    # The writer starts from these three fields and lets the pinned library add
    # its standard implementation defaults. Recreate that expected header in
    # isolation; never normalize or repair the staged file during its audit.
    expected = pydicom.dataset.FileMetaDataset()
    try:
        expected.TransferSyntaxUID = meta.get('TransferSyntaxUID', '')
        expected.MediaStorageSOPClassUID = ds.get('SOPClassUID', '')
        expected.MediaStorageSOPInstanceUID = ds.get('SOPInstanceUID', '')
        pydicom.dataset.validate_file_meta(expected, enforce_standard=True)
    except (AttributeError, TypeError, ValueError):
        raise BatchError(AUDIT_FAILURE) from None
    for element in expected:
        actual = meta.get(element.tag)
        if actual is None or actual.VR != element.VR or actual.value != element.value:
            raise BatchError(AUDIT_FAILURE)
    for element in meta:
        if element.tag == 0x00020000:  # The file writer also emits a group length.
            if element.VR != 'UL' or not isinstance(element.value, int) or element.value < 0:
                raise BatchError(AUDIT_FAILURE)
        elif element.tag not in expected:
            # This also rejects source AE titles, presentation addresses, private
            # information and unrecognized fields the rebuilt writer never emits.
            raise BatchError(AUDIT_FAILURE)


def audit_markers(ds, moved=False):
    """Require the top-level statements that identity and dates were removed, and by which policy."""
    for keyword, value in markers(moved).items():
        if ds.get(keyword) != value:
            raise BatchError(AUDIT_FAILURE)


def private_allowed(ds, in_frame=False):
    """Whether the private elements at every level are only values that may stay, in blocks that hold nothing else.

    in_frame: ds is an item of the private frame sequence, where no public element may stand either.
    """
    creators, used = {}, set()
    for element in ds:  # Creators come first: they have the lowest element numbers of their group.
        tag = element.tag
        if tag.is_private:
            block = tag.group, tag.element >> 8
            if tag.is_private_creator:
                if element.VR != 'LO':
                    return False
                creators[tag.group, tag.element & 0xFF] = str(element.value)        # several values become a text that is no creator
                continue
            used.add(block)
            creator = creators.get(block, '')
            if may_stay(element, creator) and (creator.startswith('Philips') or not in_frame):
                continue
            if (in_frame or tag.group != PHILIPS_GROUP or creators.get(block) != FRAME_CREATOR or
                    tag.element & 0xFF != FRAME_NUMBER or element.VR != 'SQ'):
                return False
        elif in_frame:
            return False
        if element.VR == 'SQ' and not all(private_allowed(item, tag.is_private) for item in element.value):
            return False
    return used == set(creators)


def publishable(element, patient, moved=False):
    """Whether a public output element may hold its value, judged by what may be kept rather than by clean()'s steps.

    Short text and binary values are checked against the retained lists alone, so an entry lost from the removal
    tables cannot hide them. Sequences and coded or numeric values have no such list; tests against the DICOM
    confidentiality profile cover those. moved: the file states that its listed dates and times are moved.
    """
    tag, keyword, value = element.tag, element.keyword, element.value
    declared, known, meanings = split_vr(element.VR), dictionary_vrs(tag), effective_vrs(element)
    if (tag.is_private or tag in REMOVE_TAGS or tag.group in FOREIGN_GROUPS or tag.group & 0xFF00 == 0x5000 or
            'UN' in declared or not (known or tag in CLEAR_TAGS)):
        return False
    if tag in EMPTIED_SEQUENCES:
        return element.VR == 'SQ' and not element.value
    if keyword in ('PatientName', 'PatientID'):
        return declared == known and audit_values(element) == [patient]
    if keyword in REPLACED_VALUES:
        return declared == known and value == REPLACED_VALUES[keyword]
    if kept_orientation_type(element):
        return True
    cleared = (tag in CLEAR_TAGS or keyword in REMOVE_KEYS or
               (tag.group == 0x0010 and keyword not in RETAINED_PATIENT_KEYS))
    if element.VR == 'SQ':
        return known == {'SQ'} and not cleared
    if value in (None, '', b'', []):
        return True
    if moved and not cleared and tag in shift_dates.LISTED:
        return declared == known and shift_dates.canonical(tag, value)
    if cleared or 'SQ' in known or meanings & (IDENTITY_VRS | FREE_TEXT_VRS):
        return False
    if 'UI' in meanings:
        return declared == known == {'UI'} and all(valid_uid(uid) for uid in uid_values(element) or ['?'] if uid)
    if 'AS' in known:
        return declared == known and value == published_age(value)
    if meanings & BINARY_VRS:
        return tag in RETAINED_BINARY_TAGS and declared <= BINARY_VRS | {'US', 'SS'}
    if meanings & SHORT_TEXT_VRS:
        return (tag in RETAINED_TEXT_TAGS and declared <= SHORT_TEXT_VRS | {'CS'}) or (
            keyword == 'DeidentificationMethod' and value == OUTPUT_MARKERS[keyword])
    return allowed_value(declared, known, value)


def audit_dataset(ds, patient, forbidden_uids, own=None, moved=False):
    """Raise BatchError unless a staged dataset meets the invariants that must hold for every output.

    Names, numbers and dates in labels can be judged only with the words of the source files.
    """
    if not private_allowed(ds):
        raise BatchError(AUDIT_FAILURE)
    if sum(element.tag == VECTOR_GRID for element in ds.iterall()) != sum(VECTOR_GRID in grid for grid in deformation_grids(ds)):
        raise BatchError(AUDIT_FAILURE)
    # The one statement that differs for moved dates stands at the top level only; in items it is judged as always.
    statement = ds.data_element('LongitudinalTemporalInformationModified') if moved else None
    serial = required_serial(ds)
    for element in ds.iterall():
        if serial is not None and element is serial:      # holds exactly the fixed text
            if element.VR != 'LO' or element.value != 'REMOVED':
                raise BatchError(AUDIT_FAILURE)
            continue
        if element.tag.is_private or (statement is not None and element is statement and element.VR == 'CS' and element.value == 'MODIFIED'):
            continue
        if not publishable(element, patient, moved):
            raise BatchError(AUDIT_FAILURE)
        if own is not None and element.tag in LABEL_TAGS and element.value and any(
                own.hide(str(label)) != str(label) for label in value_list(element.value)):
            raise BatchError(AUDIT_FAILURE)
        if forbidden_uids and element.VR in UID_CARRYING_VRS and any(v in forbidden_uids for v in audit_values(element)):
            raise BatchError(AUDIT_FAILURE)
    meta = getattr(ds, 'file_meta', None)
    if meta is None or cleaned_payload(ds):
        raise BatchError(AUDIT_FAILURE)
    if str(meta.get('MediaStorageSOPInstanceUID', '')) != str(ds.get('SOPInstanceUID', '')) or not str(ds.get('SOPInstanceUID', '')):
        raise BatchError(AUDIT_FAILURE)
    for element in meta:
        if element.tag.is_private or (element.VR in UID_CARRYING_VRS and any(v in forbidden_uids for v in audit_values(element))):
            raise BatchError(AUDIT_FAILURE)


def self_audit(staging, written, forbidden_uids, progress=None, own_words=None, references=None, labels=None, registrations=None,
               sources=None):
    """Re-read each entire staged DICOM, including metadata after Pixel Data, before publication.

    references holds the expected count_references(), registrations the expected Registrations.counts(); labels collects the
    texts that are kept. sources is given if dates
    are kept: the source values of the files of moved folders, against which their dates and times are checked.
    """
    total, owners, referenced, found, seen = len(written), {}, [], Registrations(), {}
    counting = references is not None or registrations is not None
    if progress is not None:
        progress('audit_progress', audited_files=0, total_files=total)
    staged = {path for path, _ in written}

    def walk_error(error):
        raise output_error(error) from None

    for root, _dirs, files in os.walk(staging, onerror=walk_error):
        for filename in files:
            path = Path(root) / filename
            if path.suffix == '.dcm' and path not in staged:
                raise BatchError(AUDIT_FAILURE)
    for index, (path, patient) in enumerate(written, 1):
        try:
            ds = checked_read(path)
            validate(ds)
            audit_file_header(ds)
            moved = sources is not None and path in sources
            audit_markers(ds, *([True] if moved else []))
        except FileProblem:
            raise BatchError(STAGED_UNREADABLE) from None
        except BatchError as error:
            if str(error) not in (INPUT_UNREADABLE, INPUT_CHANGED):
                raise
            # The file read here is output: the input is not at fault if it cannot be read.
            raise output_error(OSError(errno.EIO, 'A staged file cannot be read.')) from None
        except Exception:
            raise BatchError(STAGED_UNREADABLE) from None
        audit_dataset(ds, patient, forbidden_uids, (own_words or {}).get(patient), *([True] if moved else []))
        if moved and not shift_dates.agrees(sources[path][1], ds, sources[path][0], seen):
            raise BatchError(AUDIT_FAILURE)
        if counting:
            owners[str(ds.SOPInstanceUID)] = patient
            referenced.append((patient, image_references(ds)))
            found.add(ds, patient)
        if labels is not None:
            labels.add(ds, patient)
        if progress is not None and (index % 10 == 0 or index == total):
            progress('audit_progress', audited_files=index, total_files=total)
    if (references is not None and count_references(referenced, owners) != references or
            registrations is not None and found.counts(owners) != registrations):
        raise BatchError(REFERENCE_FAILURE)
    return {'result': 'passed', 'files_audited': len(written),
            'checks': ['entire staged file decoded', 'removed attributes and curve groups absent',
                       'cleared policy attributes and free text empty', 'no short text or binary values outside the retained lists',
                       'names, numbers and dates that the files record for the patient replaced in retained labels',
                       'no uninterpreted UN or unknown public attributes', 'no value in a representation its attribute does not allow',
                       'number attributes hold only numbers',
                       'no comments, application data or surplus bytes in the image data',
                       'no private tags except the Philips MR scale intercept and slope, the listed diffusion values and the slice count of Siemens mosaics', 'PatientName/PatientID equal folder identifier', 'no other person names',
                       'no dates/times' if sources is None else
                       'only listed dates, each patient folder moved by one number of days; times counted from the first of each day',
                       'patient age at most 090Y', 'no source instance/study/series/frame UIDs',
                       'file meta instance UID synchronized', 'structure sets and registrations refer to as many written and missing instances as after cleaning',
                       'deformation vectors only in deformable registrations', 'present ContentLabel normalized to REMOVED',
                       'de-identification markers present',
                       '128-byte preamble zeroed', 'rebuilt file meta matches writer defaults and dataset UIDs',
                       'present StructureSetLabel normalized to Structures',
                       'present RTPlanLabel normalized to Plan and other required plan text to REMOVED']}


def audit_coverage(dicom_audit, dicom_files, sidecars=None):
    """Describe completed audit scope without copying source values or claiming anonymity."""
    return {
        'schema_version': 1,
        'dicom': {
            'result': dicom_audit['result'], 'files_written': dicom_files,
            'files_audited': dicom_audit['files_audited'],
            'checks': list(dicom_audit.get('checks', [])) if dicom_audit['result'] == 'passed' else [],
        },
        'json_sidecars': {
            'enabled': sidecars is not None,
            'result': 'passed' if sidecars is not None else 'not_requested',
            'files_written': sidecars.files_written if sidecars is not None else 0,
            'files_audited': sidecars.files_audited if sidecars is not None else 0,
        },
        'retained_content': {
            'patient_folder_identifier': 'Exact numeric folder identifier retained as PatientName and PatientID; not an anonymity guarantee.',
            # Every text attribute that may hold its source value, in tag order; other text is cleared.
            'dicom_attributes': [pydicom.datadict.keyword_for_tag(tag) for tag in sorted(RETAINED_TEXT_TAGS)],
            'payloads': ['pixel data', 'lookup-table and spectroscopy data', 'contour geometry', 'dose and plan values', 'registration matrices and deformation grids', 'quantitative measurements',
                         'Philips MR scale intercept and slope and listed diffusion values of Siemens, GE and Philips and the slice count of Siemens mosaics, the only private attributes', 'coded strings', 'patient sex, age, size and weight'],
        },
        'not_assessed': {
            'pixel_and_contour_identity': 'Pixel content and contour geometry are retained; burned-in text, faces and anatomical identity are not assessed.',
            'retained_text_identity': 'Retained labels are searched only for the names, numbers and dates that the files of the same patient folder record, for complete dates, for numbers of seven or more digits and for ages above 89 years. Coded strings and locally defined codes are not interpreted. All of them can contain identifying content and require review.',
            'dicom_conformance': 'No complete DICOM IOD or confidentiality-profile conformance certification; encoded file-meta group length is not independently recomputed.',
            'reference_closure': 'No complete cross-file reference-closure or geometric-alignment validation.',
            'companion_file_content': 'Only supported DICOM files and explicitly enabled JSON sidecars are processed; NIfTI voxels and other companion formats are not inspected.',
            'external_linkability': 'Retained identifiers, acquisition values and other content may remain linkable with external data.',
        },
    }


def environment_info():
    return {'pydicom': pydicom.__version__, 'python': '%d.%d.%d' % sys.version_info[:3]}


def _explain(argv):
    # Value-free dry run for one file.
    return _sibling('explain_mode').explain_main(sys.modules[__name__], argv)


def main():
    # Decoding long contours makes millions of objects that stay alive; the default thresholds search them over and over.
    gc.set_threshold(100_000, 50, 100)
    if sys.argv[1:2] == ['--explain']:
        return _explain(sys.argv[1:])
    parser = argparse.ArgumentParser(description='Bulk local DICOM pseudonymization')
    parser.add_argument('--source')
    parser.add_argument('--journal', help='Private local recovery record path; never included in batch reports')
    parser.add_argument('--clean-json-sidecars', action='store_true', help='Write cleaned MRI JSON sidecar copies using mri-physical-v1')
    parser.add_argument('--leave-out', action='append', default=[], choices=['unsupported', 'annotated'],
                        help='Leave out files of types that are not accepted, or images with an overlay or declared burned-in annotations, '
                             'where nothing else of their series is written; repeat for both')
    parser.add_argument('--leave-out-patient', action='append', default=[], metavar='FOLDER', help='Leave out a patient folder, by its number; repeatable')
    parser.add_argument('--accept-record-number', action='append', default=[], metavar='FOLDER',
                        help='Process this patient folder although its number is also recorded in its files, for example as the patient ID; repeatable')
    parser.add_argument('--expect-folder', action='append', default=[], metavar='FOLDER=STATE',
                        help='Stop if the files to write are not those of the scan event with these folder states; repeat for every folder')
    parser.add_argument('--keep-intervals', action='store_true',
                        help='Keep the intervals between dates: move the listed dates of each patient folder by a secret number of days')
    parser.add_argument('--project-key', metavar='FILE',
                        help='Derive new UIDs from the private key in this file, so that later runs with it give the same ones')
    parser.add_argument('--list-labels', action='store_true', help='List the text labels kept in the output, for review; they can hold identifying text')
    parser.add_argument('--summary', action='store_true', help='Also give a readable summary of the batch: counts and rules, no names or folder numbers')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--scan', action='store_true')
    group.add_argument('--destination')
    group.add_argument('--verify-output', metavar='DIR', help='Read-only source-free re-audit of a published output folder; not an independent conformance check')
    group.add_argument('--create-project-key', metavar='FILE', help='Write a new private project key to a file that does not exist yet')
    args = parser.parse_args()
    if args.create_project_key is not None:
        if (args.source or args.journal or args.clean_json_sidecars or args.leave_out or args.leave_out_patient or args.list_labels or
                args.accept_record_number or args.expect_folder or args.summary or args.keep_intervals or args.project_key is not None):
            parser.error('--create-project-key is used alone')
    elif args.verify_output is not None:
        if (args.source or args.journal or args.clean_json_sidecars or args.leave_out or args.leave_out_patient or
                args.accept_record_number or args.expect_folder or args.summary or args.keep_intervals or
                args.project_key is not None):
            parser.error('--verify-output can be combined with --list-labels only')
    elif not args.source:
        parser.error('the following arguments are required: --source')
    elif args.scan and args.summary:
        parser.error('--summary needs --destination')
    elif args.scan and args.list_labels:
        parser.error('--list-labels needs --destination or --verify-output')
    elif args.scan and (args.journal or args.accept_record_number or args.expect_folder or args.project_key is not None):
        parser.error('--journal, --accept-record-number, --expect-folder and --project-key need --destination')
    cancellation = Cancellation()
    signal.signal(signal.SIGTERM, cancellation.cancel)
    signal.signal(signal.SIGINT, cancellation.cancel)
    try:
        if args.create_project_key is not None:
            create_project_key(args.create_project_key)
            emit('project_key_created')
            return 0
        if args.verify_output is not None:
            _verify_module().verify(args.verify_output, sys.modules[__name__], progress=emit, list_labels=args.list_labels)
            return 0
        leave_out = LeaveOut(args.leave_out, args.leave_out_patient)
        if args.scan:
            check_batch(args.source, cancellation, emit, args.clean_json_sidecars, leave_out,
                        shift_dates.Intervals() if args.keep_intervals else None)
        else:
            run(args.source, args.destination, cancellation=cancellation, clean_json_sidecars=args.clean_json_sidecars, journal=args.journal,
                leave_out=leave_out, list_labels=args.list_labels, accept_record_numbers=args.accept_record_number,
                expect_folders=dict(item.partition('=')[::2] for item in args.expect_folder) or None, summary=args.summary,
                keep_intervals=args.keep_intervals, key_file=args.project_key)
        return 0
    except BatchError as exc:
        cancellation.deferred = True
        if cancellation.requested and not (exc.cancelled or exc.cleanup_failed or exc.output_published):
            exc = BatchError(CANCELLED, cancelled=True)
        details = dict(message=str(exc), cancelled=exc.cancelled, cleanup_failed=exc.cleanup_failed)
        if exc.cleanup_failed and exc.staging_path is not None:
            details['staging_path'] = exc.staging_path
        if exc.blocked is not None:
            details.update(exc.blocked)
        if exc.output_published:
            details['output_published'] = True
        elif exc.output_issue in {'space', 'permissions', 'unavailable', 'conflict', 'unknown'}:
            details['output_issue'] = exc.output_issue
            if (exc.output_issue == 'space' and type(exc.required_bytes) is int and
                    type(exc.available_bytes) is int and exc.required_bytes > exc.available_bytes >= 0):
                details['required_bytes'] = exc.required_bytes
                details['available_bytes'] = exc.available_bytes
        emit('error', **details)
    except Exception:
        cancellation.deferred = True
        # A check publishes nothing, so it must not say that no completed output was published.
        failure = CHECK_FAILURE if args.verify_output is not None else PROCESSING_FAILURE
        emit('error', message=CANCELLED if cancellation.requested else failure, cancelled=cancellation.requested, cleanup_failed=False)
    return 1

if __name__ == '__main__':
    sys.exit(main())
