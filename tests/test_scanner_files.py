"""What scanners store beside plain images: pages with text, files without an image, mosaics and diffusion values of other makers.

All data is synthetic.
"""
import json
import struct
import unittest

import pydicom
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence
from pydicom.uid import generate_uid, ImplicitVRLittleEndian

import test_label_names

engine = test_label_names.engine
VERIFY = engine._verify_module()
SECONDARY_CAPTURE, MULTIFRAME_CAPTURE = '1.2.840.10008.5.1.4.1.1.7', '1.2.840.10008.5.1.4.1.1.7.4'
SIEMENS_DATA, PHILIPS_EXAM_CARD = '1.3.12.2.1107.5.9.1', '1.3.46.670589.11.0.0.12.4'
PDF, REPORT = '1.2.840.10008.5.1.4.1.1.104.1', '1.2.840.10008.5.1.4.1.1.88.22'
SECRET = 'ZZSECRET'
IMAGE_KEYS = ('PixelData', 'Rows', 'Columns', 'SamplesPerPixel', 'PhotometricInterpretation', 'BitsAllocated', 'BitsStored', 'HighBit',
              'PixelRepresentation')


def of_class(sop_class, *without, **values):
    def change(ds):
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = sop_class
        for keyword in without:
            del ds[keyword]
        for keyword, value in values.items():
            setattr(ds, keyword, value)
    return change


class ScannerFileCase(test_label_names.LabelCase):
    def kind(self, **options):
        with self.assertRaises(engine.FileProblem) as caught:
            engine.validate(self.image(**options))
        return caught.exception.kind

    def run_all(self, **options):
        """Run the batch; the last event and the images."""
        self.run_batch(**options)
        VERIFY.verify(self.output, engine)
        return self.events[-1][1], self.published()


class PageTests(ScannerFileCase):
    def test_a_secondary_capture_is_taken_for_a_page(self):
        for sop_class in (SECONDARY_CAPTURE, MULTIFRAME_CAPTURE):
            for modality in ('CT', 'MR'):
                self.assertEqual(self.kind(Modality=modality, change=of_class(sop_class)), 'screen_capture')
        self.assertEqual(self.kind(change=of_class(SECONDARY_CAPTURE, BurnedInAnnotation='YES')), 'burned_in')

    def test_a_secondary_capture_that_is_an_image(self):
        engine.validate(self.image(change=of_class(SECONDARY_CAPTURE, BurnedInAnnotation='NO')))
        slice_of_body = {'ImagePositionPatient': [0, 0, 5], 'ImageOrientationPatient': [1, 0, 0, 0, 1, 0]}
        engine.validate(self.image(change=of_class(SECONDARY_CAPTURE, **slice_of_body)))
        position, orientation, frame, shared = Dataset(), Dataset(), Dataset(), Dataset()
        position.ImagePositionPatient, orientation.ImageOrientationPatient = [0, 0, 5], [1, 0, 0, 0, 1, 0]
        frame.PlanePositionSequence, shared.PlaneOrientationSequence = Sequence([position]), Sequence([orientation])
        frames = {'PerFrameFunctionalGroupsSequence': Sequence([frame]), 'SharedFunctionalGroupsSequence': Sequence([shared])}
        engine.validate(self.image(change=of_class(MULTIFRAME_CAPTURE, **frames)))
        del frames['PerFrameFunctionalGroupsSequence']
        self.assertEqual(self.kind(change=of_class(MULTIFRAME_CAPTURE, **frames)), 'screen_capture')
        self.assertEqual(self.kind(ImageType=['DERIVED', 'SECONDARY', 'SCREEN SAVE'], change=of_class(
            SECONDARY_CAPTURE, BurnedInAnnotation='NO', **slice_of_body)), 'screen_capture')

    def test_the_image_type_names_a_page_whatever_the_class(self):
        for value in ('SCREEN SAVE', 'SCREENSHOT', 'DOSE', 'DOSE_INFO', 'CT_SOM5 PROT', 'PROTOCOL'):
            self.assertEqual(self.kind(ImageType=['DERIVED', 'SECONDARY', value]), 'screen_capture', value)
        for value in ('LOCALIZER', 'MPR', 'LOW DOSE', 'PROTON', 'DIFFUSION', 'M_SE', 'CT_SOM5 SPI', 'WASHIN'):
            engine.validate(self.image(ImageType=['DERIVED', 'SECONDARY', value]))

    def test_pages_can_be_left_out(self):
        image = self.image()
        self.image(name='page.dcm', change=of_class(SECONDARY_CAPTURE))
        with self.assertRaises(engine.BatchError) as caught:
            self.run_batch()
        blocked = caught.exception.blocked
        self.assertEqual((blocked['blocked_files'], blocked['can_leave_out']['annotated']), ({'screen_capture': 1}, 1))
        self.assertIn('1 image is a screen capture or a dose or protocol page', str(caught.exception))
        complete, images = self.run_all(leave_out=engine.LeaveOut(['annotated']))
        self.assertEqual((len(images), images[0].SOPClassUID, complete['left_out']['annotated']), (1, image.SOPClassUID, 1))


class WithoutImageTests(ScannerFileCase):
    def test_they_are_left_out_and_counted(self):
        document = {'EncapsulatedDocument': SECRET.encode(), 'MIMETypeOfEncapsulatedDocument': 'application/pdf'}
        text = Dataset()
        text.ValueType, text.TextValue = 'TEXT', SECRET
        self.image()
        for number, (sop_class, values) in enumerate((
                (SIEMENS_DATA, {}), (PHILIPS_EXAM_CARD, {}), (PDF, {'Modality': 'CT', **document}),
                (REPORT, {'Modality': 'CT', 'ContentSequence': Sequence([text])}))):
            self.image(name=f'other{number}.dcm', change=of_class(sop_class, *IMAGE_KEYS, **values))
        complete, images = self.run_all()
        self.assertEqual((len(images), complete['left_out']['raw_data'], complete['total_files']), (1, 4, 1))

    def test_images_and_spectra_of_any_class_stay(self):
        engine.validate(self.image(change=of_class(SIEMENS_DATA)))
        spectrum = self.image(change=of_class(pydicom.uid.MRSpectroscopyStorage, *IMAGE_KEYS, SpectroscopyData=struct.pack('<2f', 0.5, 1.5)))
        engine.validate(spectrum)

    def test_a_missing_image_is_not_passed_over(self):
        self.assertEqual(self.kind(change=of_class(SECONDARY_CAPTURE, 'PixelData', BurnedInAnnotation='NO')), 'no_image')
        self.assertEqual(self.kind(change=of_class(pydicom.uid.MRImageStorage, *IMAGE_KEYS)), 'no_image')
        self.assertEqual(self.kind(change=of_class(PHILIPS_EXAM_CARD, 'PixelData')), 'raw_data')
        # A page that was cut off before its image looks like this.
        self.assertEqual(self.kind(change=of_class(SECONDARY_CAPTURE, *IMAGE_KEYS)), 'no_image')
        path = self.source / '001' / 'IM1.dcm'
        self.image(change=of_class(SIEMENS_DATA, *IMAGE_KEYS))
        engine.checked_read(path)
        path.write_bytes(path.read_bytes() + bytes(4096))
        with self.assertRaises(engine.FileProblem) as caught:
            engine.validate(engine.checked_read(path))
        self.assertEqual(caught.exception.kind, 'incomplete')


class MosaicTests(ScannerFileCase):
    TYPE = ['ORIGINAL', 'PRIMARY', 'M', 'ND', 'MOSAIC']

    def mosaic(self, *values, creator='SIEMENS MR HEADER', syntax=None, **options):
        def change(ds):
            ds.add_new(0x00190010, 'LO', creator)
            for number, vr, value in values:
                ds.add_new(0x00191000 | number, vr, value)
            if syntax:
                ds.file_meta.TransferSyntaxUID = syntax
        return self.image(change=change, **{'ImageType': self.TYPE, **options})

    def test_the_number_of_slices_stays(self):
        for number, syntax in enumerate((None, ImplicitVRLittleEndian)):
            self.output = self.root / f'output {number}'
            self.mosaic((0x08, 'CS', SECRET), (0x0A, 'US', 36), (0x29, 'FD', [0.0, 10.0]), syntax=syntax)
            complete, [ds] = self.run_all()
            self.assertEqual({int(element.tag): element.value for element in ds if element.tag.is_private},
                             {0x00190010: 'SIEMENS MR HEADER', 0x0019100A: 36})
            self.assertNotIn('mosaics_without_count', complete)

    def test_a_mosaic_that_loses_its_number_is_counted(self):
        for number, values in enumerate(((), ((0x0A, 'US', 0),), ((0x0A, 'US', [36, 77]),), ((0x0A, 'US', 60123),), ((0x0A, 'LO', SECRET),))):
            self.output = self.root / f'output {number}'
            self.mosaic(*values)
            complete, [ds] = self.run_all()
            self.assertFalse([element for element in ds if element.tag.is_private])
            report = json.loads((self.output / 'anonymization-report.json').read_text())
            self.assertEqual((complete['mosaics_without_count'], report['mosaics_without_count']), (1, 1))
        self.assertTrue(engine.loses_slice_count(self.mosaic((0x0A, 'US', 36), creator='ANOTHER')))
        self.assertFalse(engine.loses_slice_count(self.mosaic(ImageType=['ORIGINAL', 'PRIMARY', 'M'])))


def csa(**values):
    """A Siemens CSA header: named values, each with items that hold text."""
    data = b'SV10\4\3\2\1' + struct.pack('<2I', len(values), 77)
    for name, items in values.items():
        data += name.encode().ljust(64, b'\0') + struct.pack('<i4s3i', 1, b'IS\0\0', 6, 6, 77)
        for index in range(6):
            text = (str(items[index]).encode() + b'\0') if index < len(items) else b''
            data += struct.pack('<4i', len(text), len(text), 77, len(text)) + text.ljust((len(text) + 3) // 4 * 4, b'\0')
    return data


class DiffusionTests(ScannerFileCase):
    def private(self, group, creator, *values):
        ds = self.image()
        ds.add_new((group, 0x10), 'LO', creator)
        for number, vr, value in values:
            ds.add_new((group, 0x1000 | number), vr, value)
        return engine.loses_diffusion(ds)

    def test_united_imaging(self):
        self.assertTrue(self.private(0x0065, 'Image Private Header', (0x09, 'FD', 800.0), (0x37, 'FD', [1.0, 0.0, 0.0])))
        self.assertFalse(self.private(0x0065, 'Image Private Header', (0x09, 'FD', 0.0), (0x37, 'FD', [0.0, 0.0, 0.0])))
        self.assertFalse(self.private(0x0065, 'ANOTHER', (0x09, 'FD', 800.0)))

    def test_values_in_the_named_values_of_a_siemens_header(self):
        def lost(**values):
            return self.private(0x0029, 'SIEMENS CSA HEADER', (0x10, 'OB', csa(EchoLinePosition=[64], **values)))
        self.assertTrue(lost(B_value=[800], DiffusionGradientDirection=[0.5, 0.5, 0.7]))
        self.assertTrue(lost(B_value=[800]))
        self.assertFalse(lost(B_value=[0]))
        self.assertFalse(lost(B_value=[], DiffusionGradientDirection=[]))
        self.assertFalse(lost())

    def test_no_loss_if_the_values_also_stand_where_they_stay(self):
        ds = self.image()
        for block, creator in ((0x00190010, 'SIEMENS MR HEADER'), (0x00290010, 'SIEMENS CSA HEADER')):
            ds.add_new(block, 'LO', creator)
        ds.add_new(0x0019100C, 'IS', 800)
        ds.add_new(0x0019100E, 'FD', [0.6, 0.0, 0.8])
        ds.add_new(0x00291010, 'OB', csa(B_value=[800], DiffusionGradientDirection=[0.6, 0.0, 0.8]))
        self.assertFalse(engine.loses_diffusion(ds))


class OrderTests(ScannerFileCase):
    def test_images_follow_their_numbers(self):
        first = self.image(name='a.dcm', InstanceNumber=10, SeriesDescription='one')
        for name, number in (('b.dcm', 2), ('c.dcm', 1)):
            self.image(name=name, like=first, InstanceNumber=number, SeriesDescription='one')
        other = generate_uid()
        for name in ('x10.dcm', 'x9.dcm'):
            self.image(name=name, InstanceNumber=None, SeriesInstanceUID=other, SeriesDescription=name[1:-4])
        self.run_batch()
        found = [(ds.SeriesDescription, ds.InstanceNumber) for ds in self.published()]
        self.assertEqual(found, [('one', 1), ('one', 2), ('one', 10), ('9', None), ('10', None)])


if __name__ == '__main__':
    unittest.main()
