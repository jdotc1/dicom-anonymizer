"""Raw data files are always left out, counted and still checked. All data is synthetic."""
import json
from pathlib import Path
import shutil
import sys
import unittest
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pydicom
from pydicom.sequence import Sequence
from pydicom.uid import RawDataStorage

from test_blocked_files import OTHER
from test_engine import engine
from test_leave_out import LeaveOutCase, reference, uid, verify_output


class RawDataCase(LeaveOutCase):
    def setUp(self):
        super().setUp()
        self.image = self.put('60001/T2/IM0001.dcm')
        self.other = self.put('60002/T2/IM0001.dcm')

    def raw(self, relative='60001/T2/RAW0001.dcm', beside=None, **values):
        """A raw data file, in the series of another file if one is given."""
        if beside is not None:
            values = {'StudyInstanceUID': beside.StudyInstanceUID, 'SeriesInstanceUID': beside.SeriesInstanceUID, **values}
        self.put(relative, fault='no_image', **values)
        path = self.source / relative
        ds = pydicom.dcmread(path)
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = RawDataStorage
        ds.add_new(0x00090010, 'LO', 'INVENTED')
        ds.add_new(0x00091001, 'OB', bytes(64))
        ds.save_as(path, enforce_file_format=True)
        return ds


class RawDataTests(RawDataCase):
    def test_raw_data_goes_without_an_option_even_from_a_series_that_is_written(self):
        self.raw(beside=self.image)
        self.raw('60001/RAW/RAW0001.dcm')
        events, report = self.run_batch()
        counts = {'patient_folders': 0, 'files': 2, 'unsupported_types': {}, 'annotated': 0, 'raw_data': 2, 'sidecars': 0}
        self.assertEqual(events['scan']['left_out'], {**counts, 'patients': []})
        self.assertEqual((events['complete']['left_out'], report['left_out']), (counts, counts))
        self.assertEqual((report['total_files'], report['excluded_files']), (2, 0))
        self.assertEqual(self.published(), ['60001/Series_0001/Image_000001.dcm', '60002/Series_0001/Image_000001.dcm'])
        verify_output.verify(self.output, engine, progress=lambda *_args, **_values: None)

    def test_a_run_without_a_leave_out_object_counts_them_too(self):
        self.raw(beside=self.image)
        events = {}
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            result = engine.run(self.source, self.output, progress=lambda event, **values: events.update({event: values}), clean_json_sidecars=True)
        self.assertEqual((result['left_out']['raw_data'], events['scan']['left_out']['raw_data']), (1, 1))

    def test_the_class_decides_whatever_the_modality(self):
        for modality in ('MR', 'PT', 'RTDOSE', ''):
            with self.subTest(modality):
                self.raw(Modality=modality)
                files, leave_out = self.scan()
                self.assertEqual((files, leave_out.raw_data, dict(leave_out.unsupported_types)),
                                 (['60001/T2/IM0001.dcm', '60002/T2/IM0001.dcm'], 1, {}))

    def test_annotations_and_overlays_in_raw_data_do_not_matter(self):
        self.raw(BurnedInAnnotation='YES')
        self.assertEqual(self.scan()[1].raw_data, 1)

    def test_a_folder_with_nothing_but_raw_data_stops_the_batch(self):
        self.raw('60003/RAW/RAW0001.dcm')
        error = self.stopped()
        self.assertEqual(str(error), 'Patient folder 60003 holds only files without an image, such as raw data, which are always left out.\n'
                         'To fix: add images or RT files to folders that have none, or move those folders out of the batch. Then choose Check Again.')
        self.assertEqual((error.blocked['blocked_files'], error.blocked['empty_folders']), ({}, 1))
        self.assertEqual(self.offer(error), (['60003'], 2))
        files, leave_out = self.scan(patients=['60003'])
        self.assertEqual((len(files), leave_out.folders, leave_out.files, leave_out.raw_data), (2, {'60003': 1}, 1, 0))

    def test_folders_without_dicom_files_are_named_apart(self):
        self.raw('60003/RAW/RAW0001.dcm')
        self.raw('60004/RAW/RAW0001.dcm')
        self.junk('60005/notes.txt')
        error = self.stopped()
        self.assertEqual(str(error).split('\n')[:2], ['• Patient folder 60005 contains no readable DICOM files.',
                                                      '• Patient folders 60003 and 60004 hold only files without an image, such as raw data, which are always left out.'])
        self.assertEqual(error.blocked['empty_folders'], 3)

    def test_a_folder_that_loses_the_rest_by_choice_counts_as_left_out(self):
        self.raw('60003/RAW/RAW0001.dcm')
        self.put('60003/PET/IM0001.dcm', Modality='PT')
        leave_out = self.scan('unsupported')[1]
        self.assertEqual((leave_out.folders, leave_out.files, leave_out.raw_data, dict(leave_out.unsupported_types)), ({'60003': 2}, 2, 1, {'PT': 1}))

    def test_damaged_raw_data_still_stops_the_batch(self):
        self.raw()
        path = self.source / '60001/T2/RAW0001.dcm'
        path.write_bytes(path.read_bytes()[:-3])
        self.assertEqual(self.stopped().blocked['blocked_files'], {'incomplete': 1})
        self.raw()
        path.write_bytes(path.read_bytes()[:-60] + bytes(60))       # an interrupted copy of full size
        self.assertEqual(self.stopped().blocked['blocked_files'], {'incomplete': 1})
        self.put('60001/T2/RAW0001.dcm', fault='transfer_syntax', SOPClassUID=RawDataStorage)
        self.assertEqual(self.stopped().blocked['blocked_files'], {'transfer_syntax': 1})


class CheckTests(RawDataCase):
    def test_raw_data_takes_part_in_the_checks_between_folders(self):
        frame = uid()
        self.put('60002/T2/IM0002.dcm', FrameOfReferenceUID=frame)
        cases = {
            'study': {'StudyInstanceUID': self.other.StudyInstanceUID},
            'series': {'SeriesInstanceUID': self.other.SeriesInstanceUID},
            'patient ID': {'PatientID': self.other.PatientID},
            'frame': {'FrameOfReferenceUID': frame},
            'reference': {'ReferencedImageSequence': Sequence([reference(self.other.SOPInstanceUID)])},
        }
        for name, values in cases.items():
            with self.subTest(name):
                self.raw(**values)
                self.assertEqual(self.offer(self.stopped())[0], ['60001', '60002'])

    def test_a_copy_matters_only_in_another_folder(self):
        self.raw()
        path = self.source / '60001/T2/RAW0001.dcm'
        shutil.copy(path, path.with_name('RAW0002.dcm'))
        self.assertEqual(self.scan()[1].raw_data, 2)
        shutil.copy(path, self.source / '60002/T2/RAW0001.dcm')
        self.assertEqual(self.offer(self.stopped())[0], ['60001', '60002'])

    def test_names_in_raw_data_are_searched_for_in_the_labels(self):
        self.put('60001/T2/IM0001.dcm', SeriesDescription='T2 Drumgoole')
        self.raw(name=OTHER)
        _events, report = self.run_batch()
        self.assertEqual(report['masked_labels'], {'SeriesDescription': 1})
        self.assertNotIn(b'drumgoole', (self.output / '60001/Series_0001/Image_000001.dcm').read_bytes().lower())
        self.assert_private(json.dumps(report))

    def test_an_output_that_holds_raw_data_is_not_verified(self):
        self.run_batch()
        path = self.output / '60001/Series_0001/Image_000001.dcm'
        ds = pydicom.dcmread(path)
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = RawDataStorage
        ds.save_as(path, enforce_file_format=True)
        with self.assertRaises(engine.BatchError) as caught:
            verify_output.verify(self.output, engine, progress=lambda *_args, **_values: None)
        self.assertEqual(str(caught.exception), verify_output.E_UNREAD)


if __name__ == '__main__':
    unittest.main()
