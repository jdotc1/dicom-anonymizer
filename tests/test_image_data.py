"""Comments, application data and surplus bytes in the image data, from engine/image_data.py to the published file.

The coded images are invented: they have the structure of the formats, not a picture. All data is synthetic.
"""
import struct
import unittest

from pydicom.dataset import Dataset
from pydicom.encaps import encapsulate, generate_frames
from pydicom.sequence import Sequence
from pydicom.uid import JPEG2000Lossless, JPEGBaseline8Bit, JPEGLSLossless, RLELossless

import test_label_names

engine = test_label_names.engine
image_data = engine.image_data
NAME = b'SMITH^JOHN'


def segment(marker, content):
    return bytes([0xFF, marker]) + struct.pack('>H', len(content) + 2) + content


def jpeg(*extra, coded=b'\x12\xff\x00\x34\xff\xd0\x56', after=b''):
    """A JPEG image with more marker segments and bytes behind its end."""
    return (b'\xff\xd8' + b''.join(extra) + segment(0xC0, b'\x08\0\2\0\2\1\1\x11\0') + segment(0xDA, b'\1\1\0\0\x3f\0') + coded +
            b'\xff\xd9' + after)


def codestream(*extra, coded=b'\xff\x93\x01\x02\xff\x64\x03', open_end=False, after=b''):
    """A JPEG 2000 codestream with one tile part. Its coded data holds the bytes of a comment marker, which mean nothing there."""
    part = b'\xff\x90' + struct.pack('>HHIBB', 10, 0, 0 if open_end else 12 + len(coded), 0, 1) + coded
    return b'\xff\x4f' + segment(0x51, bytes(38)) + b''.join(extra) + part + b'\xff\xd9' + after


def box(kind, content):
    return struct.pack('>I', len(content) + 8) + kind + content


def jp2(*extra, stream):
    return (box(b'jP  ', b'\r\n\x87\n') + box(b'ftyp', b'jp2 \0\0\0\0jp2 ') + box(b'jp2h', box(b'ihdr', bytes(14)) + box(b'xml ', NAME)) +
            b''.join(extra) + box(b'jp2c', stream))


def rle(segments, after=b'', header=b''):
    """An RLE frame of 2 x 2 pixels: a run of literal bytes, or two shorter ones with a byte between them that means nothing."""
    data = [b'\x03\1\2\3\4' + after, b'\x01\5\6\x80\x01\7\x08' + after][:segments]
    data = [part + bytes(len(part) % 2) for part in data]
    starts = [64 + sum(map(len, data[:index])) for index in range(segments)]
    return (struct.pack('<I', segments) + struct.pack(f'<{segments}I', *starts) + header).ljust(64, b'\0') + b''.join(data)


class RunLengthTests(unittest.TestCase):
    def clean(self, frames, size=4, segments=2):
        return image_data.cleaned(encapsulate(frames), str(RLELossless), len(frames), size=size, segments=segments)

    def test_only_what_is_no_image_goes(self):
        whole = encapsulate([rle(2)])
        self.assertIs(image_data.cleaned(whole, str(RLELossless), 1, size=4, segments=2), whole)
        self.assertEqual(self.clean([rle(2, NAME, NAME)]), encapsulate([rle(2, bytes(len(NAME)))]))
        self.assertEqual(self.clean([rle(1, NAME), rle(1, NAME)], segments=1), encapsulate([rle(1, bytes(len(NAME)))] * 2))
        run = struct.pack('<16I', 1, 64, *[0] * 14) + b'\xfd\x09'        # one byte four times
        self.assertEqual(self.clean([run + NAME], segments=1), encapsulate([run + bytes(len(NAME))]))

    def test_a_run_that_is_longer_than_the_image(self):
        header, pixels = struct.pack('<16I', 1, 64, *[0] * 14), b'\1\2\3\4'
        self.assertEqual(self.clean([header + b'\x0d' + pixels + NAME + b'\0'], segments=1), encapsulate([header + b'\x0d' + pixels + bytes(11)]))

    def test_a_segment_that_no_pixel_needs(self):
        frame = struct.pack('<16I', 2, 64, 70, *[0] * 13) + b'\3\1\2\3\4\0' + b'\x09' + NAME + b'\0'
        with self.assertRaises(image_data.UnreadableImage):
            self.clean([frame], segments=1)

    def test_a_structure_that_cannot_be_followed(self):
        good = rle(2)
        for frame, size in ((good, 0), (good, 5), (good[:60], 4), (bytes(64) + good, 4), (struct.pack('<16I', 2, 70, 64, *[0] * 13) + good[64:], 4),
                            (struct.pack('<16I', 2, 8, 70, *[0] * 13) + good[64:], 4), (rle(1), 4)):
            with self.subTest(frame=frame, size=size), self.assertRaises(image_data.UnreadableImage):
                self.clean([frame], size)

    def test_a_second_image_in_a_file_that_declares_one(self):
        with self.assertRaises(image_data.SurplusFrames):
            image_data.cleaned(encapsulate([rle(2), rle(2)]), str(RLELossless), 1, size=4, segments=2)


class CodedImageTests(unittest.TestCase):
    def clean(self, frame, syntax, **options):
        value = encapsulate([frame] if isinstance(frame, bytes) else frame, **options)
        count = 1 if isinstance(frame, bytes) else len(frame)
        result = image_data.cleaned(value, str(syntax), count)
        self.assertEqual(len(result), len(value))
        self.assertIs(image_data.cleaned(result, str(syntax), count), result)        # nothing is left to remove
        frames = [data.rstrip(b'\0') for data in generate_frames(result, number_of_frames=count)]
        return frames[0] if isinstance(frame, bytes) else frames

    def test_jpeg(self):
        for syntax in (JPEGBaseline8Bit, JPEGLSLossless):
            exif, comment = segment(0xE1, b'Exif\0\0' + NAME), segment(0xFE, NAME)
            self.assertEqual(self.clean(jpeg(exif, comment, after=NAME), syntax),
                             jpeg(segment(0xE1, bytes(16)), segment(0xFE, bytes(10))))

    def test_what_a_jpeg_decoder_needs_stays(self):
        jfif = b'JFIF\0\1\2\1\0\x48\0\x48'
        for marker, needed in ((0xE0, jfif + b'\1\1'), (0xEE, b'Adobe\0\x64\0\0\0\0\1'), (0xE8, b'mrfx\1')):
            self.assertEqual(self.clean(jpeg(segment(marker, needed + NAME)), JPEGBaseline8Bit), jpeg(segment(marker, needed + bytes(10))))

    def test_comments_between_the_scans_of_a_jpeg_image(self):
        first = segment(0xDA, b'\1\1\0\0\x3f\0') + b'\x11\xff\x00\x22'
        self.assertEqual(self.clean(jpeg(first, segment(0xFE, NAME)), JPEGBaseline8Bit), jpeg(first, segment(0xFE, bytes(10))))

    def test_jpeg_2000(self):
        for options in ({}, {'open_end': True}):
            comment = segment(0x64, b'\0\1' + NAME)
            self.assertEqual(self.clean(codestream(comment, **options), JPEG2000Lossless), codestream(segment(0x64, bytes(12)), **options))
        self.assertEqual(self.clean(codestream(after=NAME), JPEG2000Lossless), codestream())

    def test_boxes_around_a_jpeg_2000_image(self):
        result = self.clean(jp2(box(b'xml ', NAME), box(b'uuid', NAME), stream=codestream(segment(0x64, b'\0\1' + NAME))), JPEG2000Lossless)
        self.assertNotIn(NAME, result)
        self.assertEqual(result.count(b'free'), 3)
        self.assertIn(codestream(segment(0x64, bytes(12))), result)

    def test_every_frame_and_fragment(self):
        frames = [jpeg(segment(0xFE, NAME), coded=bytes([number]) * 40) for number in (1, 2, 3)]
        clean = [frame.replace(NAME, bytes(10)) for frame in frames]
        for options in ({}, {'has_bot': False}, {'fragments_per_frame': 3}, {'fragments_per_frame': 3, 'has_bot': False}):
            with self.subTest(options):
                self.assertEqual(self.clean(frames, JPEGBaseline8Bit, **options), clean)
        self.assertEqual(self.clean(frames[0], JPEGBaseline8Bit, fragments_per_frame=7), clean[0])

    def test_a_structure_that_cannot_be_followed(self):
        for syntax, frame in ((JPEGBaseline8Bit, NAME), (JPEGBaseline8Bit, b'\xff\xd8\xff\xfe\xff\xff' + NAME),
                              (JPEGBaseline8Bit, b'\xff\xd8' + NAME), (JPEG2000Lossless, NAME * 2),
                              (JPEG2000Lossless, b'\xff\x4f\xff\x64\xff\xff' + NAME), (JPEG2000Lossless, jp2(stream=b'')[:-8])):
            with self.subTest(frame=frame), self.assertRaises(image_data.UnreadableImage):
                image_data.cleaned(encapsulate([frame]), str(syntax))
        with self.assertRaises(image_data.UnreadableImage):         # two frames in three fragments without a table
            image_data.cleaned(encapsulate([jpeg(), jpeg(), jpeg()], has_bot=False), str(JPEGBaseline8Bit), 2)


class PublishedImageTests(test_label_names.LabelCase):
    def coded(self, frame, syntax=JPEGBaseline8Bit):
        def change(ds):
            ds.file_meta.TransferSyntaxUID = syntax
            ds.PixelData = encapsulate([frame])
            ds['PixelData'].VR = 'OB'
            ds['PixelData'].is_undefined_length = True
        self.image(change=change)

    def test_comments_do_not_reach_the_output(self):
        for number, (frame, syntax) in enumerate(((jpeg(segment(0xFE, NAME), after=NAME), JPEGBaseline8Bit),
                                                  (codestream(segment(0x64, b'\0\1' + NAME)), JPEG2000Lossless))):
            with self.subTest(syntax.name):
                self.output = self.root / f'output {number}'
                self.coded(frame, syntax)
                self.run_batch()
                [path] = self.output.rglob('*.dcm')
                self.assertNotIn(NAME, path.read_bytes())
                self.assertIn('no comments, application data or surplus bytes in the image data', repr(self.report()))

    def test_an_image_whose_structure_cannot_be_followed_stops_the_batch(self):
        self.coded(NAME)
        with self.assertRaises(engine.BatchError):
            self.run_batch()
        self.assertFalse(self.output.exists())

    def test_text_behind_the_data_of_an_rle_image(self):
        self.coded(rle(2, NAME), RLELossless)
        self.run_batch()
        [ds] = self.published()
        self.assertEqual(next(generate_frames(ds.PixelData, number_of_frames=1)), rle(2, bytes(len(NAME))))
        self.assertEqual(ds.pixel_array.tolist(), [[0x0105, 0x0206], [0x0307, 0x0408]])

    def test_formats_that_cannot_be_searched_stop_the_batch(self):
        for syntax in ('1.2.840.10008.1.2.4.110', '1.2.840.10008.1.2.4.55', '1.2.826.0.1.3680043.10.999.2'):    # JPEG XL, a retired one, a private one
            ds = self.image()
            ds.file_meta.TransferSyntaxUID = syntax
            with self.subTest(syntax), self.assertRaises(engine.FileProblem) as caught:
                engine.validate(ds)
            self.assertEqual(caught.exception.kind, 'compression')

    def test_surplus_bytes_of_uncompressed_images(self):
        def change(ds):
            ds.Rows = ds.Columns = 8
            ds.PixelData = bytes(range(128)) + NAME
        self.image(change=change)
        self.run_batch()
        self.assertEqual(self.published()[0].PixelData, bytes(range(128)))

    def test_more_frames_than_declared_stop_the_batch(self):
        def twice(ds):
            ds.PixelData = ds.PixelData * 2
        def coded(ds):
            ds.file_meta.TransferSyntaxUID = JPEGBaseline8Bit
            ds.PixelData = encapsulate([jpeg(), jpeg()])
            ds['PixelData'].VR, ds['PixelData'].is_undefined_length = 'OB', True
        def coded_and_split(ds):
            coded(ds)
            ds.NumberOfFrames = 2
            ds.PixelData = encapsulate([jpeg()] * 3, fragments_per_frame=2, has_bot=False)
        for number, change in enumerate((twice, coded, coded_and_split)):
            with self.subTest(change.__name__):
                self.output = self.root / f'output {number}'
                self.image(change=change)
                with self.assertRaisesRegex(engine.BatchError, 'holds more image frames than it declares') as caught:
                    self.run_batch()
                self.assertEqual(caught.exception.blocked['blocked_files'], {'surplus': 1})
                self.assertFalse(self.output.exists())

    def test_an_odd_number_of_image_bytes_keeps_its_padding(self):
        def change(ds):
            ds.Rows, ds.Columns, ds.BitsAllocated, ds.BitsStored, ds.HighBit = 3, 3, 8, 8, 7
            ds.PixelData = b'\1\2\3\4\5\6\7\x08\x09\0'
            ds['PixelData'].VR = 'OB'
        self.image(change=change)
        self.run_batch()
        self.assertEqual(self.published()[0].PixelData, b'\1\2\3\4\5\6\7\x08\x09\0')

    def test_offset_tables_without_compressed_frames_are_removed(self):
        def change(ds):
            ds.ExtendedOffsetTable = ds.ExtendedOffsetTableLengths = NAME[:8]
        self.image(change=change)
        self.run_batch()
        self.assertNotIn('ExtendedOffsetTable', self.published()[0])

    def test_the_audit_finds_what_was_not_cleaned(self):
        self.coded(jpeg(segment(0xFE, NAME)))
        ds = engine.checked_read(self.source / '001' / 'IM1.dcm')
        engine.clean(ds, '001', {})
        engine.mark(ds, '001')
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.PixelData = encapsulate([jpeg(segment(0xFE, NAME))])
        with self.assertRaises(engine.BatchError):
            engine.audit_dataset(ds, '001', set())


class RareAttributeTests(test_label_names.LabelCase):
    def test_uids_that_dicom_defines_stay(self):
        atlas, other = '1.2.840.10008.1.4.1.1', '1.2.840.10008.99.1234'      # the Talairach frame; one that DICOM does not define
        def change(ds):
            ds.FrameOfReferenceUID = frame
            item = Dataset()
            item.ReferencedSOPClassUID, item.ReferencedSOPInstanceUID = ds.SOPClassUID, other
            ds.ReferencedImageSequence = Sequence([item])
        def two_patients():
            self.image(change=change)
            self.image('002', change=change, PatientName='ROE^RICHARD', PatientID='7654321')
        frame = other
        two_patients()
        with self.assertRaisesRegex(engine.BatchError, 'frame of reference'):
            self.run_batch()
        frame = atlas
        two_patients()
        self.run_batch()
        for patient in ('001', '002'):
            self.assertEqual(self.published(patient)[0].FrameOfReferenceUID, atlas)
        self.assertNotEqual(self.published()[0].ReferencedImageSequence[0].ReferencedSOPInstanceUID, other)

    def test_a_standard_uid_as_the_uid_of_the_file_itself_is_replaced(self):
        self.image(change=lambda ds: setattr(ds, 'StudyInstanceUID', '1.2.840.10008.1.4.1.1'))
        self.run_batch()
        self.assertNotEqual(self.published()[0].StudyInstanceUID, '1.2.840.10008.1.4.1.1')

    def test_private_groups_between_the_overlay_groups_are_no_overlay(self):
        def change(ds):
            ds.add_new(0x60010010, 'LO', 'INVENTED')
            ds.add_new(0x60011001, 'LO', 'SMITH')
        self.image(change=change)
        self.run_batch()
        self.assertFalse([element for element in self.published()[0] if element.tag.is_private])

    def test_the_acquisition_context_stays_empty(self):
        def change(ds):
            item = Dataset()
            item.TextValue = 'SMITH'
            ds.AcquisitionContextSequence = Sequence([item])
        self.image(change=change)
        self.run_batch()
        self.assertEqual(len(self.published()[0].AcquisitionContextSequence), 0)


if __name__ == '__main__':
    unittest.main()
