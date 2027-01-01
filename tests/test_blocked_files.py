"""One report for every file a batch cannot accept: complete, locatable and free of source identity. All inputs are synthetic."""
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import shutil
import tempfile
import unittest
from unittest.mock import patch
import uuid
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from test_engine import ENGINE, engine, make_dicom
from timeouts import scaled

# Invented identities. None of these words or numbers may appear in a report.
NAME = 'VELLACOTT^HORATIO'
OTHER = 'DRUMGOOLE^WINIFRED'
SECRETS = ('vellacott', 'horatio', 'drumgoole', 'winifred', 'pascoe', 'linnet', 'harrowgate', 'quarles', 'tolliver')
EVENT_FIELDS = {'blocked_files', 'unsupported_types', 'empty_folders', 'problems', 'problems_not_listed', 'can_leave_out'}

UNSUPPORTED_FIX = ('Move files of an unsupported type out of the batch (this version accepts MR, CT, RTSTRUCT, RT Dose, '
                   'RT Plan and registration files).')
AGAIN_FIX = 'Copy or export damaged files again, or move them out of the batch.'
CLEAN_FIX = 'Clean images that have burned-in annotations or overlays, or move them out of the batch.'
EMPTY_FIX = 'Add DICOM files to folders that have none, or move those folders out of the batch.'
SPLIT_NOTE = ('Also found: patient folders 60005 and 60006 contain images from the same study. '
              'Choose Check Again after the fix above to see the details.')
ROOT_DICOMDIR = ('The batch folder contains a DICOMDIR file, the index of an exported disc. The numbered folders beside it are '
                 'usually the disc\'s own numbering, not patient numbers. Put each patient\'s files into a folder named with that '
                 'patient\'s number, move the DICOMDIR file out of the batch folder, then retry.')


def fix_line(*steps):
    text = ' '.join(steps)
    return 'To fix: ' + text[0].lower() + text[1:] + ' Then choose Check Again.'


class Batch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        # The batch folder's own name carries identity and a date; it must never be shown.
        self.source = self.root / 'Batch VELLACOTT 03.14.2026'
        self.source.mkdir()
        self.output = self.root / 'output'

    def put(self, relative, fault=None, name=NAME, study=None, **values):
        """A DICOM file whose patient ID follows its patient folder, damaged in the way named by fault."""
        path = self.source / relative
        folder = relative.split('/')[0]
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            ds = make_dicom(path, identity='7' + folder, study=study)
            ds.PatientName, ds.PatientID = name, '7' + folder
            for keyword, value in values.items():
                setattr(ds, keyword, value)
            if fault == 'no_image':
                del ds.PixelData
            elif fault == 'identifiers':
                ds.SOPInstanceUID = '1.2.not'
            elif fault == 'burned_in':
                ds.BurnedInAnnotation = 'YES'
            elif fault == 'overlay':
                ds.add_new(0x60003000, 'OW', b'\0\0')
            if fault == 'transfer_syntax':
                del ds.file_meta.TransferSyntaxUID
                ds.save_as(path, implicit_vr=False, little_endian=True, enforce_file_format=False)
            else:
                ds.save_as(path, enforce_file_format=True)
        if fault == 'incomplete':
            path.write_bytes(path.read_bytes()[:-3])
        elif fault == 'cut_before_name':
            self.cut(path, 3)
        return ds

    def cut(self, path, size):
        """Keep a file up to size bytes after the start of its PatientName element."""
        data = path.read_bytes()
        path.write_bytes(data[:data.rfind(b'\x10\x00\x10\x00') + size])

    def junk(self, relative):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'not dicom')

    def dicomdir(self, relative):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        ds = Dataset()
        ds.file_meta = FileMetaDataset()
        ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.file_meta.MediaStorageSOPClassUID = '1.2.840.10008.1.3.10'
        ds.file_meta.MediaStorageSOPInstanceUID = '2.25.77'
        ds.FileSetID = 'DISC'
        pydicom.dcmwrite(path, ds, enforce_file_format=True)

    def blocked(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with self.assertRaises(engine.BatchError) as caught:
                engine.scan(self.source)
        if caught.exception.blocked is not None:
            self.assert_shape(str(caught.exception))
        return caught.exception

    def assert_shape(self, message):
        lines = message.split('\n')
        self.assertLessEqual(len(lines), engine.MESSAGE_LINES)
        fixes = [line for line in lines if line.startswith('To fix: ')]
        self.assertEqual(len(fixes), 1)
        self.assertTrue(fixes[0].endswith('Then choose Check Again.'))
        self.assertLessEqual(sum(line.startswith('Also found: ') for line in lines), 1)

    def lines(self):
        return str(self.blocked()).split('\n')

    def places(self, error):
        return [problem['place'] for problem in error.blocked['problems']]

    def cli(self, *arguments):
        result = subprocess.run([sys.executable, '-B', str(ENGINE), '--source', str(self.source), *(arguments or ('--scan',))],
                                capture_output=True, text=True, check=False, timeout=scaled(15))
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(result.returncode, 1)
        self.assertEqual([event['event'] for event in events].count('error'), 1)
        self.assertEqual(events[-1]['event'], 'error')
        return events[-1], result

    def assert_private(self, *texts):
        for text in texts:
            for secret in SECRETS:
                self.assertNotIn(secret, text.casefold())
            for path in (str(self.root), os.path.realpath(self.root)):
                self.assertNotIn(path, text)

    def assert_report_private(self):
        error = self.blocked()
        event, result = self.cli()
        self.assertEqual(event['message'], str(error))
        self.assertEqual(result.stderr, '')
        self.assert_private(str(error), json.dumps(error.blocked, ensure_ascii=False), result.stdout, result.stderr)
        return error


class OneMessageTests(Batch):
    COUNTS = {'unsupported': 2, 'incomplete': 3, 'no_image': 1, 'unreadable': 1, 'identifiers': 1, 'transfer_syntax': 1,
              'burned_in': 2, 'overlay': 1}

    def everything(self):
        self.put('60001/T2/IM0001.dcm')
        for kind, count in self.COUNTS.items():
            for number in range(1, count + 1):
                relative = f'60001/{kind}/IM{number:04d}.dcm'
                if kind == 'unsupported':
                    self.put(relative, Modality='PT')
                elif kind == 'unreadable':
                    self.junk(relative)
                else:
                    self.put(relative, fault=kind)
        (self.source / '60002').mkdir()
        study = '2.25.' + str(uuid.uuid4().int)
        self.put('60005/A/IM0001.dcm', study=study)
        self.put('60006/A/IM0001.dcm', study=study)

    def test_small_mixed_batch_has_this_exact_message(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/PET/IM0001.dcm', Modality='PT')
        self.put('60002/DWI/IM0001.dcm')
        self.put('60002/DWI/IM0002.dcm', fault='incomplete')
        self.put('60002/DWI/IM0003.dcm', fault='incomplete')
        (self.source / '60003').mkdir()
        self.assertEqual(self.lines(), [
            '3 files in 2 patient folders cannot be processed.',
            '• 1 file is of an unsupported type (PET): 60001/PET/IM0001.dcm',
            '• 2 files are incomplete: 60002/DWI/IM0002.dcm and 60002/DWI/IM0003.dcm',
            '• Patient folder 60003 contains no readable DICOM files.',
            fix_line(UNSUPPORTED_FIX, AGAIN_FIX, EMPTY_FIX)])

    def test_every_problem_is_counted_in_one_message(self):
        self.everything()
        lines = self.lines()
        self.assertEqual(lines[0], '12 files in patient folder 60001 cannot be processed.')
        self.assertEqual([line.split(':')[0] for line in lines[1:9]], [
            '• 2 files are of an unsupported type (PET)', '• 3 files are incomplete',
            '• 1 image or dose file holds no readable image data', '• 1 file could not be read',
            '• 1 file lacks a valid required class, instance, study or series UID', '• 1 file lacks a valid transfer syntax',
            '• Burned-in annotations are declared in 2 files', '• An overlay was found in 1 file'])
        self.assertEqual(lines[9:], ['• Patient folder 60002 contains no readable DICOM files.',
                                     fix_line(UNSUPPORTED_FIX, AGAIN_FIX, CLEAN_FIX, EMPTY_FIX), SPLIT_NOTE])

    def test_scan_run_and_command_line_give_the_same_report(self):
        self.everything()
        error = self.blocked()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with self.assertRaises(engine.BatchError) as from_run:
                engine.run(self.source, self.output, progress=lambda *a, **k: None)
        self.assertEqual(str(from_run.exception), str(error))
        self.assertEqual(from_run.exception.blocked, error.blocked)
        for arguments in (('--scan',), ('--destination', str(self.output))):
            event, result = self.cli(*arguments)
            self.assertEqual(event['message'], str(error))
            self.assertEqual({key: event[key] for key in EVENT_FIELDS}, json.loads(json.dumps(error.blocked)))
            self.assertEqual(result.stderr, '')

    def test_event_numbers_agree_with_the_message(self):
        self.everything()
        details = self.blocked().blocked
        self.assertEqual(set(details), EVENT_FIELDS)
        self.assertEqual(details['blocked_files'], self.COUNTS)
        self.assertEqual(details['unsupported_types'], {'PT': 2})
        self.assertEqual(details['empty_folders'], 1)
        self.assertEqual(details['problems_not_listed'], 0)
        for kind, count in self.COUNTS.items():
            found = [problem for problem in details['problems'] if problem['kind'] == kind]
            self.assertEqual(sum(problem['files'] for problem in found), count, kind)
            for problem in found:
                expected = {'kind', 'files', 'place', 'patient'} | ({'types'} if kind == 'unsupported' else set())
                self.assertEqual(set(problem) - {'path'}, expected)
                self.assertEqual(problem.get('path', problem['place']), problem['place'])
        self.assertEqual(details['problems'][0], {'kind': 'unsupported', 'files': 2, 'place': '60001/unsupported',
                                                 'patient': '60001', 'path': '60001/unsupported', 'types': {'PT': 2}})

    def test_places_beyond_the_cap_are_counted(self):
        self.everything()
        complete = self.blocked()
        with patch.object(engine, 'PLACES_LISTED', 3):
            capped = self.blocked()
        self.assertEqual(str(capped), str(complete))
        self.assertEqual(capped.blocked['problems'], complete.blocked['problems'][:3])
        self.assertEqual(capped.blocked['problems_not_listed'], len(complete.blocked['problems']) - 3)

    def test_places_that_would_make_the_event_too_long_are_counted(self):
        self.everything()
        complete = self.blocked()
        sizes = [len(json.dumps(problem)) for problem in complete.blocked['problems']]
        for budget, listed in ((sum(sizes[:4]), 4), (sum(sizes[:4]) - 1, 3), (0, 0)):
            with self.subTest(budget=budget), patch.object(engine, 'PLACES_BYTES', budget):
                capped = self.blocked()
                self.assertEqual(str(capped), str(complete))
                self.assertEqual(capped.blocked['problems'], complete.blocked['problems'][:listed])
                self.assertEqual(capped.blocked['problems_not_listed'], len(sizes) - listed)

    def test_folder_with_only_blocked_files_is_not_called_empty(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60002/T2/IM0001.dcm', Modality='PT')
        error = self.blocked()
        self.assertEqual(str(error).split('\n'), ['1 file in patient folder 60002 cannot be processed.',
                                                  '• 1 file is of an unsupported type (PET): 60002/T2/IM0001.dcm',
                                                  fix_line(UNSUPPORTED_FIX)])
        self.assertEqual(error.blocked['empty_folders'], 0)

    def test_empty_folders_are_named_in_order(self):
        self.put('1/T2/IM0001.dcm')
        for folder in ('10', '2', '009'):
            (self.source / folder).mkdir()
        self.assertEqual(self.lines()[0], 'Patient folders 2, 009 and 10 contain no readable DICOM files.')

    def test_a_blocked_run_writes_nothing(self):
        self.everything()
        before = {path: path.read_bytes() for path in self.source.rglob('*') if path.is_file()}
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with self.assertRaises(engine.BatchError):
                engine.run(self.source, self.output, progress=lambda *a, **k: None)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('.dicom-batch-*')), [])
        self.assertEqual({path: path.read_bytes() for path in self.source.rglob('*') if path.is_file()}, before)

    def test_other_errors_carry_no_file_fields(self):
        self.source = self.root / 'missing'
        event, _result = self.cli()
        self.assertEqual(set(event), {'event', 'message', 'cancelled', 'cleanup_failed'})


class PlaceTests(Batch):
    def test_one_file(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/T2/IM0002.dcm', fault='burned_in')
        self.assertEqual(self.lines(), ['1 file in patient folder 60001 cannot be processed.',
                                        '• Burned-in annotations are declared in 1 file: 60001/T2/IM0002.dcm',
                                        fix_line(CLEAN_FIX)])

    def test_more_than_three_places_are_summarised(self):
        for folder in 'ABCDE':
            self.put(f'60001/{folder}/IM0001.dcm')
            self.put(f'60001/{folder}/IM0002.dcm', fault='overlay')
        self.assertEqual(self.lines()[1], '• An overlay was found in 5 files: 60001/A/IM0002.dcm, 60001/B/IM0002.dcm, '
                                          '60001/C/IM0002.dcm and 2 more files in 2 folders')

    def test_further_files_in_one_folder_name_no_folder_count(self):
        self.put('60001/T2/IM0001.dcm')
        for number in range(2, 7):
            self.put(f'60001/T2/IM{number:04d}.dcm', fault='overlay')
        self.assertEqual(self.lines()[1], '• An overlay was found in 5 files: 60001/T2/IM0002.dcm, 60001/T2/IM0003.dcm, '
                                          '60001/T2/IM0004.dcm and 2 more files')

    def test_further_places_are_counted_by_their_files(self):
        for folder in 'ABC':
            self.put(f'60001/{folder}/IM0001.dcm')
            self.put(f'60001/{folder}/IM0002.dcm', fault='overlay')
        for number in range(1, 5):
            self.put(f'60001/D/IM{number:04d}.dcm', fault='overlay')
        self.assertEqual(self.lines()[1], '• An overlay was found in 7 files: 60001/A/IM0002.dcm, 60001/B/IM0002.dcm, '
                                          '60001/C/IM0002.dcm and 4 more files')

    def test_folder_stands_for_its_files_when_all_share_the_problem(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/PET/IM0001.dcm', Modality='PT')
        self.put('60001/PET/IM0002.dcm', Modality='PT')
        (self.source / '60001' / 'PET' / 'notes.txt').write_text('export log')
        (self.source / '60001' / 'PET' / '.DS_Store').write_bytes(b'finder')
        self.assertEqual(self.lines()[1], '• 2 files are of an unsupported type (PET): 60001/PET')

    def test_files_are_named_when_the_folder_also_holds_a_good_one(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/T2/IM0002.dcm', Modality='PT')
        self.put('60001/T2/IM0003.dcm', Modality='PT')
        self.assertEqual(self.lines()[1], '• 2 files are of an unsupported type (PET): 60001/T2/IM0002.dcm and 60001/T2/IM0003.dcm')

    def test_folder_with_two_problems_names_the_files(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/X/IM0001.dcm', fault='overlay')
        self.put('60001/X/IM0002.dcm', fault='burned_in')
        self.assertEqual(self.places(self.blocked()), ['60001/X/IM0002.dcm', '60001/X/IM0001.dcm'])

    def test_whole_patient_folder(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60002/A/IM0001.dcm', Modality='PT')
        self.put('60002/B/IM0001.dcm', Modality='PT')
        self.assertEqual(self.lines()[:2], ['2 files in patient folder 60002 cannot be processed.',
                                            '• 2 files are of an unsupported type (PET): 60002'])

    def test_numbers_in_names_are_ordered_by_value(self):
        self.put('60001/T2/IM0001.dcm')
        for number in (10, 2, 3):
            self.put(f'60001/T2/IM{number}.dcm', fault='overlay')
        self.assertEqual(self.places(self.blocked()), ['60001/T2/IM2.dcm', '60001/T2/IM3.dcm', '60001/T2/IM10.dcm'])


    def test_names_are_ordered_as_macos_shows_them(self):
        # The result of localizedStandardCompare on macOS 27.
        shown = [
            '_x.dcm', '(1).dcm', '[1].dcm', '#1.dcm', '+1.dcm', '~1.dcm',
            '1.dcm', '01.dcm', '2.25.18446744073709551616.dcm', '2.25.9.dcm', '2.25.18446744073709551626.dcm', '2.25.99999999999999999999999999999999999999.dcm',
            '2.25.1234567890123456789012345678901.dcm', '2.25.18446744073709551615.dcm', 'a scan.dcm', 'a_scan.dcm', 'a-scan.dcm', 'ascan.dcm',
            'Ascan.dcm', 'áscan.dcm', 'e.dcm', 'é.dcm', 'f.dcm', 'IM 1.dcm',
            'IM_1.dcm', 'IM-1.dcm', 'IM.1.dcm', 'IM(1).dcm', 'IM1 (2).dcm', 'IM1 copy.dcm',
            'IM1.dcm', 'IM01.dcm', 'IM001.dcm', 'im2.dcm', 'IM2.dcm', 'IM10.dcm',
            'x_2.dcm', 'x-2.dcm', 'x(2).dcm', 'x2.dcm',
        ]
        self.assertEqual(sorted(reversed(shown), key=engine.finder_order), shown)

    def test_work_grows_with_the_number_of_files_not_its_square(self):
        calls = []
        for number in range(1, 41):
            self.put(f'60001/flat/1.2.840.99999.{number}.dcm', **({'Modality': 'PT'} if number % 2 else {}))
        for name in ('finder_order', 'redact'):
            def counted(*arguments, original=getattr(engine, name)):
                calls.append(1)
                return original(*arguments)
            with self.subTest(name), patch.object(engine, name, counted):
                calls.clear()
                self.blocked()
                self.assertLess(len(calls), 40 * 6)


class TypeTests(Batch):
    def types(self, codes):
        self.put('60001/T2/IM0001.dcm')
        for number, code in enumerate(codes, 1):
            self.put(f'60001/X/IM{number:04d}.dcm', Modality=code)
        return self.blocked()

    def test_several_types_are_counted_most_frequent_first(self):
        error = self.types(['RTIMAGE', 'SR', 'PT', 'SR', 'PT', 'PT'])
        self.assertIn('• 6 files are of an unsupported type (3 PET, 2 structured report, 1 RT Image): 60001/X', str(error).split('\n'))
        self.assertEqual(error.blocked['unsupported_types'], {'PT': 3, 'SR': 2, 'RTIMAGE': 1})

    def test_five_types_are_all_named(self):
        error = self.types(['PT', 'SR', 'RTIMAGE', 'RTRECORD', 'NM'])
        self.assertIn('(1 nuclear medicine, 1 PET, 1 RT Image, 1 RT treatment record, 1 structured report)', str(error))

    def test_more_than_five_types_are_combined(self):
        error = self.types(['PT', 'PT', 'PT', 'SR', 'SR', 'RTIMAGE', 'RTRECORD', 'REG', 'SEG'])
        self.assertIn('(3 PET, 2 structured report, 1 RT Image, 1 RT treatment record, 2 of other types)', str(error))

    def test_unknown_and_empty_types_are_other_type(self):
        error = self.types(['ZZQX', '', 'PT'])
        self.assertIn('(1 PET, 2 of other types)', str(error))
        self.assertEqual(error.blocked['unsupported_types'], {'PT': 1, 'other': 2})
        self.assertEqual(error.blocked['problems'][0]['types'], {'PT': 1, 'other': 2})
        self.assertNotIn('ZZQX', str(error) + json.dumps(error.blocked))


class PrivacyTests(Batch):
    def test_name_in_the_path_of_a_readable_blocked_file_is_masked(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/VELLACOTT_HORATIO/Vellacott scan.dcm', Modality='PT')
        self.assertEqual(self.places(self.assert_report_private()), ['60001/…/… scan.dcm'])

    def test_unreadable_file_name_is_replaced_by_its_position(self):
        self.put('60001/T2/IM0001.dcm')
        self.junk('60001/T2/PASCOE_LINNET.dcm')
        self.assertEqual(self.places(self.assert_report_private()), ['the 2nd of 2 items in 60001/T2, sorted by name'])

    def test_file_cut_before_the_name_does_not_vouch_for_its_name(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/T2/Pascoe Linnet.dcm', fault='cut_before_name', name='PASCOE^LINNET')
        error = self.assert_report_private()
        self.assertEqual(error.blocked['blocked_files'], {'incomplete': 1})
        self.assertEqual(self.places(error), ['the 2nd of 2 items in 60001/T2, sorted by name'])

    def test_file_cut_inside_the_name_or_id_does_not_vouch_for_its_name(self):
        self.put('60001/T2/IM0001.dcm')
        name = 'PASCOE^LINNET'
        header, whole = 8, 8 + len(name) + 1
        # Before and in the name, between name and ID, and in the ID. The name is padded to an even length.
        for size in (header, header + 2, whole, whole + 3, whole + header, whole + header + 3):
            with self.subTest(size=size):
                self.put('60001/T2/Pascoe Linnet 760001.dcm', name=name)
                self.cut(self.source / '60001/T2/Pascoe Linnet 760001.dcm', size)
                self.assertEqual(self.places(self.assert_report_private()), ['the 2nd of 2 items in 60001/T2, sorted by name'])

    def test_folder_where_nothing_could_be_read_is_not_named(self):
        self.put('60001/T2/IM0001.dcm')
        self.junk('60001/PASCOE_LINNET/deeper/IM0001.dcm')
        self.put('60001/Linnet Pascoe/IM0001.dcm', fault='cut_before_name', name='PASCOE^LINNET')
        self.put('60001/Linnet Pascoe/IM0002.dcm', fault='cut_before_name', name='PASCOE^LINNET')
        self.assertEqual(self.places(self.assert_report_private()),
                         ['a subfolder of 60001 where no file could be read'] * 2)

    def test_single_unreadable_file_in_an_unread_folder_is_not_named(self):
        self.put('60001/T2/IM0001.dcm')
        self.junk('60001/PASCOE_LINNET/IM0001.dcm')
        self.assertEqual(self.places(self.assert_report_private()), ['a subfolder of 60001 where no file could be read'])

    def test_name_from_one_blocked_file_masks_the_place_of_another(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/DRUMGOOLE/IM0001.dcm', Modality='PT')
        self.put('60002/T2/IM0001.dcm', name=OTHER)
        self.put('60002/T2/IM0002.dcm', name=OTHER, fault='burned_in')
        self.assertIn('60001/…/IM0001.dcm', self.places(self.blocked()))
        (self.source / '60002' / 'T2' / 'IM0001.dcm').unlink()
        self.assertIn('60001/…/IM0001.dcm', self.places(self.assert_report_private()))

    def test_institution_physician_and_operator_folders_are_masked(self):
        self.put('60001/T2/IM0001.dcm')
        for folder in ('Harrowgate', 'Quarles', 'Tolliver'):
            self.put(f'60001/{folder}/IM0001.dcm', Modality='PT', InstitutionName='Harrowgate Infirmary',
                     ReferringPhysicianName='QUARLES^BEDE', OperatorsName='TOLLIVER^MAUD')
        self.assertEqual(self.places(self.assert_report_private()), ['60001/…/IM0001.dcm (the 1st of 3 folders that look alike here, '
                         'sorted by name)', '60001/…/IM0001.dcm (the 2nd of 3 folders that look alike here, sorted by name)',
                         '60001/…/IM0001.dcm (the 3rd of 3 folders that look alike here, sorted by name)'])

    def assert_folder_hidden(self, folder, **values):
        path = f'60001/{folder}/IM0001.dcm'
        self.put(path, Modality='PT', SpecificCharacterSet='ISO_IR 192', **values)
        problem = self.blocked().blocked['problems'][0]
        (self.source / path).unlink()
        (self.source / path).parent.rmdir()
        self.assertNotIn('path', problem)
        self.assertEqual(problem['place'], '60001/…/IM0001.dcm')

    def test_names_spelled_or_joined_differently_are_masked(self):
        self.put('60001/T2/IM0001.dcm')
        for name, folder in (('LI^NA', 'LINA'), ('LI^NA', 'nali'), ('WU^LI', 'WuLi'), ('王^伟', '王伟'), ('Wang^Wei=王^伟', '王 伟'),
                             ('王^小明', '王小明'), ('MÜLLER^JÖRG', 'MUELLER_JOERG'), ('MÜLLER^JÖRG', 'Muller Jorg'),
                             ('MUELLER^JOERG', 'Müller Jörg'), ('HÅKONSEN^ÅSE', 'HAAKONSEN AASE'), ('शर्मा^राहुल', 'शर्मा_राहुल'),
                             ('ใจดี^สมชาย', 'สมชาย ใจดี')):
            with self.subTest(name=name, folder=folder):
                self.assert_folder_hidden(folder, name=name)

    def test_record_numbers_written_differently_are_masked(self):
        self.put('60001/T2/IM0001.dcm')
        for number, folder in (('123456', '123-456'), ('123456', '1234 56'), ('AB48213', '48213'), ('MRN048213', '48213'),
                               ('48213', 'MRN48213'), ('123-456', '123456')):
            with self.subTest(number=number, folder=folder):
                self.assert_folder_hidden(folder, PatientID=number)

    def test_other_patient_ids_and_responsible_person_are_masked(self):
        self.put('60001/T2/IM0001.dcm')
        other = Dataset()
        other.PatientID = 'HOSP-77'
        self.assert_folder_hidden('HOSP-77', OtherPatientIDsSequence=[other])
        self.assert_folder_hidden('Pascoe', ResponsiblePerson='PASCOE^LINNET')

    def test_technical_folder_names_stay_visible_beside_short_names(self):
        self.put('60001/T2/IM0001.dcm')
        for name in ('LI^NA', '王^伟', 'MÜLLER^JÖRG'):
            for folder in ('Brain 3D', 't2_tse_tra', 'PET-CT 1 2', 'ax 48 213'):
                with self.subTest(name=name, folder=folder):
                    path = f'60001/{folder}/IM0001.dcm'
                    self.put(path, Modality='PT', SpecificCharacterSet='ISO_IR 192', name=name)
                    self.assertEqual(self.places(self.blocked()), [path])
                    (self.source / path).unlink()

    def test_dates_long_numbers_and_uids_are_masked(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/2026-03-14/8812345/1.2.840.99999.5.dcm', Modality='PT')
        self.assertEqual(self.places(self.assert_report_private()), ['60001/…/…/….dcm'])

    def test_technical_names_of_unreadable_files_are_shown(self):
        self.put('60001/T2/IM0001.dcm')
        self.junk('60001/T2/IM0007.dcm')
        self.junk('60001/T2/7.dcm')
        self.put('60001/T2/MR_0003', fault='cut_before_name')
        self.assertEqual(sorted(self.places(self.blocked())), ['60001/T2/7.dcm', '60001/T2/IM0007.dcm', '60001/T2/MR_0003'])

    def test_other_names_of_unreadable_files_are_not_shown(self):
        self.put('60001/T2/IM0001.dcm')
        for name in ('12345678.dcm', 'Roe^John.dcm', 'scan one.dcm'):
            self.junk('60001/T2/' + name)
        error = self.blocked()
        self.assertEqual(self.places(error), [f'the {position} of 4 items in 60001/T2, sorted by name'
                                              for position in ('1st', '3rd', '4th')])
        for hidden in ('12345678', 'Roe', 'John', 'scan one'):
            self.assertNotIn(hidden, str(error) + json.dumps(error.blocked))

    def test_unreadable_file_named_like_a_known_number_or_a_date_is_not_shown(self):
        self.put('60001/T2/IM0001.dcm', PatientID='1234')
        for name in ('1234.dcm', 'IM1960_0102.dcm', 'IM0102_1960.dcm'):
            self.junk('60001/T2/' + name)
        error = self.blocked()
        self.assertEqual(self.places(error), [f'the {position} of 4 items in 60001/T2, sorted by name'
                                              for position in ('1st', '3rd', '4th')])
        for hidden in ('1234', '1960', '0102'):
            self.assertNotIn(hidden, str(error) + json.dumps(error.blocked))

    def test_a_path_is_given_only_when_nothing_in_it_is_hidden(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/T2/IM0002.dcm', Modality='PT')
        self.put('60001/Vellacott/IM0003.dcm', Modality='PT')
        self.junk('60001/T2/scan one.dcm')
        self.junk('60002/IM0004.dcm')
        found = [(problem['patient'], problem.get('path')) for problem in self.assert_report_private().blocked['problems']]
        self.assertEqual(sorted(found, key=str), [('60001', '60001/T2/IM0002.dcm'), ('60001', None), ('60001', None),
                                                  ('60002', '60002/IM0004.dcm')])


class RecordedNumberTests(Batch):
    """Numbers that the files record are hidden in locations, as in labels."""
    def location(self, folder, **values):
        shutil.rmtree(self.source / '00001', ignore_errors=True)
        self.put(f'00001/{folder}/IM0001.dcm')
        self.put(f'00001/{folder}/IM0002.dcm', **values)
        self.put(f'00001/{folder}/scan.dcm', fault='burned_in', **values)
        error = self.blocked()
        [problem] = error.blocked['problems']
        return str(error), problem

    def test_recorded_numbers_in_folder_names_are_hidden(self):
        for keyword, value, folder in (('StudyID', '59324', 'StudyID_59324'), ('AdmissionID', '59324', 'AdmissionID_59324'),
                                       ('MedicalRecordLocator', 'MRL 59324', 'MRL_59324'), ('ClinicalTrialSubjectID', '5932', 'Subject 5932'),
                                       ('ClinicalTrialSubjectReadingID', 'TR-59-32', 'TR-59-32'),
                                       ('ClinicalTrialSubjectID', 'ABC-59324', 'x59324'),
                                       ('ClinicalTrialSubjectID', 'SITE1^59324', 'Subj_59324'),      # as in labels, with and
                                       ('ClinicalTrialSubjectReadingID', '5932^SITE1', 'Visit 5932')):   # without what follows ^
            with self.subTest(keyword=keyword, value=value):
                message, problem = self.location(folder, **{keyword: value})
                number = '5932' if '5932' in folder else '59'
                self.assertNotIn(number, message)
                self.assertNotIn(number, problem['place'])
                self.assertNotIn('path', problem)

    def test_a_piece_of_a_trial_subject_id_is_hidden_too(self):
        message, problem = self.location('TRIAL', ClinicalTrialSubjectReadingID='TRIAL-5932')
        self.assertNotIn('TRIAL', message)
        self.assertNotIn('path', problem)

    def test_short_and_usual_numbers_and_the_patient_folder_stay(self):
        for keyword, value, folder in (('StudyID', '10', 'Series 10'), ('AdmissionID', '5932', 'Scan 5932'),
                                       ('ClinicalTrialSubjectID', '123', 'Scan 123'), ('ClinicalTrialSubjectID', '4550', 'Dose 4550'),
                                       ('ClinicalTrialSubjectReadingID', 'TRIAL-5932', 'Axial'), ('StudyID', '00001', 'T2')):
            with self.subTest(keyword=keyword, value=value):
                message, problem = self.location(folder, **{keyword: value})
                self.assertIn(f'00001/{folder}/scan.dcm', message)
                self.assertEqual(problem['path'], f'00001/{folder}/scan.dcm')


class StopAtOnceTests(Batch):
    def setUp(self):
        super().setUp()
        self.junk('60001/a.dcm')
        self.put('60001/z.dcm')

    def assert_stops(self, message):
        error = self.blocked()
        self.assertEqual(str(error), message)
        self.assertIsNone(error.blocked)

    def test_symbolic_link(self):
        (self.source / '60002').mkdir()
        (self.source / '60002' / 'link.dcm').symlink_to(self.source / '60001' / 'z.dcm')
        self.assert_stops('Symbolic links are not supported. Use a local copy of the input folders.')

    def test_file_at_the_batch_root(self):
        (self.source / 'notes.txt').write_text('export log')
        self.assert_stops('The batch folder must contain only numeric patient folders. Move unrelated root items elsewhere: 1 file.')

    def test_hidden_items_at_the_batch_root_are_counted(self):
        for name in ('.hidden-export', 'notes.txt'):
            (self.source / name).write_text('export log')
        (self.source / 'Export of a patient').mkdir()
        self.assert_stops(self.RENAME.format('1 folder in the batch folder is') + ' Also there: 2 files, 1 of them hidden '
                          '(in the Finder, Command-Shift-Period shows hidden items).')

    RENAME = ('Each patient folder must be named with that patient\'s study number, digits only (for example 00001). {} not named that '
              'way. Rename patient folders with their study numbers. Other files and folders belong outside the batch folder.')

    def test_folder_that_is_not_numeric(self):
        (self.source / 'extra').mkdir()
        self.assert_stops(self.RENAME.format('1 folder in the batch folder is'))

    def test_patient_folders_under_other_names_are_counted_and_not_named(self):
        for name in ('Vellacott_Ann', 'S01-0001', 'HN_001'):
            (self.source / name).mkdir()
        self.assert_stops(self.RENAME.format('3 folders in the batch folder are'))

    def test_a_hidden_folder_is_no_patient_folder(self):
        (self.source / '.cache').mkdir()
        self.assert_stops('The batch folder must contain only numeric patient folders. Move unrelated root items elsewhere: 1 folder, '
                          '1 of them hidden (in the Finder, Command-Shift-Period shows hidden items).')

    def test_the_folder_of_one_patient_is_not_a_batch(self):
        (self.source / 'T2 series').mkdir()
        for name in ('IM0001.dcm', 'IM0002'):
            self.put(name)
            self.assert_stops(self.RENAME.format('1 folder in the batch folder is') + f' Also there: {1 + (name == "IM0002")} '
                              f'file{"s" if name == "IM0002" else ""}. The chosen folder holds DICOM files itself. The folder of one '
                              'patient is not a batch: choose the folder that holds the patient folders.')

    def test_files_of_one_patient_chosen_as_the_batch(self):
        shutil.rmtree(self.source / '60001')
        (self.source / 'notes.txt').write_text('export log')
        (self.source / 'IM0001').write_bytes(bytes(128) + b'DICM')
        self.assert_stops('The chosen folder holds DICOM files itself. The folder of one patient is not a batch: choose the folder that '
                          'holds the patient folders.')

    def test_a_stray_dicom_file_beside_patient_folders_is_to_be_moved(self):
        self.put('IM0001.dcm')
        self.assert_stops('The batch folder must contain only numeric patient folders. Move unrelated root items elsewhere: 1 file.')

    def test_a_file_at_the_root_that_cannot_be_opened_does_not_replace_the_message(self):
        (self.source / 'notes.txt').write_text('export log')
        (self.source / 'notes.txt').chmod(0)
        self.addCleanup((self.source / 'notes.txt').chmod, 0o600)
        self.assert_stops('The batch folder must contain only numeric patient folders. Move unrelated root items elsewhere: 1 file.')

    def test_cancellation_after_a_blocked_file(self):
        cancellation = engine.Cancellation()

        def progress(event, **values):
            if values.get('files_examined', 0) >= 2:
                cancellation.cancel()

        clock = itertools.count()
        with patch.object(engine.time, 'monotonic', lambda: next(clock)):
            with self.assertRaises(engine.BatchError) as caught:
                engine.run(self.source, self.output, progress=progress, cancellation=cancellation)
        self.assertEqual(str(caught.exception), 'Processing was cancelled. No completed output was published.')
        self.assertTrue(caught.exception.cancelled)
        self.assertIsNone(caught.exception.blocked)


class DicomdirTests(Batch):
    def test_dicomdir_in_a_patient_folder_is_left_out(self):
        self.put('60001/T2/IM0001.dcm')
        self.dicomdir('60001/DICOMDIR')
        records, _patients, excluded = engine.scan(self.source)
        self.assertEqual((len(records), excluded), (1, 1))
        result = engine.run(self.source, self.output, progress=lambda *a, **k: None)
        self.assertEqual((result['processed'], result['excluded_files']), (1, 1))
        written = [path for path in self.output.rglob('*') if path.is_file() and path.suffix != '.json']
        self.assertEqual([path.suffix for path in written], ['.dcm'])
        self.assertNotEqual(pydicom.dcmread(written[0]).file_meta.MediaStorageSOPClassUID, '1.2.840.10008.1.3.10')

    def test_dicomdir_at_the_batch_root_stops_the_batch(self):
        for name in ('DICOMDIR', 'dicomdir'):
            with self.subTest(name=name):
                self.source = self.root / f'disc-{name}-{name.isupper()}'
                self.put('60001/T2/IM0001.dcm')
                self.dicomdir(name)
                error = self.blocked()
                self.assertEqual(str(error), ROOT_DICOMDIR)
                self.assertIsNone(error.blocked)

    def test_folder_with_only_a_dicomdir_has_no_dicom_files(self):
        self.put('60001/T2/IM0001.dcm')
        self.dicomdir('60002/DICOMDIR')
        error = self.blocked()
        self.assertEqual(str(error).split('\n'), ['Patient folder 60002 contains no readable DICOM files.', fix_line(EMPTY_FIX)])
        self.assertEqual(error.blocked, {'blocked_files': {}, 'unsupported_types': {}, 'empty_folders': 1,
                                         'problems': [], 'problems_not_listed': 0,
                                         'can_leave_out': {'unsupported': 0, 'annotated': 0, 'patients': ['60002'], 'patients_left': 1}})


class NamedFailureTests(Batch):
    """What stops at once, or unexpectedly, still says at which file, without showing what names the patient."""
    def stopped(self, operation):
        with self.assertRaises(engine.BatchError) as caught:
            operation()
        message = str(caught.exception)
        for secret in SECRETS:
            self.assertNotIn(secret, message.lower())
        return message

    def locked(self, path):
        path.chmod(0)
        self.addCleanup(path.chmod, 0o700)
        if os.access(path, os.R_OK):
            self.skipTest('permissions do not bind this user')

    def run_batch(self):
        return engine.run(self.source, self.output, progress=lambda *a, **k: None)

    def test_an_unreadable_file_is_named_with_its_name_hidden(self):
        self.put('70001/series/IM0001.dcm')
        self.put('70001/series/VELLACOTT.dcm')
        self.locked(self.source / '70001/series/VELLACOTT.dcm')
        message = self.stopped(lambda: engine.scan(self.source))
        self.assertEqual(message, engine.INPUT_UNREADABLE + ' File: the 2nd of 2 items in 70001/series, sorted by name.')

    def test_the_first_file_read_can_be_the_unreadable_one(self):
        self.put('70001/IM0001.dcm')
        self.locked(self.source / '70001/IM0001.dcm')
        self.assertEqual(self.stopped(lambda: engine.scan(self.source)), engine.INPUT_UNREADABLE + ' File: 70001/IM0001.dcm.')

    def test_an_unreadable_folder_is_named(self):
        self.put('70001/a/IM0001.dcm')
        self.put('70001/VELLACOTT HORATIO/IM0002.dcm')
        self.locked(self.source / '70001/VELLACOTT HORATIO')
        message = self.stopped(lambda: engine.scan(self.source))
        self.assertIn('cannot be listed', message)
        self.assertIn('Folder: the ', message)
        self.assertIn('70001', message)

    def test_a_file_that_becomes_unreadable_during_the_run_is_named(self):
        self.put('70001/IM0001.dcm')
        original, calls = engine.stable_read, []

        def read(path, signature):
            calls.append(path)
            if len(calls) == 2:         # the write pass
                raise engine.BatchError(engine.INPUT_UNREADABLE)
            return original(path, signature)

        with patch.object(engine, 'stable_read', read):
            self.assertEqual(self.stopped(self.run_batch), engine.INPUT_UNREADABLE + ' File: 70001/IM0001.dcm.')

    def test_an_unexpected_error_names_the_file_and_quotes_nothing(self):
        self.put('70001/IM0001.dcm')
        for target in ('clean', 'hide_names'):
            with self.subTest(target), patch.object(engine, target, side_effect=ValueError('VELLACOTT')):
                self.assertEqual(self.stopped(self.run_batch), engine.PROCESSING_FAILURE + ' File: 70001/IM0001.dcm.')
                self.assertFalse(self.output.exists())
                self.assertEqual(list(self.root.glob('.dicom-batch-*')), [])

    def test_file_meta_that_cannot_be_decoded_is_an_unreadable_file(self):
        self.put('70001/IM0001.dcm')
        path = self.source / '70001/IM0001.dcm'
        data = path.read_bytes()
        at = data.index(b'\x02\x00\x03\x00UI')
        for vr in (b'ZZ', b'SV'):
            with self.subTest(vr):
                length = int.from_bytes(data[at + 6:at + 8], 'little')
                value = data[at + 8:at + 8 + length]
                # SV has a long header; three bytes of value are no whole number of its 8.
                element = (data[at:at + 4] + b'SV\0\0' + (3).to_bytes(4, 'little') + value[:3] if vr == b'SV' else
                           data[at:at + 4] + vr + data[at + 6:at + 8 + length])
                changed = data[:at] + element + data[at + 8 + length:]
                meta = int.from_bytes(changed[140:144], 'little') + len(element) - 8 - length
                path.write_bytes(changed[:140] + meta.to_bytes(4, 'little') + changed[144:])
                error = self.stopped_blocked()
                self.assertEqual(error.blocked['blocked_files'], {'unreadable': 1})

    def stopped_blocked(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with self.assertRaises(engine.BatchError) as caught:
                engine.scan(self.source)
        return caught.exception


if __name__ == '__main__':
    unittest.main()
