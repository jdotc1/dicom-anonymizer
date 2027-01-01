"""--project-key and --create-project-key: the same key gives the same new UIDs in every run. All values are invented."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pydicom

from test_engine import ENGINE, engine, make_dicom

# A fixed invented key. The derivation from it must never change, because later batches of a project depend on it.
KEY_LINE = b'DICOM-Anonymizer-Project-Key-1 000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f\n'
UID_KEYWORDS = ('SOPInstanceUID', 'SeriesInstanceUID', 'StudyInstanceUID', 'FrameOfReferenceUID')
IMAGE, STUDY, SERIES = '1.2.826.0.1.3680043.2.1125.1', '1.2.826.0.1.3680043.2.1125.2', '1.2.826.0.1.3680043.2.1125.3'
FRAME, DEVICE = '1.2.826.0.1.3680043.2.1125.4', '1.2.826.0.1.3680043.2.1125.5'


class ProjectKeyCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ['DICOM_TEST_TMPDIR'])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = self.root / 'project.key'
        self.key.write_bytes(KEY_LINE)
        self.events = []

    def image(self, batch, folder='00001', **values):
        path = self.root / batch / folder / 'image.dcm'
        make_dicom(path, sop=values.pop('sop', IMAGE), study=STUDY, series=SERIES, frame=FRAME)
        ds = pydicom.dcmread(path)
        for keyword, value in values.items():
            setattr(ds, keyword, value)
        ds.save_as(path, enforce_file_format=True)

    def run_batch(self, batch, output, key=True, **options):
        engine.run(self.root / batch, self.root / output, progress=lambda event, **v: self.events.append((event, v)),
                   key_file=self.key if key else None, **options)
        return [pydicom.dcmread(path) for path in sorted((self.root / output).rglob('*.dcm'))]

    def uids(self, files):
        return [[str(ds.get(keyword)) for keyword in UID_KEYWORDS] for ds in files]

    def report(self, output):
        return json.loads((self.root / output / 'anonymization-report.json').read_text())


class DerivationTests(ProjectKeyCase):
    def test_golden_values(self):
        """These values must never change: later batches must connect to what was delivered before."""
        key = engine.project_keys.read(self.key)
        self.assertEqual(key.uid('00001', IMAGE), '2.25.150942165079816132307502276669228717001')
        self.assertEqual(key.days('00001'), 1661)
        self.assertNotIn('000102', repr(key))

    def test_folder_number_and_key_are_part_of_the_result(self):
        key = engine.project_keys.read(self.key)
        other = self.root / 'other.key'
        other.write_bytes(KEY_LINE.replace(b' 00', b' ff'))
        self.assertEqual(len({key.uid('7', IMAGE), key.uid('007', IMAGE), engine.project_keys.read(other).uid('7', IMAGE)}), 3)


class RunTests(ProjectKeyCase):
    def test_two_runs_with_one_key_give_the_same_uids(self):
        self.image('batch')
        first = self.uids(self.run_batch('batch', 'one'))
        self.assertEqual(first, self.uids(self.run_batch('batch', 'two')))
        self.assertNotEqual(first, self.uids(self.run_batch('batch', 'three', key=False)))
        self.assertNotEqual(self.uids(self.run_batch('batch', 'four', key=False)), self.uids(self.run_batch('batch', 'five', key=False)))
        key = engine.project_keys.read(self.key)
        self.assertEqual(first[0][0], key.uid('00001', IMAGE))

    def test_a_later_structure_set_fits_the_earlier_images(self):
        self.image('a')
        image = self.run_batch('a', 'one')[0]
        make_dicom(self.root / 'b' / '00001' / 'rs.dcm', study=STUDY, ref=IMAGE, frame=FRAME)
        structures = self.run_batch('b', 'two')[0]
        self.assertEqual(structures.ReferencedImageSequence[0].ReferencedSOPInstanceUID, image.SOPInstanceUID)
        self.assertEqual(structures.StructureSetROISequence[0].ReferencedFrameOfReferenceUID, image.FrameOfReferenceUID)
        self.assertEqual(structures.StudyInstanceUID, image.StudyInstanceUID)

    def test_one_source_uid_in_two_folders_stays_two_uids(self):
        self.image('batch', DeviceUID=DEVICE)
        path = self.root / 'batch' / '00002' / 'image.dcm'
        make_dicom(path, identity='other-source')
        ds = pydicom.dcmread(path)
        ds.DeviceUID = DEVICE
        ds.save_as(path, enforce_file_format=True)
        files = self.run_batch('batch', 'one')
        self.assertNotEqual(files[0].DeviceUID, files[1].DeviceUID)

    def test_report_and_events_say_that_a_key_was_used_and_nothing_about_it(self):
        self.image('batch')
        self.run_batch('batch', 'one')
        report = self.report('one')
        self.assertIs(report['project_key'], True)
        self.assertIn('private project key', report['policy']['uids'])
        self.assertIs(dict(self.events)['complete']['project_key'], True)
        text = json.dumps([report, self.events])
        for secret in ('000102030405', 'project.key', str(self.root)):
            self.assertNotIn(secret, text)
        engine._verify_module().verify(self.root / 'one', engine)
        self.events.clear()
        self.run_batch('batch', 'two', key=False)
        self.assertNotIn('project_key', self.report('two'))
        self.assertNotIn('project_key', dict(self.events)['complete'])
        self.assertEqual(self.report('two')['policy'], engine.POLICY)

    def test_the_recovery_record_holds_nothing_of_the_key(self):
        self.image('batch')
        journal = self.root / 'recovery' / 'operation.json'
        with patch.object(sys, 'path', [str(ENGINE.parent), *sys.path]):      # as when the engine is run as a script
            self.run_batch('batch', 'one', journal=journal)
        text = journal.read_text()
        for secret in ('000102030405', 'project.key', 'project_key'):
            self.assertNotIn(secret, text)

    def test_dates_move_by_the_days_of_the_key(self):
        self.image('batch', StudyDate='20200301')
        dates = [self.run_batch('batch', output, keep_intervals=True)[0].StudyDate for output in ('one', 'two')]
        self.assertEqual(dates, ['20150814'] * 2)          # 20200301 less the 1661 days of this key and folder
        self.assertIn('private project key', self.report('one')['policy']['uids'])
        self.assertIn('moved back', self.report('one')['policy']['dates_times'])


class KeyFileTests(ProjectKeyCase):
    def setUp(self):
        super().setUp()
        self.image('batch')

    def refused(self, path, message=None):
        with self.assertRaises(engine.BatchError) as caught:
            engine.run(self.root / 'batch', self.root / 'output', progress=lambda event, **v: self.events.append((event, v)), key_file=path)
        self.assertEqual(str(caught.exception), message or engine.KEY_UNREADABLE)
        self.assertNotIn(str(self.root), str(caught.exception))
        self.assertFalse((self.root / 'output').exists())
        self.assertEqual(self.events, [])                  # before the input is scanned

    def test_missing_folder_and_link(self):
        self.refused(self.root / 'missing.key')
        self.refused(self.root)
        link = self.root / 'link.key'
        link.symlink_to(self.key)
        self.refused(link)

    def test_wrong_contents(self):
        line = KEY_LINE.rstrip(b'\n')
        for content in (b'', line[:-1], line + b'0', line.upper(), line.replace(b'-1 ', b'-2 '), line.replace(b'1f', b'1F'),
                        b' ' + line, line + b'\n\n', line + b'\nmore', line + b' ' * 1024):
            with self.subTest(content=content[-20:]):
                self.key.write_bytes(content)
                self.refused(self.key)

    def test_accepted_line_ends(self):
        for number, content in enumerate((KEY_LINE[:-1], KEY_LINE[:-1] + b'\r\n', KEY_LINE[:-1] + b'  \t\n')):
            self.key.write_bytes(content)
            self.run_batch('batch', f'output{number}')

    def test_inside_the_input_or_the_output(self):
        inside = self.root / 'batch' / 'project.key'
        inside.write_bytes(KEY_LINE)
        self.refused(inside, engine.KEY_INSIDE)
        self.refused(self.root / 'output' / 'project.key', engine.KEY_INSIDE)


class CommandLineTests(ProjectKeyCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(ENGINE), *map(str, args)], capture_output=True, text=True)

    def test_create_never_overwrites_and_is_private(self):
        path = self.root / 'new.key'
        result = self.cli('--create-project-key', path)
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {'event': 'project_key_created'}))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        content = path.read_bytes()
        self.assertRegex(content, rb'\ADICOM-Anonymizer-Project-Key-1 [0-9a-f]{64}\n\Z')
        engine.project_keys.read(path)
        again = self.cli('--create-project-key', path)
        event = json.loads(again.stdout)
        self.assertEqual((again.returncode, event['event'], event['message']), (1, 'error', engine.KEY_EXISTS))
        self.assertEqual(path.read_bytes(), content)
        link = self.root / 'link.key'
        link.symlink_to(self.root / 'target.key')
        self.assertEqual(self.cli('--create-project-key', link).returncode, 1)
        self.assertFalse((self.root / 'target.key').exists())
        nowhere = self.cli('--create-project-key', self.root / 'no-folder' / 'new.key')
        self.assertEqual(json.loads(nowhere.stdout)['message'], engine.KEY_NOT_CREATED)
        for output in (result, again, nowhere):
            self.assertNotIn(str(self.root), output.stdout + output.stderr)
            self.assertNotIn(content.split()[1].decode(), output.stdout + output.stderr)

    def test_flag_combinations(self):
        self.image('batch')
        source, output = self.root / 'batch', self.root / 'output'
        for args in (['--source', source, '--scan', '--project-key', self.key], ['--verify-output', output, '--project-key', self.key],
                     ['--create-project-key', self.root / 'n.key', '--source', source],
                     ['--create-project-key', self.root / 'n.key', '--keep-intervals'],
                     ['--create-project-key', self.root / 'n.key', '--scan']):
            self.assertEqual(self.cli(*args).returncode, 2, args)
        self.assertFalse((self.root / 'n.key').exists())
        run = self.cli('--source', source, '--destination', output, '--project-key', self.key)
        self.assertEqual(run.returncode, 0)
        self.assertIs(json.loads(run.stdout.splitlines()[-1])['project_key'], True)
        self.assertNotIn(str(self.key), run.stdout + run.stderr)


if __name__ == '__main__':
    unittest.main()
