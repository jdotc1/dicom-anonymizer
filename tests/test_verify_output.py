import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pydicom
from pydicom.uid import generate_uid

TESTS = Path(__file__).resolve().parent
ENGINE = TESTS.parents[0] / 'engine' / 'engine.py'
spec = importlib.util.spec_from_file_location('bulk_engine_verify_output', ENGINE)
engine = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)
verify_output = engine._verify_module()

helper_spec = importlib.util.spec_from_file_location('engine_test_helpers_vo', TESTS / 'test_engine.py')
helpers = importlib.util.module_from_spec(helper_spec)
helper_spec.loader.exec_module(helpers)
make_dicom = helpers.make_dicom

batch_spec = importlib.util.spec_from_file_location('example_batch_vo', TESTS.parent / 'examples' / 'generate_batch.py')
example_batch = importlib.util.module_from_spec(batch_spec)
batch_spec.loader.exec_module(example_batch)


def tree_state(root):
    state = {}
    for current, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(current) / name
            info = path.lstat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ''
            state[path.relative_to(root).as_posix()] = (info.st_mtime_ns, info.st_size, digest)
    return state


class VerifyOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR'))
        cls.addClassCleanup(temporary.cleanup)
        cls.base = Path(temporary.name)
        source = cls.base / 'input'
        image = generate_uid()
        study = generate_uid()
        make_dicom(source / '00001' / 'a.dcm', study=study, sop=image)
        make_dicom(source / '00001' / 'rt.dcm', study=study, ref=image)
        make_dicom(source / '00002' / 'b.dcm', identity='other-source-id')
        cls.published = cls.base / 'published'
        engine.run(source, cls.published, progress=lambda *a, **k: None)
        example_batch.generate(cls.base / 'example-input')
        cls.example = cls.base / 'example-published'
        engine.run(cls.base / 'example-input', cls.example, progress=lambda *a, **k: None)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR'))
        self.addCleanup(temporary.cleanup)
        self.copy = Path(temporary.name) / 'copy'
        shutil.copytree(self.published, self.copy)
        self.events = []

    def verify(self, root=None):
        return verify_output.verify(root or self.copy, engine, progress=lambda e, **v: self.events.append((e, v)))

    def message(self):
        with self.assertRaises(engine.BatchError) as caught:
            self.verify()
        text = str(caught.exception)
        self.assertNotIn(str(self.base), text)
        self.assertNotIn('00001', text)
        return text

    def edit(self, relative, change):
        path = self.copy / relative
        ds = pydicom.dcmread(path)
        change(ds)
        ds.save_as(path, enforce_file_format=True)

    def edit_report(self, change):
        path = self.copy / 'anonymization-report.json'
        report = json.loads(path.read_text())
        change(report)
        path.write_text(json.dumps(report))

    def rt_path(self):
        for path in sorted(self.copy.rglob('*.dcm')):
            if pydicom.dcmread(path, stop_before_pixels=True).Modality == 'RTSTRUCT':
                return path.relative_to(self.copy)

    def test_published_tree_passes_with_terminal_event(self):
        result = self.verify()
        self.assertEqual(result['files_audited'], 3)
        self.assertEqual(result['patients'], 2)
        self.assertEqual(result['rtstruct_files'], 1)
        self.assertEqual(result['rtstruct_references_resolved'], 1)
        self.assertEqual(result['source_uid_check'], 'not_performed')
        self.assertEqual(result['independent_conformance_check'], 'not_performed')
        names = [name for name, _ in self.events]
        self.assertEqual(names[0], 'scan')
        self.assertIn('audit_progress', names)
        self.assertEqual(names[-1], 'verify_complete')
        self.assertEqual(names.count('verify_complete'), 1)
        self.assertNotIn('complete', names)
        self.assertEqual(self.verify()['tree_sha256'], result['tree_sha256'])

    def test_what_macos_adds_to_opened_or_copied_folders_is_passed_over(self):
        (self.copy / '.DS_Store').write_bytes(b'Bud1')
        (self.copy / '00001' / '.DS_Store').write_bytes(b'Bud1')
        for path in list(self.copy.rglob('*.dcm')) + [self.copy / 'anonymization-report.json', self.copy / '00001']:
            path.with_name('._' + path.name).write_bytes(engine.APPLEDOUBLE + bytes(100))
        expected = verify_output.verify(self.published, engine, progress=lambda *a, **k: None)['tree_sha256']
        self.assertEqual(self.verify()['tree_sha256'], expected)
        self.assertEqual(self.events[0][1]['excluded_files'], 7)

    def test_other_files_with_such_names_are_not_passed_over(self):
        for name in ('._Image_000001.dcm', '.DS_Store'):
            path = self.copy / '00001' / 'Series_0001' / name
            path.write_bytes(b'something else') if name.startswith('._') else path.mkdir()
            self.assertEqual(self.message(), verify_output.E_LAYOUT)
            path.unlink() if path.is_file() else path.rmdir()

    def test_an_element_that_is_there_twice_fails(self):
        path = self.copy / '00001/Series_0001/Image_000001.dcm'
        content = path.read_bytes()
        element = b'\x10\x00\x10\x00PN\x06\x00'                   # PatientName
        at = content.rindex(element)        # not the one in a nested item
        path.write_bytes(content[:at] + element + b'SMITH ' + content[at:])
        self.assertEqual(self.message(), verify_output.E_AUDIT)

    def test_only_checked_values_of_the_report_are_shown(self):
        self.edit_report(lambda report: report['patients'][0].update(name='Smith John'))
        try:
            self.verify()
        except engine.BatchError as error:
            self.assertNotIn('Smith', str(error))
        self.assertNotIn('Smith', repr(self.events))

    def use_example(self):
        shutil.rmtree(self.copy)
        shutil.copytree(self.example, self.copy)

    def test_example_batch_verifies_although_structure_set_names_its_study(self):
        self.use_example()
        rt = pydicom.dcmread(self.copy / self.rt_path())
        study = rt.ReferencedFrameOfReferenceSequence[0].RTReferencedStudySequence[0]
        self.assertEqual(study.ReferencedSOPInstanceUID, rt.StudyInstanceUID)
        result = self.verify()
        self.assertEqual((result['files_audited'], result['patients'], result['rtstruct_files']), (6, 2, 2))
        self.assertEqual(result['rtstruct_references_resolved'], 2)

    def test_contour_image_missing_from_folder_fails_closure(self):
        self.use_example()

        def change(ds):
            contour = ds.ROIContourSequence[0].ContourSequence[0]
            contour.ContourImageSequence[0].ReferencedSOPInstanceUID = generate_uid()

        self.edit(self.rt_path(), change)
        self.assertEqual(self.message(), verify_output.E_CLOSURE)

    def test_missing_or_changed_marker_fails_audit(self):
        mr = Path('00001/Series_0001/Image_000001.dcm')
        original = (self.copy / mr).read_bytes()
        for keyword, wrong in (('PatientIdentityRemoved', 'NO'), ('DeidentificationMethod', 'x'),
                               ('LongitudinalTemporalInformationModified', 'MODIFIED')):
            for name, change in (('missing', lambda ds: delattr(ds, keyword)), ('changed', lambda ds: setattr(ds, keyword, wrong))):
                with self.subTest(keyword=keyword, case=name):
                    (self.copy / mr).write_bytes(original)
                    self.edit(mr, change)
                    self.assertEqual(self.message(), verify_output.E_AUDIT)

    def test_unlisted_text_value_fails_audit(self):
        self.edit(Path('00001/Series_0001/Image_000001.dcm'), lambda ds: setattr(ds, 'PixelSpacingCalibrationDescription', 'x'))
        self.assertEqual(self.message(), verify_output.E_AUDIT)

    def test_cancellation_during_read_is_passed_on(self):
        cancelled = engine.BatchError('Synthetic cancellation', cancelled=True)
        with patch.object(engine, 'checked_read', side_effect=cancelled):
            with self.assertRaises(engine.BatchError) as caught:
                self.verify()
        self.assertIs(caught.exception, cancelled)
        self.assertTrue(caught.exception.cancelled)

    def test_read_only(self):
        before = tree_state(self.copy)
        self.verify()
        self.assertEqual(tree_state(self.copy), before)

    def test_pixel_edit_passes_audit_but_changes_tree_digest(self):
        baseline = self.verify()['tree_sha256']
        mr = next(p for p in sorted(self.copy.rglob('*.dcm')) if pydicom.dcmread(p, stop_before_pixels=True).Modality == 'MR')
        self.edit(mr.relative_to(self.copy), lambda ds: setattr(ds, 'PixelData', b'\x09\0\2\0\3\0\4\0'))
        self.assertNotEqual(self.verify()['tree_sha256'], baseline)

    def test_single_edit_tampering_fails_with_distinct_fixed_messages(self):
        mr = Path('00001/Series_0001/Image_000001.dcm')
        cases = {}

        def run_case(name, change):
            shutil.rmtree(self.copy)
            shutil.copytree(self.published, self.copy)
            change()
            cases[name] = self.message()

        run_case('private', lambda: self.edit(mr, lambda ds: ds.add_new((0x0011, 0x0010), 'LO', 'PRIVATE')))
        run_case('date', lambda: self.edit(mr, lambda ds: setattr(ds, 'StudyDate', '20200101')))
        run_case('patient_id', lambda: self.edit(mr, lambda ds: setattr(ds, 'PatientID', '00009')))
        run_case('free_text', lambda: self.edit(mr, lambda ds: setattr(ds, 'PatientComments', 'x')))
        run_case('extra_dcm', lambda: shutil.copy(self.copy / mr, self.copy / '00001' / 'Series_0001' / 'Image_000009.dcm'))
        run_case('rename_folder', lambda: (self.copy / '00002').rename(self.copy / '00003'))
        run_case('bad_reference', lambda: self.edit(self.rt_path(), self.set_reference))
        run_case('total_files', lambda: self.edit_report(lambda r: r.update(total_files=r['total_files'] + 1)))
        run_case('policy', lambda: self.edit_report(lambda r: r['policy'].update(version='0')))
        run_case('missing_report', lambda: (self.copy / 'anonymization-report.json').unlink())
        run_case('stray_file', lambda: (self.copy / 'notes.txt').write_text('x'))
        self.assertEqual(len(set(cases.values())), 9, cases)
        self.assertEqual(cases['stray_file'], cases['extra_dcm'])
        self.assertEqual(cases['free_text'], verify_output.E_AUDIT)
        self.assertEqual(cases['private'], verify_output.E_PRIVATE)
        self.assertEqual(cases['date'], verify_output.E_DATES)
        self.assertEqual(cases['patient_id'], verify_output.E_IDENTITY)
        self.assertEqual(cases['rename_folder'], verify_output.E_COUNTS)
        self.assertEqual(cases['bad_reference'], verify_output.E_CLOSURE)

    @staticmethod
    def set_reference(ds):
        for element in ds.iterall():
            if element.keyword == 'ReferencedSOPInstanceUID':
                element.value = generate_uid()

    def test_symlink_and_missing_root_refused(self):
        with self.assertRaises(engine.BatchError) as caught:
            self.verify(self.copy / 'absent')
        self.assertEqual(str(caught.exception), verify_output.E_ROOT)
        link = self.copy.parent / 'link'
        link.symlink_to(self.copy)
        with self.assertRaises(engine.BatchError):
            self.verify(link)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(ENGINE), *args], capture_output=True, text=True)

    def test_cli_success_and_failure_shapes(self):
        done = self.run_cli('--verify-output', str(self.copy))
        self.assertEqual(done.returncode, 0, done.stderr)
        events = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual(events[-1]['event'], 'verify_complete')
        self.assertEqual(events[-1]['source_uid_check'], 'not_performed')
        self.edit(Path('00001/Series_0001/Image_000001.dcm'), lambda ds: setattr(ds, 'StudyDate', '20200101'))
        failed = self.run_cli('--verify-output', str(self.copy))
        self.assertEqual(failed.returncode, 1)
        last = json.loads(failed.stdout.splitlines()[-1])
        self.assertEqual((last['event'], last['message']), ('error', verify_output.E_DATES))
        self.assertNotIn(str(self.base), failed.stdout)

    def test_existing_argument_shapes_unchanged(self):
        self.assertEqual(self.run_cli('--scan').returncode, 2)
        self.assertEqual(self.run_cli('--destination', str(self.base / 'x')).returncode, 2)
        self.assertEqual(self.run_cli('--verify-output', str(self.copy), '--source', str(self.base)).returncode, 2)
        self.assertEqual(self.run_cli('--verify-output', str(self.copy), '--scan').returncode, 2)


class VerifySidecarOutputTests(unittest.TestCase):
    FIRST = '00001/Sidecars/Sidecar_000001.json'

    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR'))
        cls.addClassCleanup(temporary.cleanup)
        source = Path(temporary.name) / 'input'
        make_dicom(source / '00001' / 'a.dcm')
        make_dicom(source / '00002' / 'b.dcm', identity='other-source-id')
        for name, value in (('00001/a.json', 0.03), ('00001/b.json', 0.04), ('00002/c.json', 0.05)):
            (source / name).write_text(json.dumps({'Modality': 'MR', 'EchoTime': value}))
        cls.published = Path(temporary.name) / 'published'
        engine.run(source, cls.published, progress=lambda *a, **k: None, clean_json_sidecars=True)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR'))
        self.addCleanup(temporary.cleanup)
        self.copy = Path(temporary.name) / 'copy'
        shutil.copytree(self.published, self.copy)

    def verify(self):
        return verify_output.verify(self.copy, engine)

    def refused(self, message):
        with self.assertRaises(engine.BatchError) as caught:
            self.verify()
        self.assertEqual(str(caught.exception), message)

    def edit_report(self, change):
        path = self.copy / 'anonymization-report.json'
        report = json.loads(path.read_text())
        change(report)
        path.write_text(json.dumps(report))

    def digest_of(self, *names):
        lines = ''.join(f'{name}\0{hashlib.sha256((self.copy / name).read_bytes()).hexdigest()}\n' for name in names)
        return hashlib.sha256(lines.encode()).hexdigest()

    def test_good_output_passes_and_stays_untouched(self):
        before = tree_state(self.copy)
        result = self.verify()
        self.assertEqual((result['sidecar_files_audited'], result['files_audited']), (3, 2))
        self.assertEqual(result['tree_sha256'], self.digest_of(
            'anonymization-report.json', '00001/Series_0001/Image_000001.dcm', self.FIRST, '00001/Sidecars/Sidecar_000002.json',
            '00002/Series_0001/Image_000001.dcm', '00002/Sidecars/Sidecar_000001.json'))
        self.assertEqual(tree_state(self.copy), before)

    def test_tree_digest_without_sidecars_follows_the_definition(self):
        shutil.rmtree(self.copy / '00001' / 'Sidecars')
        shutil.rmtree(self.copy / '00002' / 'Sidecars')
        self.edit_report(lambda report: report.pop('json_sidecars'))
        result = self.verify()
        self.assertEqual(result['sidecar_files_audited'], 0)
        self.assertEqual(result['tree_sha256'], self.digest_of(
            'anonymization-report.json', '00001/Series_0001/Image_000001.dcm', '00002/Series_0001/Image_000001.dcm'))

    def test_changed_sidecar_fails(self):
        path = self.copy / self.FIRST
        written = path.read_text()
        for text in (written.replace('0.03', '"long"'), written.replace('{', '{\n  "PatientName": "Added",', 1),
                     written.replace('0.03', ' 0.03'), 'not json'):
            with self.subTest(text=text):
                path.write_text(text)
                self.refused(verify_output.E_SIDECAR_AUDIT)

    def test_layout_of_sidecars(self):
        folder = self.copy / '00001' / 'Sidecars'
        first = self.copy / self.FIRST
        first.rename(folder / 'Sidecar_000003.json')             # a gap
        self.refused(verify_output.E_LAYOUT)
        (folder / 'Sidecar_000003.json').rename(folder / 'Sidecar_0000001.json')   # not the name of number 1
        self.refused(verify_output.E_LAYOUT)
        (folder / 'Sidecar_0000001.json').unlink()
        first.symlink_to(folder / 'Sidecar_000002.json')
        self.refused(verify_output.E_LAYOUT)
        shutil.rmtree(folder)
        folder.mkdir()
        self.refused(verify_output.E_LAYOUT)

    def test_numbers_beyond_the_minimum_width(self):
        for shape in (verify_output._SERIES, verify_output._IMAGE, verify_output._SIDECAR):
            written = shape[1]
            self.assertEqual(verify_output._number(written.format(12345678), shape), 12345678)
        self.assertIsNone(verify_output._number('Series_00001', verify_output._SERIES))

    def test_report_must_match(self):
        report = self.copy / 'anonymization-report.json'
        original = report.read_text()
        for message, change in (
                (verify_output.E_COUNTS, lambda r: r['json_sidecars'].update(files_written=2)),
                (verify_output.E_COUNTS, lambda r: r['audit_coverage']['json_sidecars'].update(files_audited=2)),
                (verify_output.E_COUNTS, lambda r: r.pop('json_sidecars')),
                (verify_output.E_REPORT, lambda r: r.pop('audit_coverage')),
                (verify_output.E_SIDECAR_POLICY, lambda r: r['json_sidecars'].update(catalog_revision='2000-01-01.1')),
                (verify_output.E_SIDECAR_POLICY, lambda r: r['json_sidecars'].update(policy_version='0'))):
            report.write_text(original)
            self.edit_report(change)
            self.refused(message)

    def test_unexpected_exception_in_a_check_says_only_that(self):
        with patch.object(sys, 'argv', ['engine', '--verify-output', str(self.copy)]), patch.object(engine.signal, 'signal'), \
                patch.object(engine, '_verify_module', side_effect=RuntimeError('synthetic')), patch.object(engine, 'emit') as emit:
            self.assertEqual(engine.main(), 1)
        emit.assert_called_once_with('error', message='The check could not be completed.', cancelled=False, cleanup_failed=False)


if __name__ == '__main__':
    unittest.main()
