"""Leaving files and patient folders out on request, and what the output then says about them. All data is synthetic."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pydicom
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence

from test_blocked_files import Batch, NAME, OTHER
from test_engine import ENGINE, engine, make_dicom
from timeouts import scaled

verify_output = engine._verify_module()
MR_SOP = '1.2.840.10008.5.1.4.1.1.4'


def uid():
    return '2.25.' + str(uuid.uuid4().int)


def reference(sop):
    item = Dataset()
    item.ReferencedSOPClassUID, item.ReferencedSOPInstanceUID = MR_SOP, sop
    return item


def pad(path, keyword):
    """Store a UID with a space before it, which a reader does not strip because the file declares the VR of a label."""
    ds = pydicom.dcmread(path)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')     # the value can be longer than the VR allows
        ds.add(DataElement(pydicom.datadict.tag_for_keyword(keyword), 'LO', ' ' + ds[keyword].value))
        ds.save_as(path, enforce_file_format=True)


class LeaveOutCase(Batch):
    def scan(self, *kinds, patients=()):
        """The files that would be written, and the LeaveOut with its counts."""
        leave_out = engine.LeaveOut(kinds, patients)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            records, rows, _excluded = engine.scan(self.source, leave_out=leave_out)
        self.assertEqual(sum(row['files'] for row in rows), len(records))
        self.assertEqual([row['id'] for row in rows], sorted({record.patient for record in records}))
        self.assertFalse({row['id'] for row in rows} & set(leave_out.folders))
        return [record.path.relative_to(self.source).as_posix() for record in records], leave_out

    def reset(self):
        shutil.rmtree(self.source)
        self.source.mkdir()

    def stopped(self, *kinds, patients=()):
        with self.assertRaises(engine.BatchError) as caught:
            self.scan(*kinds, patients=patients)
        self.assert_private(str(caught.exception), json.dumps(caught.exception.blocked or {}, ensure_ascii=False))
        return caught.exception

    def structures(self, relative, study, sops, contours=(), **values):
        """A structure set that names images in two places."""
        path = self.source / relative
        folder = relative.split('/')[0]
        ds = make_dicom(path, identity='7' + folder, study=study, ref=uid())
        ds.PatientName = NAME
        ds.ReferencedImageSequence = Sequence([reference(sop) for sop in sops])
        contour, roi = Dataset(), Dataset()
        contour.ContourImageSequence = Sequence([reference(sop) for sop in contours])
        contour.ContourGeometricType, contour.NumberOfContourPoints, contour.ContourData = 'POINT', 1, [0, 0, 0]
        roi.ReferencedROINumber, roi.ContourSequence = 1, Sequence([contour])
        ds.ROIContourSequence = Sequence([roi])
        for keyword, value in values.items():
            setattr(ds, keyword, value)
        ds.save_as(path, enforce_file_format=True)
        return ds

    def run_batch(self, *kinds, patients=(), **options):
        """Run into the output folder. Returns the events by name and the report."""
        events = []
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            engine.run(self.source, self.output, progress=lambda event, **values: events.append((event, values)),
                       leave_out=engine.LeaveOut(kinds, patients), **options)
        self.order = [event for event, _ in events]
        return dict(events), json.loads((self.output / 'anonymization-report.json').read_text())

    def offer(self, error):
        """The patient folders the error offers to leave out, and how many would remain."""
        found = error.blocked['can_leave_out']
        self.assertEqual((found['unsupported'], found['annotated']), (0, 0))
        return found['patients'], found['patients_left']

    def published(self):
        return sorted(path.relative_to(self.output).as_posix() for path in self.output.rglob('*.dcm'))


class KindTests(LeaveOutCase):
    def setUp(self):
        super().setUp()
        self.image = self.put('60001/T2/IM0001.dcm')
        self.put('60001/PET/IM0001.dcm', Modality='PT')
        self.put('60001/PET/IM0002.dcm', Modality='PT')
        self.put('60001/SR/IM0001.dcm', Modality='SR')
        self.put('60001/Dose/IM0001.dcm', fault='burned_in')
        self.put('60001/Capture/IM0001.dcm', fault='overlay')

    def test_both_options_leave_out_whole_series_and_count_them(self):
        files, left = self.scan('unsupported', 'annotated')
        self.assertEqual(files, ['60001/T2/IM0001.dcm'])
        self.assertEqual(left.fields(folders=True), {
            'patient_folders': 0, 'files': 5, 'unsupported_types': {'PT': 2, 'SR': 1}, 'annotated': 2, 'raw_data': 0,
            'sidecars': 0, 'patients': []})

    def test_each_option_covers_its_own_files_only(self):
        error = self.stopped('unsupported')
        self.assertEqual(error.blocked['blocked_files'], {'burned_in': 1, 'overlay': 1})
        self.assertEqual(error.blocked['can_leave_out'], {'unsupported': 0, 'annotated': 2, 'patients': [], 'patients_left': 1})
        error = self.stopped('annotated')
        self.assertEqual(error.blocked['blocked_files'], {'unsupported': 3})
        self.assertEqual(error.blocked['can_leave_out'], {'unsupported': 3, 'annotated': 0, 'patients': [], 'patients_left': 1})

    def test_without_options_everything_stops_the_batch_and_is_offered(self):
        error = self.stopped()
        self.assertEqual(error.blocked['blocked_files'], {'unsupported': 3, 'burned_in': 1, 'overlay': 1})
        self.assertEqual(error.blocked['can_leave_out'], {'unsupported': 3, 'annotated': 2, 'patients': [], 'patients_left': 1})
        self.assertNotIn('Not left out', str(error))

    def test_a_file_is_not_left_out_of_a_series_that_is_written(self):
        # A series with a missing image would look complete.
        self.put('60001/T2/IM0002.dcm', fault='overlay', SeriesInstanceUID=self.image.SeriesInstanceUID)
        self.put('60001/T2/IM0003.dcm', Modality='OT', SeriesInstanceUID=self.image.SeriesInstanceUID)
        self.put('60002/T2/IM0001.dcm')
        error = self.stopped('unsupported', 'annotated')
        self.assertEqual(error.blocked['blocked_files'], {'unsupported': 1, 'overlay': 1})
        self.assertEqual([problem['place'] for problem in error.blocked['problems']], ['60001/T2/IM0003.dcm', '60001/T2/IM0002.dcm'])
        self.assertEqual(error.blocked['can_leave_out'], {'unsupported': 0, 'annotated': 0, 'patients': ['60001'], 'patients_left': 1})
        self.assertIn('\nNot left out: 2 files in series whose other images are kept, because those series would look complete. '
                      'Leave out the whole patient folder instead.\nTo fix: ', str(error))
        files, left = self.scan(patients=['60001'])
        self.assertEqual((files, left.folders, left.files), (['60002/T2/IM0001.dcm'], {'60001': 8}, 8))

    def test_padding_does_not_hide_that_a_series_is_written(self):
        self.put('60001/T2/IM0002.dcm', fault='burned_in', study=self.image.StudyInstanceUID, SeriesInstanceUID=self.image.SeriesInstanceUID)
        for name in ('IM0002.dcm', 'IM0001.dcm'):       # only the annotated image, then both
            with self.subTest(name=name):
                pad(self.source / '60001/T2' / name, 'SeriesInstanceUID')
                self.assertIn('Burned-in annotations are declared in 1 file: 60001/T2/IM0002.dcm', str(self.stopped('unsupported', 'annotated')))

    def test_a_series_that_is_written_in_another_patient_folder_stops_the_batch(self):
        shared = uid()
        self.put('60003/T2/IM0001.dcm', SeriesInstanceUID=shared)
        self.put('60004/Dose/IM0001.dcm', fault='burned_in', SeriesInstanceUID=shared)
        self.put('60004/T2/IM0001.dcm')
        self.assertIn('Patient folders 60003 and 60004 contain files of the same series.', str(self.stopped('unsupported', 'annotated')))

    def test_damaged_files_are_never_left_out_alone(self):
        for number, fault in enumerate(('incomplete', 'no_image', 'identifiers', 'transfer_syntax'), 1):
            self.put(f'60001/Broken/IM{number:04d}.dcm', fault=fault)
        self.junk('60001/Broken/IM0005.dcm')
        error = self.stopped('unsupported', 'annotated')
        self.assertEqual(error.blocked['blocked_files'],
                         {'incomplete': 1, 'no_image': 1, 'unreadable': 1, 'identifiers': 1, 'transfer_syntax': 1})
        self.assertEqual(error.blocked['can_leave_out'], {'unsupported': 0, 'annotated': 0, 'patients': ['60001'], 'patients_left': 0})

    def test_a_folder_that_loses_every_file_counts_as_left_out(self):
        self.put('60002/PET/IM0001.dcm', Modality='PT')
        self.put('60002/Capture/IM0001.dcm', fault='overlay')
        files, left = self.scan('unsupported', 'annotated')
        self.assertEqual(files, ['60001/T2/IM0001.dcm'])
        self.assertEqual((left.folders, left.files, dict(left.unsupported_types), left.annotated),
                         ({'60002': 2}, 7, {'PT': 3, 'SR': 1}, 3))


class PatientTests(LeaveOutCase):
    def test_a_patient_folder_goes_with_all_its_files_whatever_is_wrong_with_them(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60002/T2/IM0001.dcm')
        for fault in ('incomplete', 'cut_before_name', 'no_image', 'identifiers', 'transfer_syntax', 'burned_in', 'overlay'):
            self.put(f'60002/{fault}/IM0001.dcm', fault=fault)
        self.put('60002/PET/IM0001.dcm', Modality='PT')
        self.junk('60002/IM0002.dcm')
        self.junk('60002/notes.txt')
        (self.source / '60003').mkdir()
        self.assertEqual(self.stopped().blocked['can_leave_out'],
                         {'unsupported': 1, 'annotated': 2, 'patients': ['60002', '60003'], 'patients_left': 1})
        files, left = self.scan(patients=['60002', '60003'])
        self.assertEqual(files, ['60001/T2/IM0001.dcm'])
        self.assertEqual(left.fields(folders=True), {
            'patient_folders': 2, 'files': 10, 'unsupported_types': {}, 'annotated': 0, 'raw_data': 0, 'sidecars': 0,
            'patients': [{'id': '60002', 'files': 10}, {'id': '60003', 'files': 0}]})

    def test_a_folder_that_is_not_in_the_batch_is_an_error_before_anything_is_read(self):
        self.put('60001/T2/IM0001.dcm')
        with patch.object(engine, 'stable_read', side_effect=AssertionError('a file was read')):
            self.assertEqual(str(self.stopped(patients=['60001', '60009'])),
                             'Patient folder 60009 cannot be left out, because it is not in the batch folder. Check the number and retry.')
            self.assertEqual(str(self.stopped(patients=['100000', '60009'])),
                             'Patient folders 60009 and 100000 cannot be left out, because they are not in the batch folder. '
                             'Check the numbers and retry.')
        for name in ('', '..', '60001/T2', 'Smith', '٣', '1' * 65):
            with self.subTest(name=name), self.assertRaises(engine.BatchError) as caught:
                engine.LeaveOut(patients=[name])
            self.assertEqual(str(caught.exception), 'Name the patient folders to leave out by their numbers.')

    def test_leaving_out_everything_is_an_error(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60002/PET/IM0001.dcm', Modality='PT')
        error = self.stopped('unsupported', patients=['60001'])
        self.assertEqual(str(error), 'Nothing is left to process, because every DICOM file of the batch would be left out. '
                                     'Leave out less and retry.')
        self.assertIsNone(error.blocked)

    def test_nothing_is_offered_if_no_file_could_be_processed(self):
        self.put('60001/PET/IM0001.dcm', Modality='PT')
        self.assertNotIn('can_leave_out', self.stopped().blocked)

    def test_links_and_unreadable_folders_stop_the_batch_in_left_out_folders_too(self):
        self.put('60001/T2/IM0001.dcm')
        self.put('60002/T2/IM0001.dcm')
        link = self.source / '60002' / 'T2' / 'IM0002.dcm'
        link.symlink_to(self.source / '60001/T2/IM0001.dcm')
        self.assertIn('Symbolic links', str(self.stopped(patients=['60002'])))
        link.unlink()
        folder = self.source / '60002' / 'T2'
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o700)
        if not os.access(folder, os.R_OK):      # not when run by root
            self.assertIn('cannot be listed', str(self.stopped(patients=['60002'])))


class FolderCheckTests(LeaveOutCase):
    """What is left out still takes part in the checks between patient folders."""
    FRAMES = 'Patient folders {} contain files with the same patient frame of reference.'

    def setUp(self):
        super().setUp()
        self.first = self.put('60001/T2/IM0001.dcm')
        self.put('60001/T2/IM0002.dcm', study=self.first.StudyInstanceUID, SeriesInstanceUID=self.first.SeriesInstanceUID)
        self.second = self.put('60002/T2/IM0001.dcm', name=OTHER)

    def test_one_study_in_two_folders(self):
        self.put('60002/SR/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID, Modality='SR', SeriesNumber=5)
        error = self.stopped('unsupported')
        self.assertTrue(str(error).startswith('Patient folders 60001 and 60002 contain images from the same study.'))
        self.assertIn('60002/SR (1 file, SR series 5', str(error))
        self.assertEqual(self.offer(error), (['60001', '60002'], 0))

    def test_padding_does_not_hide_that_a_study_or_image_is_in_two_folders(self):
        path = self.source / '60002/T1/IM0001.dcm'
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID)
        pad(path, 'StudyInstanceUID')
        self.assertIn('Patient folders 60001 and 60002 contain images from the same study.', str(self.stopped()))
        self.put('60002/T1/IM0001.dcm', name=OTHER, SOPInstanceUID=self.first.SOPInstanceUID)
        pad(path, 'SOPInstanceUID')
        self.assertIn('Patient folders 60001 and 60002 contain', str(self.stopped()))

    def test_one_patient_id_in_two_folders_even_if_one_is_left_out(self):
        self.put('60003/T2/IM0001.dcm', PatientID='760001')
        for patients in ([], ['60003'], ['60001'], ['60001', '60002']):
            with self.subTest(patients=patients):
                self.assertTrue(str(self.stopped(patients=patients)).startswith(
                    'Patient folders 60001 and 60003 contain images with the same source patient ID.'))

    def test_another_patient_id_in_the_same_folder(self):
        self.put('60001/PET/IM0001.dcm', Modality='PT', PatientID='5550123')
        error = self.stopped('unsupported')
        self.assertIn('Patient folder 60001 contains images with 2 different source patient IDs', str(error))

    def test_a_name_spelled_in_another_way_is_no_conflict_under_the_same_id_but_is_hidden(self):
        self.put('60001/SR/IM0001.dcm', name='VELLACOTT-PASCOE^HORATIO', Modality='SR')
        self.put('60001/T1/IM0001.dcm', SeriesDescription='T1 Pascoe axial')
        self.run_batch('unsupported')
        self.assertIn('T1 X axial', [pydicom.dcmread(path).SeriesDescription for path in self.output.rglob('*.dcm')])

    def test_a_name_counts_if_an_id_is_missing(self):
        self.put('60001/SR/IM0001.dcm', name=OTHER, Modality='SR', PatientID='')
        self.assertIn('Patient folder 60001 contains images with 2 different source patient names', str(self.stopped('unsupported')))

    def test_copies_matter_only_if_one_is_written_or_they_are_in_two_folders(self):
        sop = uid()
        self.put('60001/SR/IM0001.dcm', Modality='SR', SOPInstanceUID=sop)
        self.put('60001/SR/IM0002.dcm', Modality='SR', SOPInstanceUID=sop)
        self.assertEqual(self.scan('unsupported')[1].files, 2)
        for folder in ('Capture', 'Zoom'):          # read before and after the image that is written
            with self.subTest(folder=folder):
                self.put(f'60001/{folder}/IM0001.dcm', fault='overlay', SOPInstanceUID=self.first.SOPInstanceUID)
                self.assertIn('Patient folder 60001 contains two files with the same instance UID', str(self.stopped('unsupported', 'annotated')))
                (self.source / f'60001/{folder}/IM0001.dcm').unlink()
        self.put('60002/SR/IM0001.dcm', name=OTHER, Modality='SR', SOPInstanceUID=sop)
        self.assertIn('Patient folders 60001 and 60002 contain', str(self.stopped('unsupported')))

    def test_a_shared_frame_of_reference(self):
        self.put('60002/REG/IM0001.dcm', name=OTHER, Modality='REG', FrameOfReferenceUID=self.first.FrameOfReferenceUID)
        for choice in (dict(kinds=['unsupported']), dict(patients=['60002'])):
            with self.subTest(choice):
                message = str(self.stopped(*choice.get('kinds', ()), patients=choice.get('patients', ())))
                self.assertTrue(message.startswith(self.FRAMES.format('60001 and 60002')), message)
                self.assertIn('60002/REG (1 file, REG series', message)

    def test_a_damaged_file_counts_as_far_as_it_was_read(self):
        study = self.first.StudyInstanceUID
        self.put('60003/T2/IM0001.dcm', fault='incomplete', study=study)
        self.assertTrue(str(self.stopped(patients=['60003'])).startswith('Patient folders 60001 and 60003 contain images from the same study.'))
        # An ID that was cut short is not taken for the one of another patient. There is no study UID in what is left.
        self.put('60003/T2/IM0001.dcm', PatientID='7600019')
        path = self.source / '60003/T2/IM0001.dcm'
        path.write_bytes(path.read_bytes().partition(b'7600019')[0] + b'760001')
        self.assertEqual(pydicom.dcmread(path).PatientID, '760001')
        self.assertEqual(self.scan(patients=['60003'])[1].folders, {'60003': 1})
        # Nothing can be read, so nothing can be compared.
        (self.source / '60003/T2/IM0001.dcm').write_bytes(b'\0' * 128 + b'DICM' + b'broken')
        self.assertEqual(self.scan(patients=['60003'])[1].folders, {'60003': 1})

    def test_frames_of_a_damaged_file_count_at_every_level_and_beyond_a_damaged_value(self):
        item = Dataset()
        item.FrameOfReferenceUID = self.first.FrameOfReferenceUID
        self.put('60003/T2/IM0001.dcm', fault='incomplete', ReferencedFrameOfReferenceSequence=Sequence([item]))
        self.assertIn(self.FRAMES.format('60001 and 60003'), str(self.stopped(patients=['60003'])))
        self.put('60003/T2/IM0001.dcm', fault='incomplete', AcquisitionMatrix=[1, 2, 3, 4], FrameOfReferenceUID=self.first.FrameOfReferenceUID)
        path = self.source / '60003/T2/IM0001.dcm'
        before, matrix, after = path.read_bytes().partition(b'US\x08\x00\x01\x00\x02\x00\x03\x00\x04\x00')
        path.write_bytes(before + matrix[:2] + b'\x07\x00' + matrix[4:-1] + after)      # not a whole number of values
        self.assertRaises(pydicom.errors.BytesLengthException, getattr, pydicom.dcmread(path), 'AcquisitionMatrix')
        self.assertIn(self.FRAMES.format('60001 and 60003'), str(self.stopped(patients=['60003'])))

    def test_uids_that_are_no_uids_do_not_link_folders(self):
        for folder in ('60003', '60004'):
            self.put(f'{folder}/T2/IM0001.dcm', PatientName='', PatientID='', FrameOfReferenceUID=uid(),
                     StudyInstanceUID='UNKNOWN', SeriesInstanceUID='UNKNOWN', SOPInstanceUID='UNKNOWN')
        self.assertEqual(self.scan(patients=['60003', '60004'])[1].files, 2)

    def test_a_conflict_message_shows_no_name_or_typed_text_from_files_that_are_left_out(self):
        study = self.first.StudyInstanceUID
        self.put('60001/Quillfeather/IM0001.dcm', study=study)
        self.put('60003/T2/IM0001.dcm', study=study, name='QUILLFEATHER^ADA', fault='incomplete')
        self.put('60003/T2/IM0002.dcm', study=study, name='QUILLFEATHER^ADA', Modality='Dr Zyxwell', fault='identifiers')
        message = str(self.stopped(patients=['60003']))
        self.assertTrue(message.startswith('Patient folders 60001 and 60003 contain images from the same study.'))
        self.assertIn('60003/T2 (2 files', message)
        for text in ('quillfeather', 'zyxwell'):
            self.assertNotIn(text, message.casefold())

    def test_a_conflict_message_shows_no_names_that_nobody_has_read(self):
        # The file ends before the patient's name, so nothing tells what in its location or its labels is a name.
        for location, shown in {
                f'{NAME.split("^")[0].title()} Horatio/IM1.dcm': '60002/…/IM1.dcm (the 1st of 3 items there, sorted by name)',
                'Horatio.dcm': '60002/… (the 1st of 3 items there, sorted by name)',
                'IM7.dcm': '60002/IM7.dcm'}.items():
            with self.subTest(location=location):
                self.reset()
                image = self.put('60001/T2/IM1.dcm').SOPInstanceUID
                for name in ('X1', 'X2'):
                    self.put(f'60002/{name}/IM1.dcm')
                self.put('60002/' + location, fault='cut_before_name', SOPInstanceUID=image, SeriesDescription='Horatio knee', SeriesNumber='77')
                message = str(self.stopped(patients=['60002']))
                self.assertIn(f'60001/T2/IM1.dcm and {shown}', message)
                for text in ('Horatio', 'knee', '77'):
                    self.assertNotIn(text, message)
                self.assertNotIn('can be deleted', message)     # neither the intact copy nor a folder that cannot be named

    def test_labels_of_a_file_without_a_name_and_id_are_not_shown(self):
        study = self.first.StudyInstanceUID
        path = self.source / '60002/Horatio/IM1.dcm'
        self.put('60002/Horatio/IM1.dcm', study=study, fault='burned_in', SeriesDescription='Horatio knee', SeriesNumber='77')
        ds = pydicom.dcmread(path)
        del ds.PatientName, ds.PatientID
        ds.save_as(path, enforce_file_format=True)
        self.assertIn('• 60002/… (1 file, MR series; the 1st of 2 items there, sorted by name), likely misfiled', str(self.stopped('annotated')).splitlines())

    def test_a_file_that_names_its_patient_vouches_for_its_folder(self):
        image = self.put('60001/T2/IM1.dcm').SOPInstanceUID
        self.put('60002/Knee/IM1.dcm', name=OTHER)
        self.put('60002/Knee/IM2.dcm', fault='cut_before_name', SOPInstanceUID=image)
        self.assertIn('60001/T2/IM1.dcm and 60002/Knee/IM2.dcm', str(self.stopped(patients=['60002'])))

    def test_a_file_that_cannot_be_processed_is_moved_out_and_never_called_a_copy(self):
        for fault, choice in (('incomplete', dict(patients=['60001'])), ('burned_in', dict(patients=['60001'])), ('burned_in', dict(kinds=['annotated']))):
            for damaged, intact in (('60001/A', '60001/B'), ('60001/B', '60001/A'), ('60001/A', '60002/A'), ('60001/A', '60000/A')):
                if intact.startswith('60001') and 'patients' in choice:
                    continue        # copies in one folder that is left out do no harm
                with self.subTest(fault=fault, choice=choice, damaged=damaged, intact=intact):
                    self.reset()
                    series, study = uid(), uid()
                    for number in range(2):
                        image = uid()
                        self.put(f'{damaged}/IM{number}.dcm', fault=fault, study=study, SeriesInstanceUID=uid(), SOPInstanceUID=image)
                        self.put(f'{intact}/IM{number}.dcm', study=study if intact.startswith('60001') else None, SeriesInstanceUID=series, SOPInstanceUID=image)
                    message = str(self.stopped(*choice.get('kinds', ()), patients=choice.get('patients', ())))
                    # Its content differs from the intact file, so it is not a copy of it.
                    self.assertIn('To fix: move the files that cannot be processed out of the batch. Then choose Check Again.', message)
                    self.assertNotIn('delete', message)

    def test_a_damaged_copy_is_no_reason_to_delete_the_other(self):
        for more in (True, False):      # one folder holds more of the study, or none does
            with self.subTest(more=more):
                self.reset()
                study = uid()
                for number in range(2):
                    image = uid()
                    self.put(f'60001/T2/IM{number}.dcm', fault='incomplete', study=study, SOPInstanceUID=image)
                    self.put(f'60002/T2/IM{number}.dcm', study=study, SOPInstanceUID=image)
                if more:
                    self.put('60001/T2/IM9.dcm', study=study)
                message = str(self.stopped(patients=['60001']))
                self.assertIn('contain images from the same study', message)
                self.assertNotIn('delete', message)
                self.assertNotIn('copies of', message)

    def test_a_conflict_message_counts_only_series_that_are_known(self):
        # The ID of the second folder shows that this file belongs to its patient.
        self.put('60001/T1/IM0001.dcm', PatientID='760002', SeriesInstanceUID='', fault='incomplete')
        message = str(self.stopped(patients=['60001']))
        self.assertIn('Patient folders 60001 and 60002 contain images with the same source patient ID', message)
        self.assertIn('60001/T1 (1 file)', message)

    def test_files_without_a_study_are_not_said_to_share_one(self):
        for folder in ('60003', '60004'):
            self.put(f'{folder}/T2/IM0001.dcm', StudyInstanceUID='', fault='incomplete')
        self.assertEqual(self.scan(patients=['60003', '60004'])[1].files, 2)
        self.assertEqual(self.scan(patients=['60003', '60004'])[0][0][:5], '60001')

    def test_file_problems_mention_a_conflict_of_files_that_are_left_out(self):
        self.put('60002/SR/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID, Modality='SR')
        self.put('60002/T1/IM0001.dcm', name=OTHER, fault='incomplete')
        self.assertIn('Also found: patient folders 60001 and 60002 contain images from the same study.', str(self.stopped('unsupported')))


class ConflictTests(LeaveOutCase):
    """The rest goes on only if all patient folders involved in a conflict are left out."""
    def setUp(self):
        super().setUp()
        self.first = self.put('60001/T2/IM0001.dcm')
        self.put('60002/T2/IM0001.dcm', name=OTHER)
        self.put('60003/T2/IM0001.dcm')

    def cases(self):
        """Each kind of conflict between 60001 and 60002, as the arguments of one more file in 60002."""
        first = self.first
        yield 'study', 'from the same study', dict(study=first.StudyInstanceUID)
        yield 'patient ID', 'same source patient ID', dict(PatientID=first.PatientID)
        yield 'image', 'the same instance UID but different content', dict(SOPInstanceUID=first.SOPInstanceUID)
        yield 'frame', 'same patient frame of reference', dict(FrameOfReferenceUID=first.FrameOfReferenceUID)
        yield 'series', 'files of the same series', dict(SeriesInstanceUID=first.SeriesInstanceUID)
        yield 'reference', 'refers to images in patient folder 60001', dict(ReferencedImageSequence=Sequence([reference(first.SOPInstanceUID)]))
        yield 'structure set', 'refers to images in patient folder 60001', None

    def test_every_conflict_between_two_folders_needs_both_left_out(self):
        for kind, words, values in self.cases():
            with self.subTest(kind):
                path = self.source / '60002/New/IM0001.dcm'
                if values is None:
                    self.structures('60002/New/IM0001.dcm', uid(), [self.first.SOPInstanceUID], PatientName=OTHER)
                else:
                    # A second patient ID in 60002 would be a conflict of its own.
                    for file in (path, self.source / '60002/T2/IM0001.dcm') if 'PatientID' in values else (path,):
                        self.put(file.relative_to(self.source).as_posix(), name=OTHER, **values)
                for patients, offered in ([], ['60001', '60002']), (['60001'], ['60002']), (['60002'], ['60001']), (['60001', '60003'], ['60002']):
                    error = self.stopped(patients=patients)
                    self.assertIn(words, str(error))
                    self.assertEqual(self.offer(error), (offered, 0 if '60003' in patients else 1))
                files, leave_out = self.scan(patients=['60001', '60002'])
                self.assertEqual((files, sorted(leave_out.folders)), (['60003/T2/IM0001.dcm'], ['60001', '60002']))
                path.unlink()
                self.put('60002/T2/IM0001.dcm', name=OTHER)

    def test_every_folder_offered_is_named(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID)
        for number in range(90100, 90110, 2):       # five pairs that share a patient ID
            for folder in (number, number + 1):
                self.put(f'{folder}/T2/IM0001.dcm', PatientID=f'77{number}')
        error = self.stopped()
        offered = ['60001', '60002', *map(str, range(90100, 90110))]
        self.assertEqual(self.offer(error), (offered, 1))
        self.assertTrue(str(error).endswith('5 source patient IDs shared between folders (90100 and 90101; 90102 and 90103; 90104 and 90105; '
                                            'and 2 more groups). Choose Check Again after the fix above to see the details. '
                                            'Also involved: 90106, 90107, 90108 and 90109.'), error)
        for number in range(90200, 90210):          # now ten folders share the study
            self.put(f'{number}/T2/IM0001.dcm', study=self.first.StudyInstanceUID)
        self.assertIn('Patient folders involved: ' + ', '.join([*offered, *map(str, range(90200, 90209))]) + ' and 90209.', str(self.stopped()))

    def test_every_folder_offered_is_named_beside_many_of_one_kind(self):
        for kind in ('mixed', 'copies'):
            self.reset()
            study = self.put('60001/T2/IM0001.dcm').StudyInstanceUID
            self.put('60002/T2/IM0001.dcm', study=study)
            self.put('60003/T2/IM0001.dcm')
            for number in range(90100, 90110):
                image = self.put(f'{number}/T2/IM0001.dcm')
                if kind == 'mixed':
                    self.put(f'{number}/T1/IM0001.dcm', PatientID=f'55{number}')
                else:
                    self.put(f'{number}/T1/IM0001.dcm', study=image.StudyInstanceUID, SOPInstanceUID=image.SOPInstanceUID)
            with self.subTest(kind):
                error = self.stopped()
                offered, left = self.offer(error)
                self.assertEqual((len(offered), left), (12, 1))
                self.assertEqual([folder for folder in offered if folder not in str(error)], [])
                self.assertTrue(str(error).endswith('Also involved: 90108 and 90109.'))

    def test_a_structure_set_and_frames_beside_another_conflict(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID)
        other = self.put('60005/T2/IM0001.dcm')
        self.structures('60004/RT/RS1.dcm', uid(), [other.SOPInstanceUID])
        frame = self.put('60006/T2/IM0001.dcm').FrameOfReferenceUID
        self.put('60007/T2/IM0001.dcm', FrameOfReferenceUID=frame)
        error = self.stopped()
        self.assertIn('Also found: 1 structure set referring to images in another patient folder (60004 and 60005); '
                      'a patient frame of reference shared between folders (60006 and 60007).', str(error))
        self.assertEqual(self.offer(error), (['60001', '60002', '60004', '60005', '60006', '60007'], 1))

    def test_frames_of_reference_in_several_groups(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, FrameOfReferenceUID=self.first.FrameOfReferenceUID)
        frame = self.put('60004/T2/IM0001.dcm').FrameOfReferenceUID
        self.put('60005/T2/IM0001.dcm', FrameOfReferenceUID=frame)
        error = self.stopped()
        lines = str(error).splitlines()
        self.assertEqual(lines[0], 'Patient folders 60001, 60002, 60004 and 60005 share patient frames of reference.')
        self.assertEqual((lines[1], lines[4]), ('Same frame of reference in 60001 and 60002:', 'Same frame of reference in 60004 and 60005:'))
        self.assertTrue(lines[-1].startswith('To fix: if the folders of a group are the same person'))
        self.assertEqual(self.offer(error), (['60001', '60002', '60004', '60005'], 1))

    def test_two_patients_in_one_folder(self):
        for values in (dict(PatientID='5550123'), dict(name=OTHER)):
            with self.subTest(values):
                self.put('60001/T1/IM0001.dcm', **values)
                self.assertEqual(self.offer(self.stopped()), (['60001'], 2))
                self.assertEqual(self.scan(patients=['60001'])[0], ['60002/T2/IM0001.dcm', '60003/T2/IM0001.dcm'])

    def test_a_folder_that_loses_all_files_by_type_is_not_left_out_by_choice(self):
        self.put('60004/SR/IM0001.dcm', Modality='SR', study=self.first.StudyInstanceUID)
        self.assertEqual(self.offer(self.stopped('unsupported', patients=['60001'])), (['60004'], 2))
        self.assertEqual(len(self.scan('unsupported', patients=['60001', '60004'])[0]), 2)

    def test_folders_linked_in_a_chain_and_an_independent_conflict(self):
        third = self.put('60003/T2/IM0001.dcm')
        self.put('60002/T2/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID, FrameOfReferenceUID=third.FrameOfReferenceUID)
        for folder in ('60004', '60005'):
            self.put(f'{folder}/T2/IM0001.dcm', PatientID='5550123')
        self.put('60006/T2/IM0001.dcm')
        error = self.stopped()
        self.assertEqual(self.offer(error), (['60001', '60002', '60003', '60004', '60005'], 1))
        self.assertIn('Also found: 1 source patient ID shared between folders (60004 and 60005); '
                      'a patient frame of reference shared between folders (60002 and 60003).', str(error))
        self.assertEqual(self.offer(self.stopped(patients=['60001', '60002', '60004', '60005'])), (['60003'], 1))
        self.assertEqual(self.scan(patients=['60001', '60002', '60003', '60004', '60005'])[0], ['60006/T2/IM0001.dcm'])

    def test_an_image_in_three_folders_links_all_of_them(self):
        for folder in ('60002', '60003'):
            self.put(f'{folder}/T1/IM0001.dcm', name=OTHER if folder == '60002' else NAME, SOPInstanceUID=self.first.SOPInstanceUID)
        self.put('60004/T2/IM0001.dcm')
        for pair in (['60001', '60002'], ['60001', '60003'], ['60002', '60003']):
            with self.subTest(pair):
                self.assertIn('60001', ' '.join([*pair, *self.offer(self.stopped(patients=pair))[0]]))
        self.assertEqual(self.scan(patients=['60001', '60002', '60003'])[0], ['60004/T2/IM0001.dcm'])

    def test_the_offer_covers_files_that_cannot_be_processed_and_conflicts_together(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID)
        self.put('60003/T1/IM0001.dcm', fault='incomplete')
        self.put('60004/T2/IM0001.dcm')
        self.assertEqual(self.offer(self.stopped()), (['60001', '60002', '60003'], 1))
        self.assertEqual(self.scan(patients=['60001', '60002', '60003'])[0], ['60004/T2/IM0001.dcm'])

    def test_a_message_about_files_names_every_folder_of_the_offer(self):
        # A copy inside one folder, a split study and a second patient in a folder, whose other files are in yet another one.
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID)
        self.put('60003/T1/IM0001.dcm', fault='incomplete')
        for relative, values in (('60004/T2/IM0001.dcm', {}), ('60005/T2/IM0001.dcm', dict(name=OTHER)), ('60006/T2/IM0001.dcm', {})):
            self.put(relative, **values)
        self.put('60004/T1/IM0001.dcm', PatientID='760005', name=OTHER)
        copy = self.put('60007/T2/IM0001.dcm')
        self.put('60007/T1/IM0001.dcm', SOPInstanceUID=copy.SOPInstanceUID)
        error = self.stopped()
        self.assertEqual(self.offer(error), (['60001', '60002', '60003', '60004', '60005', '60007'], 1))
        self.assertIn('\nAlso found: patient folders 60001 and 60002 contain images from the same study; 60004 holds more than one source '
                      'patient identity; 1 source patient ID shared between folders (60004 and 60005); duplicate images in 60007. '
                      'Choose Check Again', str(error))
        shutil.rmtree(self.source / '60002')
        self.assertIn('\nAlso found: patient folder 60004 contains images with 2 different source patient IDs; duplicate images in 60007; '
                      'also involved: 60005. Choose Check Again', str(self.stopped()))

    def test_the_message_says_that_one_of_the_folders_is_not_enough(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID)
        note = 'Leaving out 60001 is not enough, because the other folders may hold files of the same patients.'
        self.assertNotIn('not enough', str(self.stopped(patients=['60003'])))
        self.assertIn(note, str(self.stopped(patients=['60001'])))

    def test_a_frame_in_many_folders_fits_into_the_message(self):
        for number in range(10, 40):
            self.put(f'900{number}/T2/IM0001.dcm', FrameOfReferenceUID=self.first.FrameOfReferenceUID)
        lines = str(self.stopped()).splitlines()
        self.assertTrue(lines[0].startswith('Patient folders 60001, 90010, '), lines[0])
        self.assertRegex(lines[-4], '^• and [0-9]+ more$')
        self.assertEqual(lines[-1], 'Patient folders involved: 60001, ' + ', '.join(f'900{number}' for number in range(10, 39)) + ' and 90039.')
        self.assertEqual(len(lines), engine.MESSAGE_LINES)

    def test_a_run_leaves_nothing_of_the_folders_in_the_output(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.first.StudyInstanceUID)
        events, report = self.run_batch(patients=['60001', '60002'])
        self.assertEqual(self.published(), ['60003/Series_0001/Image_000001.dcm'])
        self.assertEqual((report['left_out']['patient_folders'], report['left_out']['files']), (2, 3))
        self.assertNotIn('60001', json.dumps(report))
        self.assertEqual([row['id'] for row in events['scan']['left_out']['patients']], ['60001', '60002'])


class ForeignImageTests(LeaveOutCase):
    """A structure set must not refer to images in another patient folder."""
    def setUp(self):
        super().setUp()
        self.own, self.other = self.put('60001/T2/IM0001.dcm'), self.put('60002/T2/IM0001.dcm', name=OTHER)
        self.put('60003/T2/IM0001.dcm')

    def test_the_message_names_the_structure_set_and_both_folders(self):
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.own.SOPInstanceUID], [self.other.SOPInstanceUID],
                        SeriesNumber=3, SeriesDescription='Plan ' + NAME.split('^')[0])
        lines = str(self.stopped()).splitlines()
        self.assertEqual(lines[0], 'A structure set in patient folder 60001 refers to images in patient folder 60002.')
        self.assertTrue(lines[1].startswith('• 60001/RT/RS1.dcm (RTSTRUCT series 3 "Plan …") refers to images in 60002/T2 (1 file, MR series'), lines[1])
        self.assertTrue(lines[1].endswith(') and to 1 image in its own folder'), lines[1])
        self.assertTrue(lines[3].startswith('To fix: ') and lines[3].endswith('Then choose Check Again.'))

    def test_images_that_are_left_out_count(self):
        capture = self.put('60002/Capture/IM0001.dcm', name=OTHER, fault='overlay')
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [capture.SOPInstanceUID])
        self.assertEqual(self.offer(self.stopped('annotated')), (['60001', '60002'], 1))
        self.assertEqual(self.offer(self.stopped(patients=['60002'])), (['60001'], 1))

    def test_images_that_are_not_in_the_batch_do_not_stop_it(self):
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.own.SOPInstanceUID, uid()])
        self.assertEqual(self.run_batch()[1]['rtstruct_image_references'], {'in_output': 1, 'not_in_output': 1, 'in_other_patient': 0})

    def test_an_image_in_both_folders_is_reported_as_a_copy_only(self):
        self.put('60001/T1/IM0001.dcm', SOPInstanceUID=self.other.SOPInstanceUID)
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.other.SOPInstanceUID])
        message = str(self.stopped())
        self.assertIn('Patient folders 60001 and 60002 contain two files with the same instance UID but different content.', message)
        self.assertNotIn('structure set', message)

    def test_copies_in_two_other_folders_are_both_involved(self):
        self.put('60003/T1/IM0001.dcm', SOPInstanceUID=self.other.SOPInstanceUID)
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.other.SOPInstanceUID])
        self.put('60004/T2/IM0001.dcm')
        error = self.stopped(patients=['60002', '60003'])
        self.assertTrue(str(error).startswith('A structure set in patient folder 60001 refers to images in patient folders 60002 and 60003.'))
        self.assertEqual(self.offer(error), (['60001'], 1))

    def test_a_damaged_structure_set_counts_as_far_as_it_was_read(self):
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.other.SOPInstanceUID])
        path = self.source / '60001/RT/RS1.dcm'
        path.write_bytes(path.read_bytes()[:-4])
        self.assertIn('A structure set in patient folder 60001 refers to images in patient folder 60002.', str(self.stopped(patients=['60001'])))

    def test_what_can_be_read_of_a_damaged_structure_set_counts(self):
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.other.SOPInstanceUID], PixelPaddingValue=77)
        path = self.source / '60001/RT/RS1.dcm'
        whole = path.read_bytes()
        element = whole.index(b'\x28\x00\x20\x01')     # (0028,0120) US: now a value of three bytes
        path.write_bytes(whole[:element + 6] + b'\x03\x00abc' + whole[element + 10:])
        self.assertIn('A structure set in patient folder 60001 refers to images in patient folder 60002.', str(self.stopped(patients=['60001'])))
        self.assertEqual(self.scan(patients=['60001', '60002'])[0], ['60003/T2/IM0001.dcm'])

    def test_the_study_or_series_of_another_patient_counts_without_any_image(self):
        self.put('60002/T2/IM0002.dcm', name=OTHER, study=self.other.StudyInstanceUID, SeriesInstanceUID=self.other.SeriesInstanceUID)
        for sequence, item in (('RTReferencedStudySequence', reference(self.other.StudyInstanceUID)), ('RTReferencedSeriesSequence', Dataset())):
            with self.subTest(sequence):
                if sequence == 'RTReferencedSeriesSequence':
                    item.SeriesInstanceUID = self.other.SeriesInstanceUID
                frame = Dataset()
                setattr(frame, sequence, Sequence([item]))
                self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.own.SOPInstanceUID],
                                ReferencedFrameOfReferenceSequence=Sequence([frame]))
                error = self.stopped()
                self.assertIn('refers to images in 60002/T2 (2 files, ', str(error))
                self.assertEqual(self.offer(error), (['60001', '60002'], 1))
                self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.other.SOPInstanceUID],
                                ReferencedFrameOfReferenceSequence=Sequence([frame]))
                self.assertIn('refers to images in 60002/T2 (1 file, ', str(self.stopped()))     # the image itself
                setattr(frame, sequence, Sequence([reference(uid())]))
                self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.own.SOPInstanceUID],
                                ReferencedFrameOfReferenceSequence=Sequence([frame]))
                self.assertEqual(len(self.scan()[0]), 5)

    def test_the_general_lists_of_referenced_files_count(self):
        def item(keyword, value):
            entry = Dataset()
            setattr(entry, keyword, value)
            return Sequence([entry])

        sop, study, series = self.other.SOPInstanceUID, self.other.StudyInstanceUID, self.other.SeriesInstanceUID
        for values in ({'ReferencedInstanceSequence': item('ReferencedSOPInstanceUID', sop)},
                       {'ReferencedSeriesSequence': item('ReferencedInstanceSequence', item('ReferencedSOPInstanceUID', sop))},
                       {'ReferencedSeriesSequence': item('SeriesInstanceUID', series)},
                       {'ReferencedStudySequence': item('ReferencedSOPInstanceUID', study)},
                       {'StudiesContainingOtherReferencedInstancesSequence': item('StudyInstanceUID', study)}):
            with self.subTest(list(values)):
                self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.own.SOPInstanceUID], **values)
                self.assertEqual(self.offer(self.stopped()), (['60001', '60002'], 1))
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.own.SOPInstanceUID],
                        ReferencedInstanceSequence=item('ReferencedSOPInstanceUID', self.own.SOPInstanceUID))
        self.assertEqual(self.run_batch()[1]['rtstruct_image_references'], {'in_output': 1, 'not_in_output': 0, 'in_other_patient': 0})

    def test_a_structure_set_can_name_its_own_study_and_series(self):
        frame, study, series = Dataset(), reference(self.own.StudyInstanceUID), Dataset()
        series.SeriesInstanceUID = self.own.SeriesInstanceUID
        study.RTReferencedSeriesSequence = Sequence([series])
        frame.RTReferencedStudySequence = Sequence([study])
        self.structures('60001/RT/RS1.dcm', self.own.StudyInstanceUID, [self.own.SOPInstanceUID], ReferencedFrameOfReferenceSequence=Sequence([frame]))
        self.assertEqual(len(self.scan()[0]), 4)

    def test_many_structure_sets_fit_into_the_message(self):
        for number in range(8):
            self.structures(f'60001/RT/RS{number}.dcm', self.own.StudyInstanceUID, [self.other.SOPInstanceUID])
        lines = str(self.stopped()).splitlines()
        self.assertEqual(lines[0], '8 structure sets in patient folder 60001 refer to images in patient folder 60002.')
        self.assertEqual((lines[4], len(lines)), ('• and 5 more in 60001', 7))
        for number in range(10, 30):
            self.put(f'900{number}/T2/IM0001.dcm')
            self.structures(f'900{number}/RT/RS1.dcm', uid(), [self.other.SOPInstanceUID])
        lines = str(self.stopped()).splitlines()
        self.assertTrue(lines[0].startswith('28 structure sets refer to images in another patient folder: 60001, 60002, 90010, '), lines[0])
        self.assertTrue(lines[-4].startswith('• and 16 more groups: 60002 and 90014; '), lines)
        self.assertLessEqual(len(lines), engine.MESSAGE_LINES)

    def test_one_group_too_many_is_one_group(self):
        for number in range(3):
            other = self.put(f'9{number}102/T2/IM0001.dcm')
            for file in range(5):
                self.structures(f'9{number}101/RT/RS{file}.dcm', uid(), [other.SOPInstanceUID])
        frame = self.put('93101/T2/IM0001.dcm').FrameOfReferenceUID      # its line leaves room for two groups
        self.put('93102/T2/IM0001.dcm', FrameOfReferenceUID=frame)
        self.assertIn('\n• and 1 more group: 92101 and 92102\n', str(self.stopped()))


class SuggestedFixTests(LeaveOutCase):
    """The three reports on links between patients suggest a fix if, and only if, it lets the batch go on."""
    def works(self, *moves):
        """True if the batch goes on after these files or folders were moved; they are put back."""
        for old, new in moves:
            (self.source / new).parent.mkdir(exist_ok=True)
            (self.source / old).rename(self.source / new)
        emptied = [folder for folder in self.source.iterdir() if not any(path.is_file() for path in folder.rglob('*'))]
        for folder in emptied:
            folder.rename(self.root / folder.name)
        try:
            self.scan()
        except engine.BatchError:
            return False
        finally:
            for folder in emptied:
                (self.root / folder.name).rename(folder)
            for old, new in moves:
                (self.source / new).rename(self.source / old)
        return True

    def details(self):
        """(PatientID, PatientName) of the files in 60001, of the file in question and of those in 60002."""
        for first in ('', '111'):
            for file in ('', '111', '222'):
                for second in ('', '222'):
                    for name in (NAME, OTHER):
                        for own in (NAME, OTHER):
                            yield (first, NAME), (file, own), (second, name)

    def check(self, headline, fixes, apart):
        """Compare what the message suggests with what works. Returns the suggestions, or None if another problem comes first.

        fixes: [(words of the suggestion, what to move)]; apart: what to move to take the files out of the batch.
        """
        message = str(self.stopped())
        if not message.startswith(headline):
            return None
        fix = next(line for line in message.splitlines() if line.startswith('To fix: '))
        suggested = tuple(words in fix for words, _ in fixes)
        self.assertEqual(suggested, tuple(self.works(*moves) for _, moves in fixes), message)
        self.assertEqual('cannot be combined' in fix, not any(suggested))
        self.assertTrue(self.works(*apart))
        return suggested

    def test_structure_sets(self):
        found = set()
        for (first, a), (number, b), (second, c) in self.details():
            for shared in (None, 'study', 'frame', 'image'):     # what it has in common with the other file in its folder
                self.reset()
                own = self.put('60001/T2/IM0001.dcm', name=a, PatientID=first)
                other = self.put('60002/T2/IM0001.dcm', name=c, PatientID=second)
                self.put('60003/T2/IM0001.dcm')
                (self.root / 'aside').mkdir(exist_ok=True)
                loose = {} if shared == 'frame' else dict(FrameOfReferenceUID=uid(), StructureSetROISequence=Sequence([]))
                self.structures('60001/RT/RS1.dcm', own.StudyInstanceUID if shared == 'study' else uid(),
                                [other.SOPInstanceUID] + [own.SOPInstanceUID] * (shared == 'image'), PatientID=number, PatientName=b, **loose)
                with self.subTest(first=(first, a), file=(number, b), second=(second, c), shared=shared):
                    found.add(self.check('A structure set in patient folder 60001', [
                        ('move it there', [('60001/RT', '60002/RT')]),
                        ('the images belong to the patient in 60001', [('60002/T2', '60001/T2 of 60002')]),
                        ('combine the folders', [('60001/T2', '60002/T2 of 60001'), ('60001/RT', '60002/RT')])], [('60001/RT', '../aside/RT')]))
        self.assertEqual({suggested and suggested[::2] for suggested in found}, {None, (False, False), (False, True), (True, False), (True, True)})

    def test_images_without_a_patient_id_beside_images_of_another_patient(self):
        own = self.put('60001/T2/IM0001.dcm')
        self.put('60002/T2/IM0001.dcm')
        loose = self.put('60002/X/IM0002.dcm', study=uid(), PatientID='', FrameOfReferenceUID=uid())
        self.put('60003/T2/IM0001.dcm')
        (self.root / 'aside').mkdir()
        self.structures('60001/RT/RS1.dcm', own.StudyInstanceUID, [own.SOPInstanceUID, loose.SOPInstanceUID], PatientID=own.PatientID)
        self.assertEqual(self.check('A structure set in patient folder 60001', [
            ('move it there', [('60001/RT', '60002/RT')]),
            ('the images belong to the patient in 60001', [('60002/X', '60001/X')]),
            ('combine the folders', [('60002/T2', '60001/T22'), ('60002/X', '60001/X')])], [('60001/RT', '../aside/RT')]), (False, True, False))

    def test_images_that_refer_to_images(self):
        """An image that shares the study, series or frame of its folder, or is referred to from there, cannot simply be moved."""
        found = set()
        for (first, a), (number, b), (second, c) in self.details():
            for shared in (None, 'StudyInstanceUID', 'SeriesInstanceUID', 'FrameOfReferenceUID', 'reference'):
                self.reset()
                sop = uid()
                own = self.put('60001/T2/IM0001.dcm', name=a, PatientID=first,
                               **(dict(ReferencedImageSequence=Sequence([reference(sop)])) if shared == 'reference' else {}))
                other = self.put('60002/T2/IM0001.dcm', name=c, PatientID=second)
                self.put('60003/T2/IM0001.dcm')
                (self.root / 'aside').mkdir(exist_ok=True)
                self.put('60001/T1/IM0001.dcm', name=b, PatientID=number, SOPInstanceUID=sop,
                         SourceImageSequence=Sequence([reference(other.SOPInstanceUID)]),
                         **{'FrameOfReferenceUID': uid(), **({shared: own[shared].value} if shared and shared != 'reference' else {})})
                with self.subTest(first=(first, a), file=(number, b), second=(second, c), shared=shared):
                    found.add(self.check('An image in patient folder 60001', [
                        ('the image listed in 60001 belongs to the patient in 60002, move it there', [('60001/T1', '60002/T1')]),
                        ('the images listed in 60002 belong to the patient in 60001, move them there', [('60002/T2', '60001/T2 of 60002')]),
                        ('combine the folders', [('60001/T2', '60002/T2 of 60001'), ('60001/T1', '60002/T1')])],
                        [('60001', '../aside/60001')]))
        self.assertEqual({suggested and suggested[::2] for suggested in found}, {None, (False, False), (False, True), (True, False), (True, True)})

    def test_series(self):
        found = set()
        for (first, a), (number, b), (second, c) in self.details():
            for shared in (False, True):
                self.reset()
                own = self.put('60001/T2/IM0001.dcm', name=a, PatientID=first)
                other = self.put('60002/T2/IM0001.dcm', name=c, PatientID=second)
                self.put('60003/T2/IM0001.dcm')
                (self.root / 'aside').mkdir(exist_ok=True)
                self.put('60001/T1/IM0001.dcm', name=b, PatientID=number, study=own.StudyInstanceUID if shared else uid(),
                         SeriesInstanceUID=other.SeriesInstanceUID, FrameOfReferenceUID=uid())
                with self.subTest(first=(first, a), file=(number, b), second=(second, c), shared=shared):
                    found.add(self.check('Patient folders 60001 and 60002 contain files of the same series', [
                        ('the files listed in 60001 belong to the patient in 60002', [('60001/T1', '60002/T1')]),
                        ('the files listed in 60002 belong to the patient in 60001', [('60002/T2', '60001/T2 of 60002')]),
                        ('combine the folders', [('60001/T2', '60002/T2 of 60001'), ('60001/T1', '60002/T1')])], [('60001', '../aside/60001')]))
        self.assertLessEqual({None, (False, False), (False, True), (True, True)}, {suggested and suggested[::2] for suggested in found})

    def test_frames_of_reference(self):
        found = set()
        for (first, a), (number, b), (second, c) in self.details():
            for shared in (False, True):
                self.reset()
                own = self.put('60001/T2/IM0001.dcm', name=a, PatientID=first)
                other = self.put('60002/T2/IM0001.dcm', name=c, PatientID=second)
                self.put('60003/T2/IM0001.dcm')
                (self.root / 'aside').mkdir(exist_ok=True)
                self.put('60001/T1/IM0001.dcm', name=b, PatientID=number, study=own.StudyInstanceUID if shared else uid(),
                         FrameOfReferenceUID=other.FrameOfReferenceUID)
                with self.subTest(first=(first, a), file=(number, b), second=(second, c), shared=shared):
                    found.add(self.check('Patient folders 60001 and 60002 contain files with the same patient frame', [
                        ('the files listed in 60001 belong to the patient in 60002', [('60001/T1', '60002/T1')]),
                        ('the files listed in 60002 belong to the patient in 60001', [('60002/T2', '60001/T2 of 60002')]),
                        ('combine the folders', [('60001/T2', '60002/T2 of 60001'), ('60001/T1', '60002/T1')])], [('60001', '../aside/60001')]))
        self.assertLessEqual({None, (False, False), (False, True), (True, True)}, {suggested and suggested[::2] for suggested in found})

    def test_a_frame_of_reference_in_three_folders(self):
        """Files without a patient ID in two folders belong to the patient in the third."""
        own = self.put('60001/T2/IM0001.dcm')
        for folder in ('60002', '60003'):
            self.put(f'{folder}/T2/IM0001.dcm')
            self.put(f'{folder}/X/IM0002.dcm', PatientID='', FrameOfReferenceUID=own.FrameOfReferenceUID)
        self.put('60004/T2/IM0001.dcm')
        (self.root / 'aside').mkdir()
        moves = [('60002/X', '60001/X2'), ('60003/X', '60001/X3')]
        self.assertEqual(self.check('Patient folders 60001, 60002 and 60003 contain files with the same patient frame', [
            ('the files listed in 60002 and 60003 belong to the patient in 60001, move them there.', moves),
            ('combine the folders', [('60002/T2', '60001/T22'), ('60003/T2', '60001/T23'), *moves])],
            [('60001', '../aside/60001'), ('60002', '../aside/60002')]), (True, False))


class OutputTests(LeaveOutCase):
    def setUp(self):
        super().setUp()
        self.put('60001/T2/IM0001.dcm')
        self.put('60001/PET/IM0001.dcm', Modality='PT')
        self.put('60002/T2/IM0001.dcm')
        self.put('60003/T2/IM0001.dcm')

    def test_events_and_report_say_what_was_left_out(self):
        events, report = self.run_batch('unsupported', patients=['60003'])
        counts = {'patient_folders': 1, 'files': 2, 'unsupported_types': {'PT': 1}, 'annotated': 0, 'raw_data': 0, 'sidecars': 0}
        self.assertEqual(events['scan']['left_out'], {**counts, 'patients': [{'id': '60003', 'files': 1}]})
        self.assertEqual(events['complete']['left_out'], counts)
        self.assertEqual(report['left_out'], counts)
        self.assertNotIn('60003', json.dumps(report))
        self.assertEqual([row['id'] for row in report['patients']], ['60001', '60002'])
        self.assertEqual((events['complete']['processed'], events['complete']['patients'], report['total_files']), (2, 2, 2))
        self.assertEqual(self.published(), ['60001/Series_0001/Image_000001.dcm', '60002/Series_0001/Image_000001.dcm'])

    def test_counts_are_given_even_if_nothing_was_left_out_and_never_without_an_option(self):
        shutil.rmtree(self.source / '60001/PET')
        events, report = self.run_batch('annotated')
        nothing = {'patient_folders': 0, 'files': 0, 'unsupported_types': {}, 'annotated': 0, 'raw_data': 0, 'sidecars': 0}
        self.assertEqual((events['complete']['left_out'], report['left_out']), (nothing, nothing))
        shutil.rmtree(self.output)
        events, report = self.run_batch()
        for fields in (events['scan'], events['complete'], report):
            self.assertNotIn('left_out', fields)

    def test_the_disk_estimate_covers_only_what_is_written(self):
        with patch.object(engine, 'check_disk_space', side_effect=engine.BatchError('stop here')) as check, self.assertRaises(engine.BatchError):
            self.run_batch('unsupported', patients=['60003'])
        self.assertEqual([record.path.relative_to(self.source).as_posix() for record in check.call_args.args[0]],
                         ['60001/T2/IM0001.dcm', '60002/T2/IM0001.dcm'])

    def test_sidecars_of_left_out_folders_are_not_read_and_those_of_other_types_can_go(self):
        for relative, text in (('60001/T2/a.json', '{"EchoTime": 0.003, "Modality": "MR"}'), ('60001/PET/a.json', '{"Modality": "PT"}'),
                               ('60002/T2/a.json', '{"EchoTime": 0.003}'), ('60003/T2/a.json', '{ not JSON'), ('60003/T2/b.json', '{}')):
            (self.source / relative).write_text(text)
        self.junk('60003/T2/notes.txt')
        with self.assertRaises(engine.BatchError):
            self.run_batch(patients=['60003'], clean_json_sidecars=True)
        self.assertFalse(self.output.exists())
        events, report = self.run_batch('unsupported', patients=['60003'], clean_json_sidecars=True)
        self.assertEqual(report['left_out'], {
            'patient_folders': 1, 'files': 2, 'unsupported_types': {'PT': 1}, 'annotated': 0, 'raw_data': 0, 'sidecars': 3})
        self.assertEqual((events['scan']['sidecar_files'], events['scan']['excluded_files'], events['complete']['sidecar_files']), (2, 1, 2))
        self.assertEqual(sorted(path.relative_to(self.output).as_posix() for path in self.output.rglob('*.json')),
                         ['60001/Sidecars/Sidecar_000001.json', '60002/Sidecars/Sidecar_000001.json', 'anonymization-report.json'])

    def test_sidecars_of_other_types_are_left_out_with_and_without_the_choice(self):
        shutil.rmtree(self.source / '60001/PET')
        (self.source / '60001/T2/a.json').write_text('{"Modality": "PT"}')
        self.assertEqual(self.run_batch('annotated', patients=['60003'], clean_json_sidecars=True)[1]['left_out']['sidecars'], 1)
        shutil.rmtree(self.output)
        self.assertEqual(self.run_batch('unsupported', clean_json_sidecars=True)[1]['left_out']['sidecars'], 1)

    def test_command_line(self):
        def cli(*arguments):
            result = subprocess.run([sys.executable, '-B', str(ENGINE), *map(str, arguments)], capture_output=True, text=True, check=False,
                                    timeout=scaled(30))
            return result, [json.loads(line) for line in result.stdout.splitlines()]
        choices = ('--leave-out', 'unsupported', '--leave-out', 'annotated', '--leave-out-patient', '60002', '--leave-out-patient', '60003')
        result, events = cli('--source', self.source, '--scan', *choices)
        self.assertEqual((result.returncode, events[-1]['event']), (0, 'scan'))
        self.assertEqual(events[-1]['left_out']['patients'], [{'id': '60002', 'files': 1}, {'id': '60003', 'files': 1}])
        journal = self.root / 'journal' / 'operation.json'
        journal.parent.mkdir()
        result, events = cli('--source', self.source, '--destination', self.output, '--journal', journal, *choices, '--list-labels')
        self.assertEqual((result.returncode, [event['event'] for event in events[-2:]]), (0, ['kept_labels', 'complete']))
        self.assertEqual(events[-1]['left_out']['files'], 3)
        self.assertEqual(self.published(), ['60001/Series_0001/Image_000001.dcm'])
        for unusable in (('--source', self.source, '--scan', '--list-labels'), ('--verify-output', self.output, '--leave-out', 'annotated'),
                         ('--verify-output', self.output, '--leave-out-patient', '60001'),
                         ('--source', self.source, '--scan', '--leave-out', 'damaged')):
            with self.subTest(arguments=unusable):
                self.assertEqual(cli(*unusable)[0].returncode, 2)
        result, events = cli('--source', self.source, '--scan', '--leave-out-patient', 'x')
        self.assertEqual((result.returncode, events[-1]['message']), (1, 'Name the patient folders to leave out by their numbers.'))


class ReferenceTests(LeaveOutCase):
    """A structure set can refer to images that are not in the output. The report says to how many."""
    def setUp(self):
        super().setUp()
        self.image = self.put('60001/T2/IM0001.dcm')
        self.study = self.image.StudyInstanceUID
        self.capture = self.put('60001/Capture/IM0001.dcm', fault='overlay', study=self.study)

    def verify(self, **options):
        events = []
        result = verify_output.verify(self.output, engine, progress=lambda event, **values: events.append((event, values)), **options)
        return result, events

    def assert_not_accounted_for(self):
        with self.assertRaises(engine.BatchError) as caught:
            self.verify()
        self.assertEqual(str(caught.exception), verify_output.E_CLOSURE)

    def edit_report(self, **changes):
        path = self.output / 'anonymization-report.json'
        report = json.loads(path.read_text())
        for key, value in changes.items():
            if value is None:
                del report[key]
            else:
                report[key] = value
        path.write_text(json.dumps(report))

    def test_different_images_are_counted_for_each_structure_set(self):
        # The same image named twice in one structure set counts once, in two structure sets twice.
        self.structures('60001/RS1.dcm', self.study, [self.image.SOPInstanceUID, uid()], [self.image.SOPInstanceUID, self.capture.SOPInstanceUID])
        self.structures('60001/RS2.dcm', self.study, [self.image.SOPInstanceUID])
        events, report = self.run_batch('annotated')
        counts = {'in_output': 2, 'not_in_output': 2, 'in_other_patient': 0}
        self.assertEqual((report['rtstruct_image_references'], events['complete']['rtstruct_image_references']), (counts, counts))
        result, _ = self.verify()
        self.assertEqual((result['rtstruct_files'], result['rtstruct_references_resolved'], result['rtstruct_references_missing']), (2, 2, 2))
        for wrong in ({**counts, 'not_in_output': 1}, {**counts, 'not_in_output': 3}, {**counts, 'in_output': 1}, None):
            with self.subTest(report=wrong):
                self.edit_report(rtstruct_image_references=wrong)
                self.assert_not_accounted_for()

    def test_a_reference_changed_after_the_run_is_noticed(self):
        self.structures('60001/RS1.dcm', self.study, [self.image.SOPInstanceUID, self.capture.SOPInstanceUID])
        self.run_batch('annotated')
        path = next(path for path in self.output.rglob('*.dcm') if pydicom.dcmread(path).Modality == 'RTSTRUCT')
        ds = pydicom.dcmread(path)
        image = next(item for item in ds.ReferencedImageSequence if item.ReferencedSOPInstanceUID in
                     {pydicom.dcmread(other).SOPInstanceUID for other in self.output.rglob('*.dcm')})
        image.ReferencedSOPInstanceUID = uid()
        ds.save_as(path, enforce_file_format=True)
        self.assert_not_accounted_for()

    def test_a_link_that_the_scan_missed_would_not_show_in_the_output(self):
        # The scan stops the batch, so its check is switched off here. The new UIDs of the two folders differ.
        other = self.put('60002/T2/IM0001.dcm')
        self.structures('60001/RS1.dcm', self.study, [self.image.SOPInstanceUID, other.SOPInstanceUID])
        with patch.object(engine.FolderConflicts, 'foreign', return_value=[]):
            _, report = self.run_batch('annotated')
        self.assertEqual(report['rtstruct_image_references'], {'in_output': 1, 'not_in_output': 1, 'in_other_patient': 0})
        self.verify()

    def test_references_in_removed_sequences_do_not_count(self):
        private = Dataset()
        private.ReferencedImageSequence = Sequence([reference(uid())])
        path = self.source / '60001/RS1.dcm'
        ds = self.structures('60001/RS1.dcm', self.study, [self.image.SOPInstanceUID])
        ds.private_block(0x0011, 'PRIVATE', create=True).add_new(1, 'SQ', Sequence([private]))
        ds.save_as(path, enforce_file_format=True)
        self.assertEqual(len(engine.image_references(pydicom.dcmread(path))), 2)
        _, report = self.run_batch('annotated')
        self.assertEqual(report['rtstruct_image_references'], {'in_output': 1, 'not_in_output': 0, 'in_other_patient': 0})

    def test_an_image_with_a_padded_uid_is_found(self):
        self.structures('60001/RS1.dcm', self.study, [self.image.SOPInstanceUID])
        pad(self.source / '60001/T2/IM0001.dcm', 'SOPInstanceUID')
        _, report = self.run_batch('annotated')
        self.assertEqual(report['rtstruct_image_references'], {'in_output': 1, 'not_in_output': 0, 'in_other_patient': 0})
        self.verify()

    def test_references_in_uids_declared_as_free_text_do_not_count(self):
        ds = self.structures('60001/RS1.dcm', self.study, [self.image.SOPInstanceUID, uid()])
        ds.ReferencedImageSequence[1].add(DataElement(0x00081155, 'LT', uid()))
        ds.save_as(self.source / '60001/RS1.dcm', enforce_file_format=True)
        _, report = self.run_batch('annotated')
        self.assertEqual(report['rtstruct_image_references'], {'in_output': 1, 'not_in_output': 0, 'in_other_patient': 0})
        self.verify()

    def test_a_lost_reference_stops_the_batch(self):
        self.structures('60001/RS1.dcm', self.study, [self.image.SOPInstanceUID])
        original = engine.hide_names

        def spoil(ds, own):
            original(ds, own)
            if ds.Modality == 'RTSTRUCT':
                ds.ReferencedImageSequence[0].ReferencedSOPInstanceUID = uid()

        with patch.object(engine, 'hide_names', spoil), self.assertRaises(engine.BatchError) as caught:
            self.run_batch('annotated')
        self.assertEqual(str(caught.exception), engine.REFERENCE_FAILURE)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), [self.source.name])


class LabelListTests(LeaveOutCase):
    def test_the_list_has_each_kept_text_with_its_files_and_patients(self):
        common = dict(ProtocolName='', SequenceName='', SeriesDescription='T2 axial')
        self.put('60001/T2/IM0001.dcm', **common)
        self.put('60001/T2/IM0002.dcm', **common)
        self.put('60001/T1/IM0001.dcm', **{**common, 'SeriesDescription': 'T1 Vellacott'}, SoftwareVersions=['VA1', 'VA2'])
        self.put('60002/T2/IM0001.dcm', **common)
        events, report = self.run_batch(list_labels=True)
        expected = {'complete': True, 'part': 1, 'parts': 1, 'labels': [
            {'attribute': 'SeriesDescription', 'text': 'T1 X', 'files': 1, 'patients': 1, 'folders': ['60001']},
            {'attribute': 'SeriesDescription', 'text': 'T2 axial', 'files': 3, 'patients': 2, 'folders': ['60001', '60002']},
            {'attribute': 'SoftwareVersions', 'text': 'VA1', 'files': 1, 'patients': 1, 'folders': ['60001']},
            {'attribute': 'SoftwareVersions', 'text': 'VA2', 'files': 1, 'patients': 1, 'folders': ['60001']}]}
        self.assertEqual(events['kept_labels'], expected)
        self.assertEqual(self.order[-2:], ['kept_labels', 'complete'])
        self.assertNotIn('axial', json.dumps(report))
        listed = []
        verify_output.verify(self.output, engine, progress=lambda event, **values: listed.append((event, values)), list_labels=True)
        self.assertEqual((dict(listed)['kept_labels'], [event for event, _ in listed][-2:]), (expected, ['kept_labels', 'verify_complete']))

    def test_a_text_that_occurs_twice_in_a_file_counts_that_file_once(self):
        code = Dataset()
        code.CodeMeaning = 'Brain'
        self.put('60001/T2/IM0001.dcm', AnatomicRegionSequence=Sequence([code]), ProcedureCodeSequence=Sequence([code]))
        events, _ = self.run_batch(list_labels=True)
        self.assertIn({'attribute': 'CodeMeaning', 'text': 'Brain', 'files': 1, 'patients': 1, 'folders': ['60001']}, events['kept_labels']['labels'])

    def test_the_list_is_given_only_on_request(self):
        self.put('60001/T2/IM0001.dcm')
        self.run_batch()
        self.assertNotIn('kept_labels', self.order)
        events = []
        verify_output.verify(self.output, engine, progress=lambda event, **_values: events.append(event))
        self.assertNotIn('kept_labels', events)

    def test_a_list_that_is_cut_says_so_and_still_counts_what_it_holds(self):
        image = Dataset()
        with patch.object(engine, 'LABELS_TOTAL', 2):
            labels = engine.KeptLabels()
            for number in (1, 2, 3, 1):
                image.SeriesDescription = f'label {number}'
                labels.add(image, '60001')
            [fields] = labels.events()
        self.assertEqual([(label['text'], label['files']) for label in fields['labels']], [('label 1', 2), ('label 2', 1)])
        self.assertIs(fields['complete'], False)

    def test_a_long_list_comes_in_parts_within_the_limits_of_one_event(self):
        image = Dataset()
        one = len(json.dumps(dict(attribute='SeriesDescription', text='label 1', files=1, patients=1, folders=['60001']))) + 2
        for limit, value in (('LABELS_LISTED', 2), ('LABELS_BYTES', 2 * one)):
            with self.subTest(limit=limit), patch.object(engine, limit, value):
                labels = engine.KeptLabels()
                for number in (1, 2, 3, 4, 5):
                    image.SeriesDescription = f'label {number}'
                    labels.add(image, '60001')
                events = labels.events()
                self.assertEqual([(event['part'], event['parts'], event['complete'], len(event['labels'])) for event in events],
                                 [(1, 3, True, 2), (2, 3, True, 2), (3, 3, True, 1)])
        self.assertEqual(engine.KeptLabels().events(), [dict(complete=True, part=1, parts=1, labels=[])])

    def test_folder_numbers_are_the_first_twenty_in_finder_order(self):
        labels, image = engine.KeptLabels(), Dataset()
        image.SeriesDescription = 'T2'
        for number in range(30, 0, -1):
            labels.add(image, str(number))
        [label] = labels.events()[0]['labels']
        self.assertEqual((label['patients'], label['folders']), (30, [str(number) for number in range(1, 21)]))

    def test_the_largest_part_fits_into_a_line_the_app_reads(self):
        labels, image = engine.KeptLabels(), Dataset()
        for number in range(engine.LABELS_LISTED + 10):
            image.SeriesDescription = f'{number:04d}' + '\U0001F600' * 60      # 12 characters each in JSON
            labels.add(image, '60001')
        events = labels.events()
        self.assertGreater(len(events), 1)
        self.assertTrue(all(len(json.dumps(event)) < engine.LABELS_BYTES + 200 for event in events))
        self.assertGreater(len(json.dumps(events[0])), engine.LABELS_BYTES * 0.95)


if __name__ == '__main__':
    unittest.main()
