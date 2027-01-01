"""Private diffusion values that DICOM lists as safe stay; the run says for how many images others are lost.

The numbers are invented. All data is synthetic.
"""
import errno
import json
import math
import struct
import unittest
from unittest.mock import patch

import pydicom
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian, ImplicitVRLittleEndian

import test_label_names

engine = test_label_names.engine
VERIFY = engine._verify_module()
SIEMENS, GE, PHILIPS = 'SIEMENS MR HEADER', 'GEMS_PARM_01', 'Philips Imaging DD 001'
SECRET = 'ZZSECRET'
MATRIX = [1.5, 2.0, 3.0, 4.0, 5.0, 6.0]


def private(ds, group, creator, *values, block=0x10):
    ds.add_new((group, block), 'LO', creator)
    for number, vr, value in values:
        ds.add_new((group, block << 8 | number), vr, value)
    return ds


def siemens(ds, **place):
    return private(ds, 0x0019, SIEMENS, (0x08, 'CS', SECRET), (0x0C, 'IS', '700'), (0x0D, 'CS', 'DIRECTIONAL'),
                   (0x0E, 'FD', [0.0, 0.6, 0.8]), (0x27, 'FD', MATRIX), (0x99, 'LO', SECRET), **place)


def general_electric(ds, **place):
    return private(ds, 0x0043, GE, (0x01, 'LO', SECRET), (0x39, 'IS', [1000000700, 8, 0, 0]), (0x3A, 'LO', SECRET), **place)


def philips(ds, **place):
    return private(ds, 0x2001, PHILIPS, (0x03, 'FL', 700.0), (0x04, 'CS', 'I'), (0x50, 'LO', SECRET), **place)


def ge_direction(ds):
    return private(general_electric(ds), 0x0019, 'GEMS_ACQU_01', (0xBB, 'DS', '0.0'), (0xBC, 'DS', '0.6'), (0xBD, 'DS', '0.8'))


def philips_direction(ds):
    return private(philips(ds), 0x2005, 'Philips MR Imaging DD 001', (0xB0, 'FL', 0.0), (0xB1, 'FL', 0.5), (0xB2, 'FL', 0.75))


KEPT = {siemens: {0x00190010: SIEMENS, 0x0019100C: 700, 0x0019100D: 'DIRECTIONAL', 0x0019100E: [0.0, 0.6, 0.8], 0x00191027: MATRIX},
        general_electric: {0x00430010: GE, 0x00431039: [1000000700, 8, 0, 0]},
        philips: {0x20010010: PHILIPS, 0x20011003: 700.0, 0x20011004: 'I'}}


def private_values(ds):
    return {int(element.tag): element.value for element in ds if element.tag.is_private}


def cleaned(ds):
    engine.clean(ds, '00001', {})
    return private_values(ds)


class KeptDiffusionTests(unittest.TestCase):
    def test_only_the_listed_values_and_their_creator_stay(self):
        for make, kept in KEPT.items():
            with self.subTest(make.__name__):
                ds = make(Dataset())
                self.assertEqual(cleaned(ds), kept)
                self.assertTrue(engine.private_allowed(ds))

    def test_a_block_at_another_number_stays_in_place(self):
        ds = philips(Dataset(), block=0x42)
        self.assertEqual(cleaned(ds), {0x20010042: PHILIPS, 0x20014203: 700.0, 0x20014204: 'I'})
        self.assertTrue(engine.private_allowed(ds))

    def test_values_under_another_creator_or_group_go(self):
        for group, creator in ((0x0019, 'SIEMENS MR HEADER X'), (0x0019, SECRET), (0x0021, SIEMENS), (0x0043, SIEMENS), (0x0019, GE)):
            with self.subTest(group=group, creator=creator):
                ds = private(Dataset(), group, creator, (0x0C, 'IS', '700'), (0x39, 'IS', '700'))
                self.assertEqual(cleaned(ds), {})
        ds = siemens(Dataset())
        del ds[0x0019, 0x0010]
        self.assertEqual(cleaned(ds), {})
        ds = siemens(Dataset())
        ds[0x0019, 0x0010].value = [SIEMENS, SIEMENS]
        self.assertFalse(engine.private_allowed(ds))
        self.assertEqual(cleaned(ds), {})

    def test_what_cannot_be_such_a_value_goes(self):
        wrong = {(0x0019, SIEMENS, 0x0C): [('IS', '-1'), ('IS', '100000'), ('IS', ['700', '1']), ('IS', None), ('LO', '700'), ('LO', SECRET)],
                 (0x0019, SIEMENS, 0x0D): [('CS', SECRET), ('CS', 'BIDIRECTIONAL'), ('CS', ['NONE', 'NONE']), ('LO', 'NONE'), ('CS', None)],
                 (0x0019, SIEMENS, 0x0E): [('FD', [0.0, 0.6]), ('FD', [0.0, 0.6, 19800101.0]), ('FD', [0.0, math.nan, 0.8]), ('FD', 0.5),
                                           ('FL', [0.0, 0.6, 0.8]), ('FD', [0.0, 0.6, math.inf])],
                 (0x0019, SIEMENS, 0x27): [('FD', MATRIX[:5]), ('FD', MATRIX + [1.0]), ('FD', MATRIX[:5] + [19800101.0])],
                 (0x0043, GE, 0x39): [('IS', [700, 8, 0, 0, 0]), ('IS', [700, 12345, 0, 0]), ('IS', [123456, 8, 0, 0]), ('IS', [-700, 8, 0, 0]),
                                      ('IS', [1000123456, 8, 0, 0]), ('IS', [2000000700, 8, 0, 0]), ('IS', [19600101000001000, 8, 0, 0]), ('LO', ['700', '8', '0', '0'])],
                 (0x2001, PHILIPS, 0x03): [('FL', -1.0), ('FL', math.nan), ('FL', math.inf), ('FL', 19800101.0), ('FL', [1.0, 2.0]), ('DS', '700')],
                 (0x2001, PHILIPS, 0x04): [('CS', 'AB'), ('CS', '1'), ('CS', SECRET), ('CS', ['A', 'B']), ('LO', 'I')]}
        for (group, creator, number), values in wrong.items():
            for vr, value in values:
                with self.subTest(group=hex(group), number=hex(number), vr=vr, value=value):
                    ds = private(Dataset(), group, creator, (number, vr, value))
                    self.assertFalse(engine.private_allowed(ds))
                    self.assertEqual(cleaned(ds), {})

    def test_every_directionality_of_the_standard_stays(self):
        for term in ('DIRECTIONAL', 'BMATRIX', 'ISOTROPIC', 'NONE'):
            ds = private(Dataset(), 0x0019, SIEMENS, (0x0D, 'CS', term))
            self.assertEqual(cleaned(ds), {0x00190010: SIEMENS, 0x0019100D: term})

    def test_rounding_noise_becomes_zero(self):
        ds = private(Dataset(), 0x0019, SIEMENS, (0x0E, 'FD', [1.0, 6.1e-17, -3.7e-33]), (0x27, 'FD', [700.0, 0.0, 1e-14, 0.25, 0.0, 0.0]))
        private(ds, 0x2001, PHILIPS, (0x03, 'FL', 1e-9))
        self.assertFalse(engine.private_allowed(ds))
        self.assertEqual(cleaned(ds), {0x00190010: SIEMENS, 0x0019100E: [1.0, 0.0, 0.0], 0x00191027: [700.0, 0.0, 0.0, 0.25, 0.0, 0.0],
                                       0x20010010: PHILIPS, 0x20011003: 0.0})
        self.assertTrue(engine.private_allowed(ds))

    def test_text_in_place_of_numbers_goes(self):
        text = b'Invent^1BORN 1900NUMBER 7'[:24]
        for syntax in ('<', '>'):
            ds = private(Dataset(), 0x0019, SIEMENS, (0x0E, 'FD', list(struct.unpack(syntax + '3d', text))))
            self.assertFalse(engine.private_allowed(ds))
            kept = cleaned(ds).get(0x0019100E)
            self.assertIn(kept, (None, [0.0, 0.0, 0.0]))

    def test_nested_values_stay_where_the_sequence_stays(self):
        ds = Dataset()
        ds.PerFrameFunctionalGroupsSequence = Sequence([siemens(Dataset())])
        private(ds, 0x0021, 'SIEMENS MR SDI 02', (0xFE, 'SQ', Sequence([siemens(Dataset())])))
        self.assertEqual(cleaned(ds), {})
        self.assertEqual(private_values(ds.PerFrameFunctionalGroupsSequence[0]), KEPT[siemens])
        self.assertTrue(engine.private_allowed(ds))

    def test_the_philips_frame_sequence_keeps_them(self):
        item = philips(Dataset())
        item.PatientName, item.DiffusionBValue = 'Nested^Person', 700.0
        siemens(item)
        ds = private(Dataset(), 0x2005, 'Philips MR Imaging DD 005', (0x0F, 'SQ', Sequence([item])))
        self.assertEqual(set(cleaned(ds)), {0x20050010, 0x2005100F})
        self.assertEqual({int(e.tag): e.value for e in ds[0x2005, 0x100F].value[0]}, KEPT[philips])
        self.assertTrue(engine.private_allowed(ds))
        ds[0x2005, 0x100F].value[0].EchoTime = 80
        self.assertFalse(engine.private_allowed(ds))
        del ds[0x2005, 0x100F].value[0].EchoTime
        private(ds[0x2005, 0x100F].value[0], 0x0019, SIEMENS, (0x0C, 'IS', '700'))
        self.assertFalse(engine.private_allowed(ds))


class DiffusionRunTests(test_label_names.LabelCase):
    def encode(self, path, syntax):
        ds = pydicom.dcmread(path)
        ds.file_meta.TransferSyntaxUID = syntax
        fresh = Dataset()
        fresh.update(ds)
        fresh.file_meta, fresh.preamble = ds.file_meta, ds.preamble
        if syntax == ExplicitVRBigEndian:
            fresh['PixelData'].VR = 'OW'
        fresh.save_as(path, enforce_file_format=True)

    def lost(self, change, syntax=ExplicitVRLittleEndian):
        number = len(list(self.root.glob('output*')))
        self.output = self.root / f'output{number}'
        self.events.clear()
        self.image(change=change)
        self.encode(self.source / '001' / 'IM1.dcm', syntax)
        self.run_batch()
        named = dict(self.events)
        counts = [found.get('diffusion_values_removed') for found in (named['scan'], named['complete'], self.report())]
        self.assertEqual(len(set(counts)), 1)
        return counts[0]

    def test_listed_values_survive_a_run(self):
        for change, kept in KEPT.items():
            with self.subTest(change.__name__):
                self.assertIsNone(self.lost(change))
                self.assertEqual(private_values(self.published()[0]), kept)
                self.assertEqual(VERIFY.verify(self.output, engine)['files_audited'], 1)
                for path in self.output.rglob('*.dcm'):
                    self.assertNotIn(SECRET.encode(), path.read_bytes())
        self.assertIn('Table E.3.10-1', json.dumps(self.report()['policy']['private_tags']))

    def test_every_encoding_and_values_stored_as_unknown(self):
        raw = {0x0C: b'700 ', 0x0D: b'DIRECTIONAL ', 0x0E: struct.pack('<3d', 0.0, 0.6, 0.8), 0x27: struct.pack('<6d', *MATRIX)}
        def unknown(ds):
            ds.add_new((0x0019, 0x10), 'LO', SIEMENS)
            for number, value in raw.items():
                ds.add(DataElement((0x0019, 0x1000 | number), 'UN', value))
        for syntax in (ExplicitVRLittleEndian, ImplicitVRLittleEndian, ExplicitVRBigEndian):
            for change in (siemens, unknown):
                if (syntax, change) == (ImplicitVRLittleEndian, unknown):
                    continue        # this encoding does not store the VR
                with self.subTest(syntax=syntax.name, change=change.__name__):
                    self.assertIsNone(self.lost(change, syntax=syntax))
                    self.assertEqual(private_values(self.published()[0]), KEPT[siemens])

    def test_directions_that_do_not_stay_are_counted(self):
        for change, make in ((ge_direction, general_electric), (philips_direction, philips)):
            with self.subTest(change.__name__):
                self.assertEqual(self.lost(change), 1)
                self.assertEqual(private_values(self.published()[0]), KEPT[make])

    def test_public_values_are_enough(self):
        def both(ds):
            ge_direction(ds)
            ds.DiffusionBValue, ds.DiffusionGradientOrientation = 700.0, [0.0, 0.6, 0.8]
        self.assertIsNone(self.lost(both))
        self.assertEqual(self.published()[0].DiffusionBValue, 700.0)

    def test_a_private_direction_beside_a_public_b_value_is_counted(self):
        def newer(ds):
            ge_direction(ds)
            del ds[0x0043, 0x1039], ds[0x0043, 0x0010]
            ds.DiffusionBValue = 700.0
        self.assertEqual(self.lost(newer), 1)
        def without_weighting(ds):
            newer(ds)
            ds.DiffusionBValue = 0.0
        self.assertIsNone(self.lost(without_weighting))

    def test_values_in_an_unexpected_form_are_counted(self):
        for group, creator, *value in ((0x0043, GE, 0x39, 'LO', ['700', '8', '0', '0']), (0x0019, SIEMENS, 0x0C, 'IS', '123456'),
                                       (0x0019, SIEMENS, 0x0C, 'LO', 'b700'), (0x2001, PHILIPS.upper(), 0x03, 'FL', 700.0)):
            with self.subTest(creator=creator, value=value):
                self.assertEqual(self.lost(lambda ds: private(ds, group, creator, tuple(value))), 1)
                self.assertEqual(private_values(self.published()[0]), {})

    def test_values_in_a_private_sequence_that_goes_are_counted(self):
        def hidden(ds):
            item = Dataset()
            item.DiffusionBValue = 700.0
            private(ds, 0x0021, 'SIEMENS MR SDI 02', (0xFE, 'SQ', Sequence([item])))
        self.assertEqual(self.lost(hidden), 1)
        def no_direction(ds):
            siemens(ds)
            del ds[0x0019, 0x100E], ds[0x0019, 0x1027]
            item = Dataset()
            item.DiffusionBValue, item.DiffusionGradientOrientation = 0.0, [0.0, 0.0, 0.0]
            private(ds, 0x0021, 'SIEMENS MR SDI 02', (0xFE, 'SQ', Sequence([item])))
        self.assertIsNone(self.lost(no_direction))

    def test_images_without_diffusion_values_do_not_count(self):
        def zero(ds):
            private(ds, 0x0043, GE, (0x39, 'IS', [0, 8, 0, 0]))
            private(ds, 0x0019, 'GEMS_ACQU_01', (0xBB, 'DS', '0.6'))
        def zero_with_offset(ds):
            private(ds, 0x0043, GE, (0x39, 'IS', [1000000000, 8, 0, 0]))
            private(ds, 0x0019, 'GEMS_ACQU_01', (0xBB, 'DS', '0.6'))
        def another_maker(ds):
            private(ds, 0x0019, 'INVENTED', (0x0C, 'IS', '700'))
        for change in (None, zero, zero_with_offset, another_maker):
            self.assertIsNone(self.lost(change))

    def test_output_verification_accepts_no_other_value(self):
        self.lost(siemens)
        path = next(self.output.rglob('*.dcm'))
        path.chmod(0o600)
        for number, vr, value in ((0x99, 'LO', SECRET), (0x0C, 'IS', '19800101')):
            ds = pydicom.dcmread(path)
            ds.add_new((0x0019, 0x1000 | number), vr, value)
            ds.save_as(self.root / 'changed.dcm')
            self.assertFalse(engine.private_allowed(pydicom.dcmread(self.root / 'changed.dcm')))


class FailureWhileWritingTests(test_label_names.LabelCase):
    """The library raises errors again as new ones of the same class, which lose what the engine knows about them."""
    def failure(self, action, **options):
        self.image()
        write = pydicom.filewriter.write_data_element
        def fail(stream, element, *args, **kwargs):
            if element.tag == 0x00100010:       # PatientName
                action()
            return write(stream, element, *args, **kwargs)
        with patch.object(pydicom.filewriter, 'write_data_element', fail), self.assertRaises(engine.BatchError) as caught:
            engine.run(self.source, self.output, progress=lambda *a, **k: None, **options)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('.dicom-batch-*')), [])
        return caught.exception

    def test_a_full_disk_is_named(self):
        def full():
            raise OSError(errno.ENOSPC, 'No space left on device')
        self.assertEqual(self.failure(full).output_issue, 'space')

    def test_cancel_is_a_cancellation(self):
        cancellation = engine.Cancellation()
        error = self.failure(cancellation.cancel, cancellation=cancellation)
        self.assertTrue(error.cancelled)
        self.assertEqual(str(error), engine.CANCELLED)


if __name__ == '__main__':
    unittest.main()
