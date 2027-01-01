"""Source UIDs with leading zeros, the orientation type of animals and the serial number that some classes require.

All values are synthetic.
"""
import importlib.util
import unittest
from pathlib import Path

import pydicom
from pydicom.uid import (CTImageStorage, DeformableSpatialRegistrationStorage, EnhancedCTImageStorage, EnhancedMRColorImageStorage, EnhancedMRImageStorage, LegacyConvertedEnhancedCTImageStorage,
                         LegacyConvertedEnhancedMRImageStorage, MRImageStorage, MRSpectroscopyStorage)

import canary_fixtures as fx
from test_engine import engine
from test_registration import registration
from test_rt_dose_plan import RTBatch, add_grid, rt_object

ZEROS = '1.2.826.0.999.0123'
spec = importlib.util.spec_from_file_location('explain_mode', Path(__file__).resolve().parents[1] / 'engine' / 'explain_mode.py')
explain_mode = importlib.util.module_from_spec(spec)
spec.loader.exec_module(explain_mode)


def image(sop_class=MRImageStorage, name='image', **values):
    ds = add_grid(rt_object(sop_class, 'CT' if 'CT' in sop_class.name else 'MR', name), frames=1)
    for keyword, value in values.items():
        setattr(ds, keyword, value)
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    return ds


class SourceValueTests(RTBatch):
    def written(self):
        engine.run(self.batch, self.output)
        engine._verify_module().verify(self.output, engine)
        return [pydicom.dcmread(path) for path in sorted(self.output.rglob('*.dcm'))]

    def test_zeros_may_lead_the_uids_that_are_replaced(self):
        first = image(name='a', StudyInstanceUID=ZEROS + '.1', SeriesInstanceUID=ZEROS + '.2', SOPInstanceUID=ZEROS + '.3')
        second = image(name='b', StudyInstanceUID=ZEROS + '.1', SeriesInstanceUID=ZEROS + '.2',
                       SOPInstanceUID='1.2.826.0.999.123.3')         # another UID than the one with the zero
        second.ReferencedImageSequence = fx.seq(fx.ref_item(MRImageStorage, first.SOPInstanceUID))
        self.put('a', first)
        self.put('b', second)
        a, b = self.written()
        self.assertNotEqual(a.SOPInstanceUID, b.SOPInstanceUID)
        self.assertEqual(b.ReferencedImageSequence[0].ReferencedSOPInstanceUID, a.SOPInstanceUID)
        self.assertEqual(a.SeriesInstanceUID, b.SeriesInstanceUID)
        for ds in (a, b):
            for uid in (ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.SOPInstanceUID):
                self.assertTrue(engine.valid_uid(str(uid)))
                self.assertNotIn(uid, {s for source in (first, second) for s in
                                       (source.StudyInstanceUID, source.SeriesInstanceUID, source.SOPInstanceUID)})

    def test_folders_are_linked_by_such_uids(self):
        self.put('a', image(name='a', SOPInstanceUID=ZEROS))
        other = image(name='b', StudyInstanceUID='1.2.826.0.5', FrameOfReferenceUID='1.2.826.0.6')
        other.ReferencedImageSequence = fx.seq(fx.ref_item(MRImageStorage, ZEROS))
        other.PatientID, other.PatientName = 'OTHER', 'Quorven^Other'
        self.put('b', other, '00043')
        self.assertIn('refers to images in patient folder 00042', str(self.blocked()))

    def test_a_left_out_file_takes_part_with_such_a_uid(self):
        self.put('a', image(name='a', StudyInstanceUID=ZEROS))
        other = image(name='b', StudyInstanceUID=ZEROS, FrameOfReferenceUID='1.2.826.0.6', BurnedInAnnotation='YES')
        other.PatientID, other.PatientName = 'OTHER', 'Quorven^Other'
        self.put('b', other, '00043')
        self.put('c', image(name='c', StudyInstanceUID='1.2.826.0.7', FrameOfReferenceUID='1.2.826.0.8',
                            PatientID='OTHER', PatientName='Quorven^Other'), '00043')
        with self.assertRaises(engine.BatchError) as raised:
            engine.scan(self.batch, leave_out=engine.LeaveOut(['annotated']))
        self.assertIn('same study', str(raised.exception))

    def test_other_malformed_uids_and_classes_are_still_refused(self):
        for keyword, value in (('SOPInstanceUID', '1..2'), ('StudyInstanceUID', '1.2.'), ('SeriesInstanceUID', '1.2x'),
                               ('SeriesInstanceUID', '1.' + '0' * 63), ('SOPClassUID', '1.2.840.10008.5.1.4.1.1.04')):
            with self.subTest(keyword=keyword, value=value):
                self.setUp()
                self.put('a', image(**{keyword: value}))
                self.assertIn('study or series UID', str(self.blocked()))

    def test_only_the_defined_orientation_types_stay(self):
        for value, expected in (('QUADRUPED', 'QUADRUPED'), ('BIPED', 'BIPED'), ('QUORVEN', '')):
            with self.subTest(value):
                self.setUp()
                self.put('a', image(AnatomicalOrientationType=value))
                ds = self.written()[0]
                self.assertEqual(ds.AnatomicalOrientationType, expected)
        ds.AnatomicalOrientationType = 'QUORVEN'
        with self.assertRaises(engine.BatchError):
            engine.audit_dataset(ds, '00042', set())

    def test_the_serial_number_has_a_fixed_text_where_it_is_required(self):
        for sop_class in (EnhancedMRImageStorage, EnhancedMRColorImageStorage, LegacyConvertedEnhancedMRImageStorage, MRSpectroscopyStorage,
                          EnhancedCTImageStorage, LegacyConvertedEnhancedCTImageStorage, MRImageStorage, CTImageStorage):
            with self.subTest(sop_class.name):
                self.setUp()
                ds = image(sop_class, DeviceSerialNumber='QUORVEN7')
                if sop_class == MRSpectroscopyStorage:
                    del ds.PixelData
                    ds.SpectroscopyData = b'\0\0\0?' * 8
                ds.ReferencedImageSequence = fx.seq(fx.item(DeviceSerialNumber='QUORVEN8'))
                self.put('a', ds)
                output = self.written()[0]
                required = sop_class not in (MRImageStorage, CTImageStorage)
                self.assertEqual(output.DeviceSerialNumber, 'REMOVED' if required else '')
                self.assertEqual(output.ReferencedImageSequence[0].DeviceSerialNumber, '')
                actions = {row['path']: row['action'] for row in explain_mode.explain_dataset(engine, ds)[0]}
                self.assertEqual(actions['(0018,1000)'], 'replaced' if required else 'cleared')
                for wrong in ('', 'QUORVEN7') if required else ('REMOVED',):
                    output.DeviceSerialNumber = wrong
                    with self.assertRaises(engine.BatchError):
                        engine.audit_dataset(output, '00042', set())

    def test_the_document_says_that_kept_intervals_move_required_dates(self):
        self.put('a', image(EnhancedMRImageStorage, ContentDate='20200102'))
        reg = registration(DeformableSpatialRegistrationStorage)
        reg.ContentDate = '20200102'
        self.put('b', reg)
        engine.run(self.batch, self.output, keep_intervals=True)
        dates = {ds.Modality: ds.ContentDate for ds in map(pydicom.dcmread, self.output.rglob('*.dcm'))}
        self.assertNotIn(dates['MR'], ('', '20200102'))
        self.assertEqual(dates['REG'], '')      # of a registration, only the study date and time move
        page = (Path(__file__).resolve().parents[1] / 'docs' / 'DATA-HANDLING.md').read_text(encoding='utf-8')
        sentence = page.split('Dates and times that the standard requires with a value in these classes ')[1].split('\n')[0]
        self.assertIn('[keep time intervals](#keeping-time-intervals)', sentence)


if __name__ == '__main__':
    unittest.main()
