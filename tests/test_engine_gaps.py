"""Finder aliases, bare data sets, 4:2:2 images, unused bits and folder names that only look like numbers. All data is synthetic."""
import struct
import unittest

import pydicom
from pydicom.dataelem import DataElement
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian, ImplicitVRLittleEndian

import test_label_names

engine = test_label_names.engine
ALIAS = b'book\0\0\0\0mark' + bytes(300)
HIDDEN = b'SMITH^JOHN'


def words(*values, order='<'):
    return struct.pack(f'{order}{len(values)}H', *(value & 0xFFFF for value in values))


class Case(test_label_names.LabelCase):
    def pixels(self, data, stored=12, signed=0, syntax=ExplicitVRLittleEndian, change=None, **values):
        """One 2 x 2 image with this image data."""
        def apply(ds):
            ds.BitsStored, ds.HighBit, ds.PixelRepresentation = stored, stored - 1, signed
            ds.PixelData = data
            ds['PixelData'].VR = 'OW'
            for keyword, value in values.items():
                setattr(ds, keyword, value)
            if change:
                change(ds)
        ds = self.image(change=apply)
        ds.file_meta.TransferSyntaxUID = syntax     # save_as cannot change the byte order
        pydicom.dcmwrite(self.source / '001' / 'IM1.dcm', ds, implicit_vr=syntax.is_implicit_VR,
                         little_endian=syntax.is_little_endian, enforce_file_format=True)

    def written(self, **options):
        self.output = self.root / f'output {len(list(self.root.iterdir()))}'
        result = self.run_batch(**options)
        engine._verify_module().verify(self.output, engine)
        return result, self.published()[0]


class AliasTests(Case):
    def test_an_alias_in_a_patient_folder_stops_the_batch(self):
        self.image()
        for name in ('001/Series 2', '001/a/IM9', '001/IM9.dcm'):
            with self.subTest(name):
                path = self.source / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(ALIAS)
                with self.assertRaises(engine.BatchError) as caught:
                    self.run_batch()
                self.assertEqual(str(caught.exception), engine.ALIAS_FOUND)
                self.assertFalse(self.output.exists())
                path.unlink()

    def test_an_alias_among_system_items_is_passed_over(self):
        self.image()
        (self.source / '001' / 'Thumbs.db').write_bytes(ALIAS)
        (self.source / '001' / 'other').write_bytes(b'book' + bytes(200))     # no alias
        self.assertEqual(self.run_batch()['excluded_files'], 2)


class BareDataSetTests(Case):
    def test_a_data_set_without_the_file_header_is_named_as_such(self):
        for number, (name, implicit) in enumerate((('IM1', True), ('IM1.dcm', False))):
            with self.subTest(name):
                ds = self.image(name=name)
                del ds.file_meta
                ds.preamble = None
                pydicom.dcmwrite(self.source / '001' / name, ds, implicit_vr=implicit, little_endian=True)
                with self.assertRaises(engine.BatchError) as caught:
                    self.run_batch()
                self.assertEqual(caught.exception.blocked['blocked_files'], {'no_header': 1})
                self.assertIn('as DICOM files (Part 10)', str(caught.exception))
                self.assertNotIn('damaged', str(caught.exception))
                (self.source / '001' / name).unlink()

    def test_a_header_without_a_transfer_syntax_stays_as_before(self):
        self.image()
        ds = engine.checked_read(self.source / '001' / 'IM1.dcm')
        del ds.file_meta.TransferSyntaxUID
        with self.assertRaises(engine.FileProblem) as caught:
            engine.validate(ds)
        self.assertEqual(caught.exception.kind, 'transfer_syntax')


class SubsampledTests(Case):
    def subsampled(self, data, frames=1):
        def change(ds):
            ds.Rows, ds.Columns, ds.SamplesPerPixel, ds.PlanarConfiguration = 4, 4, 3, 0
            ds.PhotometricInterpretation, ds.BitsAllocated, ds.NumberOfFrames = 'YBR_FULL_422', 8, frames
        self.pixels(data, stored=8, change=change)

    def test_bytes_behind_the_image_go(self):
        self.subsampled(bytes(range(1, 33)) + HIDDEN)
        self.assertEqual(self.written()[1].PixelData, bytes(range(1, 33)))

    def test_a_mislabelled_full_image_stays(self):
        self.subsampled(bytes(range(1, 49)))
        self.assertEqual(self.written()[1].PixelData, bytes(range(1, 49)))


class UnusedBitTests(Case):
    def test_data_above_the_stored_bits_is_removed(self):
        for name, data, signed, syntax, expected in (
                ('unsigned', words(0xF001, 0x8FFF, 3, 0x1000), 0, ExplicitVRLittleEndian, words(1, 0xFFF, 3, 0)),
                ('signed', words(0x1FFF, 0x0800, 0x7001, 5), 1, ImplicitVRLittleEndian, words(-1, -2048, 1, 5)),
                ('big endian', words(0xF001, 2, 3, 4, order='>'), 0, ExplicitVRBigEndian, words(1, 2, 3, 4, order='>'))):
            with self.subTest(name):
                self.pixels(data, signed=signed, syntax=syntax)
                result, ds = self.written()
                self.assertEqual(ds.PixelData, expected)
                self.assertEqual(result['unused_bits_cleared'], 1)
                self.assertNotIn('unused_bits_unclear', result)
                self.assertEqual(self.report()['unused_bits_cleared'], 1)
                self.assertEqual(engine.pixel_bits(ds), (False, False))

    def test_low_stored_bits(self):
        ds = self.image()
        ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 6, 5, 1
        self.assertEqual(engine.unused_bits(ds, words(0x0120, 0x411F))[0], words(-32, 31))
        ds.BitsAllocated = 8
        self.assertEqual(engine.unused_bits(ds, b'\x60\x41\x1f')[0], b'\xe0\x01\x1f')

    def test_zero_filled_and_sign_extended_files_stay(self):
        for data, signed in ((words(1, 2, 3, 0xFFF), 0), (words(-1, -2048, 2047, 0), 1), (words(0xFFF, 0x800, 1, 0), 1)):
            with self.subTest(data=data):
                self.pixels(data, signed=signed)
                result, ds = self.written()
                self.assertEqual(ds.PixelData, data)
                self.assertNotIn('unused_bits_cleared', result)
                self.assertNotIn('unused_bits_unclear', result)

    def test_a_header_that_cannot_be_relied_on_leaves_the_data(self):
        data = words(0xF001, 2, 3, 4)
        def padding(vr, value):
            return lambda ds: ds.add(DataElement(0x00280120, vr, value))
        for name, change in (('high bit', lambda ds: setattr(ds, 'HighBit', 15)),
                             ('no representation', lambda ds: delattr(ds, 'PixelRepresentation')),
                             ('padding outside', padding('US', 0xF000)),
                             ('largest outside', lambda ds: ds.add(DataElement(0x00280107, 'US', 0xF001))),
                             ('padding that is removed or emptied', padding('OB', b'\0\xf0')),
                             # In range, but clean() empties them: reported as cleared, the data would have stayed.
                             ('binary padding', padding('OB', b'\x05\0')), ('binary padding words', padding('OW', b'\x05\0')),
                             ('binary smallest', lambda ds: ds.add(DataElement(0x00280106, 'OB', b'\x05\0'))),
                             ('binary largest', lambda ds: ds.add(DataElement(0x00280107, 'OW', b'\x05\0'))),
                             ('representation as text', lambda ds: ds.add(DataElement(0x00280103, 'IS', '0')))):
            with self.subTest(name):
                self.pixels(data, change=change)
                result, ds = self.written()
                self.assertEqual(ds.PixelData, data)
                self.assertEqual(result['unused_bits_unclear'], 1)
                self.assertNotIn('unused_bits_cleared', result)

    def test_nothing_is_counted_where_stored_bits_are_unknown(self):
        self.pixels(words(0xF001, 2, 3, 4), change=lambda ds: delattr(ds, 'BitsStored'))
        result, ds = self.written()
        self.assertEqual(ds.PixelData, words(0xF001, 2, 3, 4))
        self.assertNotIn('unused_bits_unclear', result)

    def test_the_audit_finds_what_was_not_cleared(self):
        self.pixels(words(1, 2, 3, 4))
        ds = self.written()[1]
        engine.audit_dataset(ds, '001', set())
        ds.PixelData = words(0xF001, 2, 3, 4)
        with self.assertRaises(engine.BatchError):
            engine.audit_dataset(ds, '001', set())


class FolderNameTests(Case):
    def test_a_name_that_only_looks_like_a_number(self):
        self.image()
        sentence = 'looks like nothing or like a digit'
        for name, expected in (('002 ', True), (' 002', True), ('00\u200b2', True), ('\uff10\uff12', True), ('extra', False),
                               ('0 2', False)):
            with self.subTest(name=name):
                (self.source / name).mkdir()
                with self.assertRaisesRegex(engine.BatchError, 'must be named with that patient') as caught:
                    self.run_batch()
                self.assertEqual(sentence in str(caught.exception), expected)
                (self.source / name).rmdir()


if __name__ == '__main__':
    unittest.main()
