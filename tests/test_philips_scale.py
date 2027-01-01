"""The Philips MR scale intercept and slope stay, and nothing else of their blocks. All values are synthetic."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
import math
import os
from pathlib import Path
import struct
import tempfile
import unittest

import pydicom
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence
from pydicom.uid import EnhancedMRImageStorage, ExplicitVRBigEndian, ExplicitVRLittleEndian, ImplicitVRLittleEndian

from test_engine import engine, make_dicom

PATIENT = '00001'
SCALE, FRAME = 'Philips MR Imaging DD 001', 'Philips MR Imaging DD 005'
INTERCEPT, SLOPE = 0.25, struct.unpack('<f', struct.pack('<f', 0.0123))[0]
SECRET = 'ZZSECRET'
VERIFY = engine._verify_module()


def add_scale(ds, block=0x10, intercept=INTERCEPT, slope=SLOPE):
    """A Philips block as a scanner writes it: the two scale values between others that must go."""
    ds.add_new((0x2005, block), 'LO', SCALE)
    for last, vr, value in ((0x0D, 'FL', intercept), (0x0E, 'FL', slope), (0x0F, 'DS', '600'), (0x30, 'FL', [15.0, 75.0]),
                            (0x81, 'UI', '2.25.987654321'), (0x99, 'LO', SECRET)):
        ds.add_new((0x2005, block << 8 | last), vr, value)
    return ds


def frame_holder(*items, block=0x14):
    """A dataset with the private sequence in which multi-frame files keep the values of one frame."""
    ds = Dataset()
    ds.add_new((0x2005, block), 'LO', FRAME)
    ds.add_new((0x2005, block << 8 | 0x0F), 'SQ', Sequence(items))
    ds.add_new((0x2005, block << 8 | 0xF9), 'LO', SECRET)
    return ds


def private_values(ds):
    """{path: value} of every private element at every level, sequences left out."""
    found = {}
    for element in ds:
        if element.VR == 'SQ':
            for index, item in enumerate(element.value):
                found.update({(int(element.tag), index, *path): value for path, value in private_values(item).items()})
        elif element.tag.is_private:
            found[(int(element.tag),)] = element.value
    return found


def cleaned(ds):
    engine.clean(ds, PATIENT, {})
    return private_values(ds)


KEPT = {(0x20050010,): SCALE, (0x2005100D,): INTERCEPT, (0x2005100E,): SLOPE}


class CleanTests(unittest.TestCase):
    def test_only_the_two_values_and_their_creator_stay(self):
        ds = add_scale(Dataset())
        ds.add_new((0x2001, 0x10), 'LO', 'Philips Imaging DD 001')
        ds.add_new((0x2001, 0x1001), 'FL', 1000.0)
        ds.add_new((0x2005, 0x11), 'LO', 'Philips MR Imaging DD 002')
        ds.add_new((0x2005, 0x110E), 'FL', 3.0)
        ds.add_new((0x0011, 0x10), 'LO', SCALE)
        ds.add_new((0x0011, 0x100E), 'FL', 4.0)
        self.assertEqual(cleaned(ds), KEPT)
        self.assertTrue(engine.private_allowed(ds))

    def test_each_value_stays_without_the_other(self):
        for last, value in ((0x0D, INTERCEPT), (0x0E, SLOPE)):
            ds = add_scale(Dataset())
            del ds[0x2005, 0x1000 | (0x0D + 0x0E - last)]
            self.assertEqual(cleaned(ds), {(0x20050010,): SCALE, (0x20051000 | last,): value})

    def test_a_block_at_another_number_and_a_second_block_stay_in_place(self):
        ds = add_scale(add_scale(Dataset(), 0x13), 0x42, 1.0, 2.0)
        self.assertEqual(cleaned(ds), {(0x20050013,): SCALE, (0x2005130D,): INTERCEPT, (0x2005130E,): SLOPE,
                                       (0x20050042,): SCALE, (0x2005420D,): 1.0, (0x2005420E,): 2.0})
        self.assertTrue(engine.private_allowed(ds))

    def test_values_under_another_or_no_creator_go(self):
        for creator in ('Philips MR Imaging DD 002', 'philips mr imaging dd 001', SCALE + ' X', SECRET, None):
            with self.subTest(creator=creator):
                ds = add_scale(Dataset())
                if creator is None:
                    del ds[0x2005, 0x10]
                else:
                    ds[0x2005, 0x10].value = creator
                self.assertEqual(cleaned(ds), {})

    def test_what_is_not_one_finite_number_goes(self):
        for vr, value in (('LO', SECRET), ('DS', '1.5'), ('UN', b'\0\0\x80?'), ('FL', [1.0, 2.0]), ('FL', None), ('FL', math.nan),
                          ('FL', math.inf), ('FL', -math.inf), ('UI', '2.25.5'), ('SQ', Sequence([add_scale(Dataset())]))):
            with self.subTest(vr=vr, value=value):
                ds = add_scale(Dataset())
                ds[0x2005, 0x100D] = DataElement((0x2005, 0x100D), vr, value)
                ds[0x2005, 0x100E] = DataElement((0x2005, 0x100E), vr, value)
                self.assertEqual(cleaned(ds), {})

    def test_the_frame_sequence_keeps_only_the_values(self):
        item = add_scale(Dataset())
        item.PatientName, item.StudyDate, item.EchoTime = 'Nested^Person', '20200101', 80
        item.update(frame_holder(add_scale(Dataset())))
        ds = Dataset()
        ds.PerFrameFunctionalGroupsSequence = Sequence([frame_holder(item), frame_holder(add_scale(Dataset(), 0x12, 5.0, 6.0))])
        engine.clean(ds, PATIENT, {})
        for index, expected in enumerate((KEPT, {(0x20050012,): SCALE, (0x2005120D,): 5.0, (0x2005120E,): 6.0})):
            frame = ds.PerFrameFunctionalGroupsSequence[index]
            self.assertEqual([int(e.tag) for e in frame], [0x20050014, 0x2005140F])
            self.assertEqual(private_values(frame[0x2005, 0x140F].value[0]), expected)
            self.assertTrue(all(e.tag.is_private for e in frame[0x2005, 0x140F].value[0]))
        self.assertTrue(engine.private_allowed(ds))

    def test_a_frame_sequence_without_scale_values_goes(self):
        for items in ((), (Dataset(),), (frame_holder(add_scale(Dataset())),)):
            self.assertEqual(len(list(self.clean_frame(items))), 0)

    def clean_frame(self, items):
        ds = frame_holder(*items)
        engine.clean(ds, PATIENT, {})
        return ds


class AuditTests(unittest.TestCase):
    def test_anything_else_private_is_rejected(self):
        def clean_file():
            ds = add_scale(Dataset())
            ds.PerFrameFunctionalGroupsSequence = Sequence([frame_holder(add_scale(Dataset()))])
            engine.clean(ds, PATIENT, {})
            self.assertTrue(engine.private_allowed(ds))
            return ds

        def frame(ds):
            return ds.PerFrameFunctionalGroupsSequence[0]

        def item(ds):
            return frame(ds)[0x2005, 0x140F].value[0]

        changes = {
            'other value in the block': lambda ds: ds.add_new((0x2005, 0x1099), 'LO', SECRET),
            'text as slope': lambda ds: ds.add(DataElement((0x2005, 0x100E), 'LO', SECRET)),
            'two slopes': lambda ds: ds.add(DataElement((0x2005, 0x100E), 'FL', [1.0, 2.0])),
            'not a number': lambda ds: ds.add(DataElement((0x2005, 0x100E), 'FL', math.nan)),
            'empty slope': lambda ds: ds.add(DataElement((0x2005, 0x100E), 'FL', None)),
            'other creator': lambda ds: ds.add(DataElement((0x2005, 0x10), 'LO', SECRET)),
            'creator in another VR': lambda ds: ds.add(DataElement((0x2005, 0x10), 'LT', SCALE)),
            'no creator': lambda ds: ds.__delitem__((0x2005, 0x10)),
            'creator without values': lambda ds: ds.add_new((0x2005, 0x11), 'LO', SECRET),
            'known creator without values': lambda ds: ds.add_new((0x2005, 0x11), 'LO', SCALE),
            'other group': lambda ds: ds.add_new((0x0011, 0x10), 'LO', SCALE),
            'slope in the frame block': lambda ds: frame(ds).add_new((0x2005, 0x140E), 'FL', 1.0),
            'frame sequence that is none': lambda ds: frame(ds).add(DataElement((0x2005, 0x140F), 'LO', SECRET)),
            'public value in the frame item': lambda ds: setattr(item(ds), 'EchoTime', 80),
            'other private value in the frame item': lambda ds: item(ds).add_new((0x2005, 0x1099), 'LO', SECRET),
            'frame sequence in a frame item': lambda ds: item(ds).update(frame(ds)),
        }
        for name, change in changes.items():
            with self.subTest(name):
                ds = clean_file()
                change(ds)
                self.assertFalse(engine.private_allowed(ds))
                with self.assertRaises(engine.BatchError):
                    engine.audit_dataset(ds, PATIENT, set())


class FileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR'))
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.source, self.output = self.base / 'input', self.base / 'published'

    def write(self, name, change, syntax=ExplicitVRLittleEndian):
        path = self.source / PATIENT / name
        make_dicom(path)
        ds = pydicom.dcmread(path)
        change(ds)
        ds.file_meta.TransferSyntaxUID = syntax
        fresh = Dataset()
        fresh.update(ds)
        fresh.file_meta = ds.file_meta
        fresh.preamble = ds.preamble
        if syntax == ExplicitVRBigEndian:
            fresh['PixelData'].VR = 'OW'
        fresh.save_as(path, enforce_file_format=True)
        return path

    def publish(self):
        engine.run(self.source, self.output, progress=lambda *a, **k: None)
        return [pydicom.dcmread(path) for path in sorted(self.output.rglob('*.dcm'))]

    def enhanced(self, ds):
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = EnhancedMRImageStorage
        ds.NumberOfFrames, ds.PixelData = 2, ds.PixelData * 2
        ds.PerFrameFunctionalGroupsSequence = Sequence([frame_holder(add_scale(Dataset(), slope=slope)) for slope in (1.0, 2.0)])

    def test_scale_values_survive_a_run_in_every_encoding(self):
        for syntax in (ExplicitVRLittleEndian, ImplicitVRLittleEndian, ExplicitVRBigEndian):
            self.write(f'{syntax}.dcm', add_scale, syntax)
            self.write(f'{syntax}.multi.dcm', self.enhanced, syntax)
        files = self.publish()
        multi = [ds for ds in files if 'NumberOfFrames' in ds]
        self.assertEqual((len(files), len(multi)), (6, 3))
        for ds in files:
            if ds in multi:
                self.assertEqual([frame[0x2005, 0x140F].value[0][0x2005, 0x100E].value
                                  for frame in ds.PerFrameFunctionalGroupsSequence], [1.0, 2.0])
                self.assertEqual(len(private_values(ds)), 8)
            else:
                self.assertEqual(private_values(ds), KEPT)
        for path in self.output.rglob('*'):
            if path.is_file():
                self.assertNotIn(SECRET.encode(), path.read_bytes())
                self.assertNotIn(b'987654321', path.read_bytes())
        report = json.loads((self.output / 'anonymization-report.json').read_text())
        self.assertIn('Philips MR scale intercept and slope', report['policy']['private_tags'])
        self.assertEqual(VERIFY.verify(self.output, engine)['files_audited'], 6)

    def test_values_stored_as_unknown_are_read(self):
        """An archive that does not know the private attributes stores them as UN, in little endian bytes."""
        def unknown(ds):
            ds.add_new((0x2005, 0x10), 'LO', SCALE)
            ds.add(DataElement((0x2005, 0x100D), 'UN', struct.pack('<f', INTERCEPT)))
            ds.add(DataElement((0x2005, 0x100E), 'UN', struct.pack('<f', SLOPE)))
            ds.add(DataElement('DiffusionBValue', 'UN', struct.pack('<d', 1000.0)))
            ds['DiffusionBValue'].VR = 'UN'  # the library sets the known VR when it makes the element
        self.assertIn(b'\x05\x20\x0e\x10UN', self.write('little.dcm', unknown).read_bytes())
        self.assertIn(b'\x20\x05\x10\x0eUN', self.write('big.dcm', unknown, ExplicitVRBigEndian).read_bytes())
        files = self.publish()
        self.assertEqual({ds.file_meta.TransferSyntaxUID for ds in files}, {ExplicitVRLittleEndian, ExplicitVRBigEndian})
        for ds in files:
            self.assertEqual(private_values(ds), KEPT)
            self.assertEqual(ds.DiffusionBValue, 1000.0)

    def test_a_creator_in_another_representation_does_not_stop_the_batch(self):
        for vr in ('PN', 'SH', 'UN'):
            def change(ds, vr=vr):
                add_scale(ds)
                ds.add(DataElement((0x2005, 0x10), vr, SCALE.encode() + b' ' if vr == 'UN' else SCALE))
            self.write(f'{vr}.dcm', change)
        for ds in self.publish():
            self.assertEqual(private_values(ds), KEPT)
            self.assertEqual(ds[0x2005, 0x10].VR, 'LO')

    def test_output_verification_accepts_no_other_private_value(self):
        self.write('a.dcm', add_scale)
        self.publish()
        path = next(self.output.rglob('*.dcm'))
        ds = pydicom.dcmread(path)
        ds.add_new((0x2005, 0x1099), 'LO', SECRET)
        path.chmod(0o600)
        ds.save_as(path)
        with self.assertRaises(engine.BatchError) as caught:
            VERIFY.verify(self.output, engine)
        self.assertEqual(str(caught.exception), VERIFY.E_PRIVATE)

    def test_explain_lists_what_goes_and_not_what_stays(self):
        path = self.write('a.dcm', add_scale)
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(engine._explain(['--explain', str(path)]), 0)
        rows = {row['path']: row['action'] for row in json.loads(out.getvalue())['attributes']}
        self.assertEqual({path: action for path, action in rows.items() if path.startswith('(2005,')},
                         {'(2005,100F)': 'removed', '(2005,1030)': 'removed', '(2005,1081)': 'removed', '(2005,1099)': 'removed'})


if __name__ == '__main__':
    unittest.main()
