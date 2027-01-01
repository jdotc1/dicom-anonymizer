"""Damaged, cut and empty inputs are refused; whole ones are not. All inputs are synthetic."""
import copy
import errno
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pydicom
from pydicom.dataset import Dataset
from pydicom.encaps import encapsulate
from pydicom.sequence import Sequence
from pydicom.uid import (CTImageStorage, DeflatedExplicitVRLittleEndian, EnhancedMRImageStorage, ExplicitVRBigEndian,
                         ExplicitVRLittleEndian, ImplicitVRLittleEndian, MRImageStorage, MRSpectroscopyStorage,
                         RLELossless, SecondaryCaptureImageStorage)

from test_engine import engine, make_dicom

IMAGES = {
    'explicit little endian': {},
    'implicit little endian': {'syntax': ImplicitVRLittleEndian},
    'explicit big endian': {'syntax': ExplicitVRBigEndian},
    'deflated': {'syntax': DeflatedExplicitVRLittleEndian},
    'explicit, undefined lengths': {'undefined': True},
    'implicit, undefined lengths': {'syntax': ImplicitVRLittleEndian, 'undefined': True},
    'big endian, undefined lengths': {'syntax': ExplicitVRBigEndian, 'undefined': True},
    'deflated, undefined lengths': {'syntax': DeflatedExplicitVRLittleEndian, 'undefined': True},
}
COMPRESSED = {
    'RLE with offset table': {'syntax': RLELossless, 'offset_table': True},
    'RLE without offset table': {'syntax': RLELossless, 'offset_table': False},
}
STRUCTURES = {
    'structure set': {'structure': True},
    'structure set, undefined lengths': {'structure': True, 'undefined': True},
    'structure set, implicit': {'structure': True, 'syntax': ImplicitVRLittleEndian},
}
ENCODINGS = {**IMAGES, **COMPRESSED, **STRUCTURES}


# Two segments of four bytes, which stand as they are: 2 x 2 pixels of 16 bits.
RLE_FRAME = struct.pack('<16I', 2, 64, 70, *[0] * 13) + b'\x03\1\2\3\4\0' + b'\x03\5\6\7\x08\0'


def encoded(ds):
    buffer = io.BytesIO()
    pydicom.dcmwrite(buffer, ds, enforce_file_format=True)
    return buffer.getvalue()


def deflate_padding(blob):
    """Offsets at which only the byte that evens out a finished deflate stream is lost."""
    meta_length = pydicom.dcmread(io.BytesIO(blob)).file_meta.FileMetaInformationGroupLength
    stream = zlib.decompressobj(-zlib.MAX_WBITS)
    stream.decompress(blob[132 + 12 + meta_length:])
    return [len(blob) - 1] if stream.eof and stream.unused_data == b'\0' else []


def verdict(blob):
    """None if the bytes are accepted as a whole file, otherwise the kind of FileProblem."""
    try:
        engine.validate(engine._read_dataset(engine._InputStream(io.BytesIO(blob))))
    except engine.FileProblem as problem:
        return problem.kind
    return None


class IncompleteFileCase(unittest.TestCase):
    def setUp(self):
        # Every test module that loads its own engine wraps pydicom's item reader again, and a wrapper raises the error of its
        # own copy. Only the wrapper of the engine under test may be in place, around the reader of pydicom itself.
        original = engine._read_sequence_item
        while '_read' in (original.__kwdefaults__ or {}):
            original = original.__kwdefaults__['_read']
        for isolated in (patch.dict(engine._read_sequence_item.__kwdefaults__, _read=original),
                         patch.object(pydicom.filereader, 'read_sequence_item', engine._read_sequence_item)):
            isolated.start()
            self.addCleanup(isolated.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / 'input'; self.source.mkdir()
        self.output = self.root / 'output'

    def tearDown(self):
        self.tmp.cleanup()

    def dataset(self, syntax=ExplicitVRLittleEndian, undefined=False, structure=False, offset_table=None):
        ds = make_dicom(self.root / 'fixtures' / '00001' / 'a.dcm', study='2.25.11', series='2.25.12', sop='2.25.13',
                        ref='2.25.14' if structure else None, frame='2.25.15')
        ds.file_meta.TransferSyntaxUID = syntax
        if structure:
            contour = Dataset()
            contour.ContourGeometricType = 'CLOSED_PLANAR'
            contour.NumberOfContourPoints = 3
            contour.ContourData = [1, 2, 3, 4, 5, 6, 7, 8, 9]
            roi = Dataset()
            roi.ReferencedROINumber = 1
            roi.ContourSequence = Sequence([contour])
            ds.ROIContourSequence = Sequence([roi])
            observation = Dataset()
            observation.ObservationNumber = observation.ReferencedROINumber = 1
            observation.RTROIInterpretedType = observation.ROIInterpreter = ''
            ds.RTROIObservationsSequence = Sequence([observation])
        if offset_table is not None:
            ds.PixelData = encapsulate([RLE_FRAME], has_bot=offset_table)
            ds['PixelData'].VR = 'OB'
            ds['PixelData'].is_undefined_length = True
        if undefined:
            for element in ds.iterall():
                if element.VR == 'SQ':
                    element.is_undefined_length = True
                    for item in element.value:
                        item.is_undefined_length_sequence_item = True
        return ds

    def read(self, blob):
        path = self.root / 'one.dcm'
        path.write_bytes(blob)
        ds = engine.checked_read(path)
        engine.validate(ds)
        return ds

    def kind_of(self, ds_or_blob):
        blob = ds_or_blob if isinstance(ds_or_blob, bytes) else encoded(ds_or_blob)
        with self.assertRaises(engine.FileProblem) as caught:
            self.read(blob)
        return caught.exception.kind


class WholeFileTests(IncompleteFileCase):
    def test_every_encoding_is_accepted(self):
        for name, options in ENCODINGS.items():
            with self.subTest(name):
                ds = self.dataset(**options)
                self.assertEqual(self.read(encoded(ds)).SOPInstanceUID, ds.SOPInstanceUID)

    def test_trailing_zero_padding_is_accepted(self):
        for name, options in ENCODINGS.items():
            blob = encoded(self.dataset(**options))
            for size in (*range(1, 8), 64):
                with self.subTest(name, size=size):
                    self.read(blob + b'\0' * size)

    def test_zeros_after_a_structure_set_without_its_last_required_part_are_not_padding(self):
        for name, options in STRUCTURES.items():
            with self.subTest(name):
                ds = self.dataset(**options)
                del ds.RTROIObservationsSequence
                blob = encoded(ds)
                self.read(blob)
                self.read(blob + bytes(6))
                self.assertEqual(self.kind_of(blob + bytes(64)), 'incomplete')

    def test_empty_sequence_items_are_accepted(self):
        for undefined in (False, True):
            with self.subTest(undefined=undefined):
                ds = self.dataset(structure=True, undefined=undefined)
                ds.ROIContourSequence.append(Dataset())
                ds.ROIContourSequence[-1].is_undefined_length_sequence_item = undefined
                self.assertEqual(len(self.read(encoded(ds)).ROIContourSequence), 2)

    def test_empty_numeric_elements_are_accepted(self):
        for syntax in (ExplicitVRLittleEndian, ImplicitVRLittleEndian):
            with self.subTest(syntax.name):
                ds = self.dataset(syntax)
                ds.SeriesNumber = None
                ds.SliceThickness = None
                ds.SmallestImagePixelValue = None
                ds.SliceLocation = ''
                self.read(encoded(ds))

    def test_longer_pixel_data_than_needed_is_accepted(self):
        ds = self.dataset()
        ds.PixelData = bytes(64)
        self.read(encoded(ds))


class CutFileTests(IncompleteFileCase):
    def accepted_cuts(self, blob):
        self.assertIsNone(verdict(blob))
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            return [size for size in range(132, len(blob)) if verdict(blob[:size]) is None]

    def test_no_cut_that_loses_data_of_an_uncompressed_image_is_accepted(self):
        for name, options in IMAGES.items():
            with self.subTest(name):
                blob = encoded(self.dataset(**options))
                deflated = options.get('syntax') == DeflatedExplicitVRLittleEndian
                self.assertEqual(self.accepted_cuts(blob), deflate_padding(blob) if deflated else [])

    def test_compressed_image_may_only_lose_the_length_of_the_final_delimiter(self):
        for name, options in COMPRESSED.items():
            with self.subTest(name):
                blob = encoded(self.dataset(**options))
                self.assertEqual(blob[-8:], b'\xfe\xff\xdd\xe0\0\0\0\0')
                self.assertEqual(self.accepted_cuts(blob), list(range(len(blob) - 4, len(blob))))

    def test_structure_set_is_accepted_only_when_cut_between_top_level_elements(self):
        for name, options in STRUCTURES.items():
            with self.subTest(name):
                ds = self.dataset(**options)
                boundaries = []
                # From the last of the four UIDs on, a shorter structure set cannot be told from a whole one.
                for last in [tag for tag in sorted(ds.keys()) if tag >= 0x0020000E][:-1]:
                    shorter = copy.deepcopy(ds)
                    for tag in [tag for tag in shorter.keys() if tag > last]:
                        del shorter[tag]
                    boundaries.append(len(encoded(shorter)))
                self.assertGreater(len(boundaries), 1)
                self.assertEqual(self.accepted_cuts(encoded(ds)), boundaries)

    def assert_cut_is_incomplete(self, blob, size):
        self.assertEqual(self.kind_of(blob[:size]), 'incomplete')

    def test_cut_inside_pixel_data_is_incomplete(self):
        blob = encoded(self.dataset())
        self.assert_cut_is_incomplete(blob, len(blob) - 3)

    def test_cut_inside_compressed_data_is_incomplete_even_where_pixels_are_optional(self):
        for sop_class in (MRImageStorage, SecondaryCaptureImageStorage):
            with self.subTest(sop_class.name):
                ds = self.dataset(RLELossless, offset_table=True)
                ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = sop_class
                blob = encoded(ds)
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    self.assert_cut_is_incomplete(blob, len(blob) - 12)

    def test_cut_inside_a_nested_item_is_incomplete(self):
        for undefined in (False, True):
            with self.subTest(undefined=undefined):
                blob = encoded(self.dataset(undefined=undefined))
                self.assert_cut_is_incomplete(blob, blob.index(b'Nested^Identity') + 6)

    def test_cut_inside_an_element_header_is_incomplete(self):
        blob = encoded(self.dataset())
        header = blob.index(b'\xe0\x7f\x10\x00OW')
        for part in (1, 4, 7, 11):
            with self.subTest(part=part):
                self.assert_cut_is_incomplete(blob, header + part)

    def test_cut_inside_each_required_uid_is_incomplete(self):
        blob = encoded(self.dataset())
        for name, tag in (('class', b'\x08\x00\x16\x00UI'), ('instance', b'\x08\x00\x18\x00UI'),
                          ('study', b'\x20\x00\x0d\x00UI'), ('series', b'\x20\x00\x0e\x00UI')):
            with self.subTest(name):
                self.assert_cut_is_incomplete(blob, blob.index(tag) + 8 + 3)


    def test_nested_value_shorter_than_declared_is_incomplete(self):
        blob = encoded(self.dataset(structure=True))
        header = b'\x06\x30\xa6\x00PN'
        self.assertTrue(blob.endswith(header + b'\0\0'))
        self.assertEqual(self.kind_of(blob[:-2] + b'\xc8\0'), 'incomplete')


class ZeroFilledTests(IncompleteFileCase):
    """An interrupted copy can leave a file of full size in which everything after some point is zero."""
    def accepted_fills(self, blob):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            return [at for at in range(132, len(blob)) if any(blob[at:]) and verdict(blob[:at] + bytes(len(blob) - at)) is None]

    def test_structure_set_that_ends_in_zeros_is_accepted_only_within_its_last_elements(self):
        for name, options in STRUCTURES.items():
            with self.subTest(name):
                blob = encoded(self.dataset(**options))
                self.assertGreater(min(self.accepted_fills(blob), default=len(blob)), len(blob) - 16)

    def test_gap_of_zeros_in_a_structure_set_is_found(self):
        ds = self.dataset(structure=True)
        contour = ds.ROIContourSequence[0].ContourSequence[0]
        contour.ContourData = list(range(300))
        contour.NumberOfContourPoints = 100
        ds.ROIContourSequence[0].ContourSequence = Sequence([contour, copy.deepcopy(contour), copy.deepcopy(contour)])
        blob = encoded(ds)
        for at in range(blob.index(b'\x20\x00\x0e\x00UI') + 40, len(blob) - 600, 61):
            with self.subTest(at=at):
                self.assertEqual(self.kind_of(blob[:at] + bytes(512) + blob[at + 512:]), 'incomplete')

    def test_gap_of_zeros_before_further_elements_is_found(self):
        blob = encoded(self.dataset())
        frame = blob.index(b'\x20\x00\x52\x00UI')
        self.assertEqual(self.kind_of(blob[:frame] + bytes(64) + blob[frame:]), 'incomplete')

    def test_compressed_and_deflated_images_that_end_in_zeros_are_refused(self):
        for name, options in {**COMPRESSED, 'deflated': IMAGES['deflated']}.items():
            with self.subTest(name):
                self.assertEqual(self.accepted_fills(encoded(self.dataset(**options))), [])

    def test_uncompressed_image_that_ends_in_zeros_cannot_be_told_from_black_rows(self):
        blob = encoded(self.dataset())
        pixels = blob.index(b'\xe0\x7f\x10\x00OW') + 12
        accepted = self.accepted_fills(blob)
        self.assertEqual([at for at in accepted if at >= pixels], list(range(pixels, len(blob) - 1)))
        self.assertGreater(min(accepted), pixels - 12)


class EssentialNumberTests(IncompleteFileCase):
    def with_value(self, keyword, value):
        ds = self.dataset(structure=keyword == 'ContourData')
        target = ds.ROIContourSequence[0].ContourSequence[0] if keyword == 'ContourData' else ds
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            target[keyword] = pydicom.DataElement(pydicom.datadict.tag_for_keyword(keyword), 'LO', value)
        blob, tag = encoded(ds), pydicom.datadict.tag_for_keyword(keyword)
        header = (tag >> 16).to_bytes(2, 'little') + (tag & 0xFFFF).to_bytes(2, 'little')
        self.assertEqual(blob.count(header + b'LO'), 1)
        return blob.replace(header + b'LO', header + b'DS')

    def test_geometry_and_dose_scaling_are_essential(self):
        self.assertEqual(engine.ESSENTIAL_NUMBERS, {
            'ImagePositionPatient', 'ImageOrientationPatient', 'PixelSpacing', 'ContourData', 'GridFrameOffsetVector',
            'DoseGridScaling', 'LeafJawPositions'})

    def test_unreadable_coordinates_stop_the_file(self):
        for keyword in sorted(engine.ESSENTIAL_NUMBERS):
            for value in ('PLANTED', ['1.5', 'PLANTED', '2.5'], ['1.5', '1.#QNAN', '2.5'], ['1.5', '2.5.5', '3.5'],
                          ['1.5', '', '2.5'], ['1.5', ' ', '2.5'], 'nan', ['1.5', '-inf'], '1e400', ['1_000', '2.5']):
                with self.subTest(keyword=keyword, value=value):
                    self.assertEqual(self.kind_of(self.with_value(keyword, value)), 'unreadable')

    def test_readable_and_empty_coordinates_are_accepted(self):
        for keyword in sorted(engine.ESSENTIAL_NUMBERS):
            for value in ('', ['1.5', '-2.5e-1', '+3'], ['1,5', '2,5'], ['1.5', '2.5', '']):
                with self.subTest(keyword=keyword, value=value):
                    self.read(self.with_value(keyword, value))

    def test_other_unreadable_numbers_do_not_stop_the_file(self):
        self.read(self.with_value('PatientWeight', '70 kg'))


class PayloadTests(IncompleteFileCase):
    def of_class(self, sop_class):
        ds = self.dataset()
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = sop_class
        if sop_class == CTImageStorage:
            ds.Modality = 'CT'
        return ds

    def test_image_objects_need_their_data(self):
        for sop_class, tag, vr in ((CTImageStorage, 0x7FE00010, 'OW'), (MRImageStorage, 0x7FE00010, 'OW'),
                                   (EnhancedMRImageStorage, 0x7FE00010, 'OW'), (MRSpectroscopyStorage, 0x56000020, 'OF')):
            ds = self.of_class(sop_class)
            del ds.PixelData
            with self.subTest(sop_class.name, data='missing'):
                self.assertEqual(self.kind_of(ds), 'no_image')
            for data, declared, value in (('empty', vr, b''), ('text', 'LO', 'not an image')):
                ds.add_new(tag, declared, value)
                with self.subTest(sop_class.name, data=data):
                    self.assertEqual(self.kind_of(ds), 'no_image')
            ds.add_new(tag, vr, bytes(8))
            with self.subTest(sop_class.name, data='present'):
                self.read(encoded(ds))

    def test_other_objects_without_pixels(self):
        for sop_class, rows, kind in ((pydicom.uid.UID('1.2.826.0.1.3680043.10.999.1'), True, 'raw_data'),
                                      (SecondaryCaptureImageStorage, True, 'no_image'), (SecondaryCaptureImageStorage, False, 'no_image')):
            with self.subTest(sop_class.name, rows=rows):
                ds = self.of_class(sop_class)
                del ds.PixelData
                if not rows:
                    del ds.Rows
                ds.BurnedInAnnotation = 'NO'
                self.assertEqual(self.kind_of(ds), kind)

    def sized(self, length, rows=3, columns=3, samples=1, bits=8, frames=None, photometric='MONOCHROME2'):
        ds = self.dataset()
        ds.Rows, ds.Columns, ds.SamplesPerPixel, ds.BitsAllocated = rows, columns, samples, bits
        ds.PhotometricInterpretation = photometric
        if frames:
            ds.NumberOfFrames = frames
        # Set in memory: a written file would pad an odd length.
        ds.PixelData = bytes(length)
        return ds

    def test_uncompressed_data_must_fill_the_dimensions(self):
        cases = {
            '1 bit': (5, {'rows': 5, 'columns': 8, 'bits': 1}),
            '1 bit, partly used last byte': (4, {'rows': 5, 'columns': 5, 'bits': 1}),
            '8 bit': (9, {}),
            '16 bit': (18, {'bits': 16}),
            'frames': (27, {'frames': 3}),
            'three samples': (24, {'rows': 2, 'columns': 4, 'samples': 3, 'photometric': 'RGB'}),
            'YBR_FULL_422': (16, {'rows': 2, 'columns': 4, 'samples': 3, 'photometric': 'YBR_FULL_422'}),
        }
        for name, (needed, shape) in cases.items():
            with self.subTest(name):
                engine.validate(self.sized(needed, **shape))
                with self.assertRaises(engine.FileProblem) as caught:
                    engine.validate(self.sized(needed - 1, **shape))
                self.assertEqual(caught.exception.kind, 'incomplete')

    def test_a_missing_frame_in_a_file_is_incomplete(self):
        ds = self.dataset()
        ds.NumberOfFrames = 3
        ds.PixelData = bytes(16)
        self.assertEqual(self.kind_of(ds), 'incomplete')
        ds.PixelData = bytes(24)
        self.read(encoded(ds))

    def test_length_is_not_checked_without_usable_dimensions(self):
        for name, rows in (('empty', None), ('two values', [2, 2]), ('missing', 'delete')):
            with self.subTest(name):
                ds = self.dataset()
                ds.PixelData = bytes(2)
                if rows == 'delete':
                    del ds.Rows
                else:
                    ds.Rows = rows
                self.read(encoded(ds))

    def test_compressed_data_that_ends_before_the_image_does(self):
        ds = self.dataset(RLELossless, offset_table=True)
        ds.Rows = ds.Columns = 512
        self.assertEqual(self.kind_of(ds), 'no_image')


class CheckPointTests(IncompleteFileCase):
    def add(self, name):
        path = self.source / '00001' / name
        make_dicom(path, identity='40417719')
        return path

    def cut_batch(self):
        self.add('IM0001.dcm')
        path = self.add('IM0002.dcm')
        path.write_bytes(path.read_bytes()[:-3])
        self.add('IM0003.dcm')

    def assert_no_output(self):
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('.dicom-batch-*')), [])

    def assert_names_the_cut_file(self, error):
        self.assertIn('1 file is incomplete: 00001/IM0002.dcm', str(error))
        self.assertEqual(error.blocked['blocked_files'], {'incomplete': 1})
        self.assertNotIn('40417719', str(error))

    def test_scan_names_the_cut_file(self):
        self.cut_batch()
        with self.assertRaises(engine.BatchError) as caught:
            engine.scan(self.source)
        self.assert_names_the_cut_file(caught.exception)
        self.assert_no_output()

    def test_run_stops_before_creating_the_output(self):
        self.cut_batch()
        with patch.object(engine.tempfile, 'mkdtemp', wraps=tempfile.mkdtemp) as staging:
            with self.assertRaises(engine.BatchError) as caught:
                engine.run(self.source, self.output, progress=lambda *a, **k: None)
        staging.assert_not_called()
        self.assert_names_the_cut_file(caught.exception)
        self.assert_no_output()

    def test_staged_file_cut_before_the_self_audit_blocks_publication(self):
        self.add('IM0001.dcm')
        original = engine.self_audit

        def cut_then_audit(staging, written, *args, **kwargs):
            path = written[0][0]
            path.write_bytes(path.read_bytes()[:-3])
            return original(staging, written, *args, **kwargs)

        with patch.object(engine, 'self_audit', cut_then_audit):
            with self.assertRaises(engine.BatchError) as caught:
                engine.run(self.source, self.output, progress=lambda *a, **k: None)
        self.assertEqual(str(caught.exception), 'A staged output file could not be re-read for the self-audit. No output was published.')
        self.assertNotIsInstance(caught.exception, engine.FileProblem)
        self.assert_no_output()


class NestingTests(IncompleteFileCase):
    def nested(self, depth, undefined=False, name='a.dcm'):
        """A file with `depth` sequences inside one another, written as bytes: pydicom cannot write one that is very deep."""
        ds = self.dataset()
        ds.ReferencedImageSequence = Sequence([Dataset()])
        blob = encoded(ds)
        start = blob.index(struct.pack('<HH2s', 8, 0x1140, b'SQ'))
        end = start + 12 + struct.unpack('<I', blob[start + 8:start + 12])[0]
        element = lambda length: struct.pack('<HH2sHI', 8, 0x1140, b'SQ', 0, length)
        item = lambda length: struct.pack('<HHI', 0xFFFE, 0xE000, length)
        if undefined:
            sequences = ((element(0xFFFFFFFF) + item(0xFFFFFFFF)) * depth +
                         (struct.pack('<HHI', 0xFFFE, 0xE00D, 0) + struct.pack('<HHI', 0xFFFE, 0xE0DD, 0)) * depth)
        else:
            heads, size = [], 0
            for _ in range(depth):
                heads.append(element(size + 8) + item(size))
                size += 20
            sequences = b''.join(reversed(heads))
        path = self.source / '00001' / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(blob[:start] + sequences + blob[end:])
        return path

    def test_the_limit_of_nesting_is_accepted(self):
        for undefined in (False, True):
            with self.subTest(undefined=undefined):
                engine.validate(engine.checked_read(self.nested(engine.MAX_NESTING, undefined)))

    def test_an_error_at_the_limit_of_nesting_stays_small(self):
        ds = engine.checked_read(self.nested(engine.MAX_NESTING))
        item = ds
        while 'ReferencedImageSequence' in item:
            item = item.ReferencedImageSequence[0]
        item.add_new(0x00280010, 'US', 70000)               # does not fit, so that writing fails
        with self.assertRaises(Exception) as caught:
            ds.save_as(self.root / 'out.dcm', enforce_file_format=True)
        self.assertLess(len(str(caught.exception)), 1000)
        with self.assertRaises(ZeroDivisionError) as caught:
            ds.walk(lambda dataset, element: 1 // (element.tag != 0x00280010))
        self.assertLess(len(str(caught.exception)), 1000)

    def test_a_failure_whose_file_cannot_be_named_still_removes_the_staging_folder(self):
        self.nested(1)
        with patch.object(engine, 'clean', side_effect=ValueError('synthetic')), \
                patch.object(engine.FolderConflicts, 'file_path', side_effect=PermissionError('synthetic')):
            with self.assertRaises(engine.BatchError) as caught:
                engine.run(self.source, self.output, progress=lambda *a, **k: None)
        self.assertEqual(str(caught.exception), engine.PROCESSING_FAILURE)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('.dicom-batch-*')), [])

    def test_deeper_nesting_is_an_unreadable_file_in_the_scan(self):
        # 65 is one too many; pydicom itself gives up on some hundreds of undefined length.
        for depth, undefined in ((65, False), (65, True), (400, False), (5000, True)):
            with self.subTest(depth=depth, undefined=undefined):
                self.nested(depth, undefined)
                with self.assertRaises(engine.BatchError) as caught:
                    engine.scan(self.source)
                self.assertEqual(caught.exception.blocked['blocked_files'], {'unreadable': 1})

    def test_a_deep_file_without_preamble_and_suffix_is_not_passed_over(self):
        path = self.nested(5000, True, 'IM1')
        data = path.read_bytes()
        path.write_bytes(data[144 + struct.unpack('<I', data[140:144])[0]:])
        with self.assertRaises(engine.BatchError) as caught:
            engine.scan(self.source)
        self.assertEqual(sum(caught.exception.blocked['blocked_files'].values()), 1)

    def test_the_header_of_a_damaged_file_is_not_kept_if_it_is_too_deep(self):
        path = self.nested(65)
        with path.open('rb') as stream:
            self.assertIsNone(engine._read_header_part(stream))


class ReadFailureTests(IncompleteFileCase):
    def read_failing_with(self, failure):
        path = self.root / 'one.dcm'
        path.write_bytes(encoded(self.dataset()))
        original, pending = engine._InputStream.read, [failure]

        def read(stream, size=-1):
            # Fail once, inside the dataset, after the file has been recognised.
            if pending and stream.tell() > 300:
                raise pending.pop()
            return original(stream, size)

        with patch.object(engine._InputStream, 'read', read):
            with self.assertRaises(engine.BatchError) as caught:
                engine.checked_read(path)
        return caught.exception

    def test_storage_error_is_not_blamed_on_the_file(self):
        error = self.read_failing_with(OSError(errno.EIO, 'synthetic'))
        self.assertEqual(str(error), 'Input files cannot be read. Check permissions and available local storage.')
        self.assertNotIsInstance(error, engine.FileProblem)

    def test_error_without_errno_is_blamed_on_the_file(self):
        self.assertIsInstance(self.read_failing_with(OSError('synthetic')), engine.FileProblem)

    def test_cancellation_passes_through(self):
        cancelled = engine.BatchError(engine.CANCELLED, cancelled=True)
        self.assertIs(self.read_failing_with(cancelled), cancelled)

    def test_returned_dataset_keeps_its_path_and_no_stream(self):
        ds = self.read(encoded(self.dataset()))
        self.assertEqual(ds.filename, str(self.root / 'one.dcm'))
        self.assertIsNone(ds.buffer)
        with warnings.catch_warnings():
            warnings.simplefilter('error')
            duplicate = copy.deepcopy(ds)
        self.assertEqual(duplicate.PixelData, ds.PixelData)


if __name__ == '__main__':
    unittest.main()
