"""The retention policy: only listed short text and binary values stay, a declared VR cannot widen what is
kept, and the runtime audit rejects what the policy would not publish. All values are synthetic."""
from io import BytesIO
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import pydicom
from pydicom.datadict import DicomDictionary, dictionary_VR, keyword_for_tag, tag_for_keyword
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import CTImageStorage, ExplicitVRBigEndian, ExplicitVRLittleEndian, ImplicitVRLittleEndian, MRImageStorage

from test_engine import ENGINE, engine, make_dicom

PATIENT = '00042'
TEXT_VRS = ('LO', 'SH', 'UC')
ALL_VRS = ('AE', 'AS', 'AT', 'CS', 'DA', 'DS', 'DT', 'FD', 'FL', 'IS', 'LO', 'LT', 'OB', 'OD', 'OF', 'OL', 'OV', 'OW',
           'PN', 'SH', 'SL', 'SQ', 'SS', 'ST', 'SV', 'TM', 'UC', 'UI', 'UL', 'UN', 'UR', 'US', 'UT', 'UV')
LONG_LENGTH_VRS = {'OB', 'OD', 'OF', 'OL', 'OV', 'OW', 'SQ', 'SV', 'UC', 'UN', 'UR', 'UT', 'UV'}
FIXED_WIDTH_VRS = ('AT', 'FD', 'FL', 'SL', 'SS', 'SV', 'UL', 'US', 'UV')


def raw(tag, vr, value):
    """One explicit VR little endian element with exactly these bytes, whether or not they suit the VR."""
    if len(value) % 2:
        value += b'\0' if vr in ('UI', 'OB', 'UN') else b' '
    head = struct.pack('<HH', tag >> 16, tag & 0xFFFF) + vr.encode('ascii')
    if vr in LONG_LENGTH_VRS:
        return head + struct.pack('<HI', 0, len(value)) + value
    return head + struct.pack('<H', len(value)) + value


def file_prefix():
    meta = FileMetaDataset()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.MediaStorageSOPClassUID = MRImageStorage
    meta.MediaStorageSOPInstanceUID = '2.25.1'
    stream = BytesIO()
    FileDataset('', {}, file_meta=meta, preamble=b'\0' * 128).save_as(stream, enforce_file_format=True)
    return stream.getvalue()


PREFIX = file_prefix()


def read_raw(*elements):
    ds = pydicom.dcmread(BytesIO(PREFIX + b''.join(elements)))
    list(ds.iterall())
    return ds


def cleaned(tag, vr, value, nested=False):
    """The attribute after clean(), alone at top level or one level down in a kept sequence; None if removed."""
    inner = outer = Dataset()
    inner.add(DataElement(tag, vr, value))
    if nested:
        outer = Dataset()
        outer.PixelMeasuresSequence = Sequence([inner])
    engine.clean(outer, PATIENT, {})
    return inner.get(tag)


def public_attributes():
    return [(tag, entry[0]) for tag, entry in sorted(DicomDictionary.items()) if 8 <= tag >> 16 < 0xFFFE]


def texts(element):
    """Every string or byte value an element holds, items included."""
    if element.VR == 'SQ':
        return [text for item in element.value for child in item for text in texts(child)]
    values = element.value if isinstance(element.value, (list, pydicom.multival.MultiValue)) else [element.value]
    return [v.decode('latin-1') if isinstance(v, bytes) else str(v) for v in values]


class RetainedListTests(unittest.TestCase):
    def test_short_text_survives_only_on_the_retained_list(self):
        self.assertEqual(len(engine.RETAINED_TEXT_TAGS), 55)
        fixed = {tag_for_keyword(keyword): value for keyword, value in {
            'PatientID': PATIENT, 'StructureSetLabel': 'Structures', 'RTPlanLabel': 'Plan', 'ApplicatorID': 'REMOVED',
            'DeviceLabel': 'REMOVED', 'EntityLongLabel': 'REMOVED', 'GeneralAccessoryID': 'REMOVED',
            'PatientAdditionalPosition': 'REMOVED'}.items()}
        failures, checked = [], 0
        for tag, vr in public_attributes():
            if vr not in TEXT_VRS:
                continue
            checked += 1
            for nested in (False, True):
                element = cleaned(tag, vr, 'PLANTED', nested)
                value = None if element is None else element.value
                if tag in fixed:
                    ok = value == fixed[tag]
                elif tag in engine.RETAINED_TEXT_TAGS:
                    ok = value == 'PLANTED'
                else:
                    ok = value in (None, '')
                if not ok:
                    failures.append((hex(tag), keyword_for_tag(tag), nested, value))
        self.assertGreater(checked, 400)
        self.assertEqual(failures, [])

    def test_binary_values_survive_only_on_the_retained_list(self):
        self.assertEqual(len(engine.RETAINED_BINARY_TAGS), 18)
        failures, checked = [], 0
        for tag, vr in public_attributes():
            binary = [v for v in vr.split(' or ') if v in ('OB', 'OD', 'OF', 'OL', 'OV', 'OW')]
            if not binary:
                continue
            checked += 1
            for nested in (False, True):
                element = cleaned(tag, binary[-1], b'PLANTED!', nested)
                kept = element is not None and element.value == b'PLANTED!'
                if not (kept if tag in engine.RETAINED_BINARY_TAGS else element is None):
                    failures.append((hex(tag), keyword_for_tag(tag), nested, element))
        self.assertGreater(checked, 80)
        self.assertEqual(failures, [])

    def test_document_and_report_name_exactly_the_retained_text(self):
        kept = {keyword_for_tag(tag) for tag in engine.RETAINED_TEXT_TAGS}
        page = (ENGINE.parents[1] / 'docs' / 'DATA-HANDLING.md').read_text()
        section = page.split('\n## Short text\n')[1].split('\n## ')[0]
        listed = [name for line in section.splitlines() if line.startswith('- ')
                  for name in line.split(': ', 1)[1].rstrip('.').split(', ')]
        self.assertEqual(sorted(listed), sorted(kept))
        self.assertIn(f'only for the {len(kept)} attributes below', section)
        report = engine.audit_coverage({'result': 'passed', 'files_audited': 1}, 1)
        self.assertEqual(sorted(report['retained_content']['dicom_attributes']), sorted(kept))


# At least one attribute for every dictionary VR, plus one from each explicit table.
MATRIX = (
    'SeriesDescription', 'CodeValue', 'Manufacturer', 'LongCodeValue', 'PatientName', 'PatientID', 'PatientAge',
    'StudyDate', 'StudyTime', 'AcquisitionDateTime', 'RetrieveAETitle', 'SOPInstanceUID', 'FrameOfReferenceUID',
    'SOPClassUID', 'CodingSchemeUID', 'ImageType', 'Modality', 'InstanceNumber', 'PixelSpacing', 'Rows',
    'DimensionIndexPointer', 'TimeRange', 'RecommendedDisplayFrameRateInFloat', 'ReferencePixelX0',
    'TagAngleSecondAxis', 'SelectorSVValue', 'FileOffsetInContainer', 'TotalNumberOfFramesInConcatenation',
    'ReferencedImageSequence', 'ReferencedPatientSequence', 'RecordKey', 'PixelData', 'DoubleFloatPixelData',
    'SpectroscopyData', 'LongPrimitivePointIndexList', 'ExtendedOffsetTable', 'RedPaletteColorLookupTableData',
    'LUTData', 'SmallestImagePixelValue', 'GrayLookupTableData', 'SelectorUNValue', 'CodingSchemeURL',
    'PrivateDataElementDescription', 'ExtendedCodeMeaning', 'CodingSchemeName', 'StudyDescription', 'PatientComments',
    'StructureSetLabel', 'RTPlanLabel', 'MakerNote', 'BurnedInAnnotation', 'ReferringPhysicianName',
)
# Planted value and the text whose presence in the output means it survived.
PLANTS = (('QZPLANTEDQZ^NAME', 'QZPLANT'), ('2.25.7777777777771', '7777777777771'), ('123Y', '123Y'))


def holds_numbers(tag):
    return bool(engine.NUMERIC_VRS & set(dictionary_VR(tag).split(' or ')))


class WrongDeclaredVrTests(unittest.TestCase):
    def test_matrix_covers_every_dictionary_vr(self):
        wanted = {v for _tag, vr in public_attributes() for v in vr.split(' or ')}
        covered = {v for keyword in MATRIX for v in dictionary_VR(tag_for_keyword(keyword)).split(' or ')}
        self.assertEqual(sorted(wanted - covered - {'NONE'}), [])

    def test_planted_values_do_not_survive_under_any_declared_vr(self):
        leaks, rejected, carried, refused, total, visible, kept = [], [], [], 0, 0, 0, set()
        for keyword in MATRIX:
            tag = tag_for_keyword(keyword)
            for vr in ALL_VRS:
                for planted, marker in PLANTS:
                    total += 1
                    value = planted.encode('ascii')
                    if vr == 'SQ':
                        inner = raw(0x00181401, 'LO', value)
                        value = struct.pack('<HHI', 0xFFFE, 0xE000, len(inner)) + inner
                    else:
                        value = value.ljust((len(value) + 7) // 8 * 8, b'\0' if vr == 'UI' else b' ')
                    try:
                        ds = read_raw(raw(tag, vr, value))
                        read_vr = ds[tag].VR
                    except Exception:
                        refused += 1
                        continue
                    visible += any(marker in text for text in texts(ds[tag]))
                    engine.clean(ds, PATIENT, {})
                    # Fixed-width numbers hide text from texts(), so look at the written bytes as well.
                    if tag in ds and ds[tag].VR in FIXED_WIDTH_VRS:
                        stream = BytesIO()
                        ds.save_as(stream, implicit_vr=False, little_endian=True)
                        if marker.encode('ascii') in stream.getvalue()[132:]:
                            carried.append((keyword, ds[tag].VR))
                    for element in ds.iterall():
                        if not engine.publishable(element, PATIENT):
                            rejected.append((keyword, vr, marker, element.VR))
                    if tag not in ds or not any(marker in text for text in texts(ds[tag])):
                        continue
                    kept.add((keyword, read_vr, marker))
                    allowed = (
                        (tag in engine.RETAINED_TEXT_TAGS and read_vr in (*TEXT_VRS, 'CS')) or
                        (tag in engine.RETAINED_BINARY_TAGS and read_vr in ('OB', 'OD', 'OF', 'OL', 'OV', 'OW', 'US', 'SS')) or
                        (dictionary_VR(tag) == 'CS' and read_vr == 'CS') or
                        # A well-formed class or coding-scheme UID names a definition and is kept.
                        (keyword in ('SOPClassUID', 'CodingSchemeUID') and marker == PLANTS[1][1]))
                    if not allowed:
                        leaks.append((keyword, vr, read_vr, marker, ds[tag].VR))
        self.assertLess(refused, total // 10)
        # The sweep means something only if the plants were there to begin with and kept values show up.
        self.assertGreater(visible, total // 3)
        self.assertLessEqual({('SeriesDescription', 'LO', PLANTS[0][1]), ('Modality', 'CS', PLANTS[0][1]),
                              ('SOPClassUID', 'UI', PLANTS[1][1])}, kept)
        # One numeric VR in place of another is kept, bytes and all: only on number or retained binary attributes.
        self.assertEqual([(k, v) for k, v in carried
                          if not holds_numbers(tag_for_keyword(k))
                          and tag_for_keyword(k) not in engine.RETAINED_BINARY_TAGS], [])
        self.maxDiff = None
        self.assertEqual(rejected, [])
        self.assertEqual(leaks, [])

    def test_uid_date_or_telephone_number_in_a_number_attribute_is_emptied(self):
        tag = tag_for_keyword('InstanceNumber')
        for vr in ('IS', 'DS'):
            for value in (b'2.25.55555555555', b'1955-05-05', b'1955_05_05', b'555 555-5555', b'5.5.55'):
                with self.subTest(vr=vr, value=value):
                    ds = read_raw(raw(tag, vr, value))
                    self.assertIn('55', str(ds.InstanceNumber))
                    self.assertFalse(engine.publishable(ds[tag], PATIENT))
                    engine.clean(ds, PATIENT, {})
                    self.assertEqual((ds[tag].VR, str(ds[tag].value or '')), (vr, ''))


class NumberTests(unittest.TestCase):
    NUMBERS = (('SeriesNumber', 'IS'), ('InstanceNumber', 'IS'), ('SliceThickness', 'DS'), ('PixelSpacing', 'DS'))

    def test_text_in_number_attributes_is_emptied(self):
        for keyword, vr in self.NUMBERS:
            tag = tag_for_keyword(keyword)
            for value in (b'PLANTED^NAME', b'1\\PLANTED '):
                with self.subTest(keyword=keyword, value=value):
                    ds = read_raw(raw(tag, vr, value))
                    self.assertTrue(any('PLANTED' in text for text in texts(ds[tag])))
                    engine.clean(ds, PATIENT, {})
                    self.assertFalse(any('PLANTED' in text for text in texts(ds[tag])))
                    self.assertTrue(engine.publishable(ds[tag], PATIENT))

    def test_valid_and_empty_numbers_keep_their_exact_text(self):
        cases = [('SeriesNumber', 'IS', b'+007'), ('SliceThickness', 'DS', b'1.5000'), ('PixelSpacing', 'DS', b'0.50\\5.0e-1'),
                 ('InstanceNumber', 'IS', b''), ('ImagePositionPatient', 'DS', b''), ('SliceThickness', 'DS', b'1,5 ')]
        for keyword, vr, value in cases:
            with self.subTest(keyword=keyword, value=value):
                element = raw(tag_for_keyword(keyword), vr, value)
                ds = read_raw(element)
                engine.clean(ds, PATIENT, {})
                stream = BytesIO()
                ds.save_as(stream, implicit_vr=False, little_endian=True)
                self.assertTrue(stream.getvalue().endswith(element), stream.getvalue()[-40:])

    def test_another_numeric_vr_is_kept(self):
        tag = tag_for_keyword('TotalNumberOfFramesInConcatenation')
        element = cleaned(tag, 'US', 7)
        self.assertEqual((element.VR, element.value), ('US', 7))


class UidTests(unittest.TestCase):
    SOURCE = '2.25.55555555555'

    def mixed(self):
        data = self.SOURCE.encode('ascii')
        return read_raw(raw(0x00080018, 'UI', data), raw(0x0020000D, 'LO', data), raw(0x0020000E, 'CS', data),
                        raw(0x00200052, 'OB', data + b'\0'))

    def test_every_vr_maps_to_one_new_uid_written_as_ui(self):
        ds, uid_map = self.mixed(), {}
        engine.clean(ds, PATIENT, uid_map)
        self.assertEqual(list(uid_map), [self.SOURCE])
        for tag in (0x00080018, 0x0020000D, 0x0020000E, 0x00200052):
            self.assertEqual((ds[tag].VR, str(ds[tag].value)), ('UI', uid_map[self.SOURCE]))

    def test_multi_valued_uids_are_each_remapped(self):
        uid_map = {}
        element = cleaned(tag_for_keyword('RelatedFrameOfReferenceUID'), 'LO', ['2.25.11', '2.25.12'], nested=True)
        self.assertEqual(element.VR, 'UI')
        self.assertEqual(len(set(element.value)), 2)
        self.assertFalse({'2.25.11', '2.25.12'} & set(element.value))
        ds = Dataset()
        ds.FailedSOPInstanceUIDList = ['2.25.11', '2.25.12']
        engine.clean(ds, PATIENT, uid_map)
        self.assertEqual(list(ds.FailedSOPInstanceUIDList), [uid_map['2.25.11'], uid_map['2.25.12']])

    def test_invalid_preserved_uid_is_emptied_and_number_is_removed(self):
        item = Dataset()
        item.add(DataElement(0x00081150, 'UI', 'PLANTED-NAME'))
        item.add(DataElement(0x0020000E, 'US', 7))
        ds = Dataset()
        ds.ReferencedImageSequence = Sequence([item])
        engine.clean(ds, PATIENT, {})
        self.assertEqual(item.ReferencedSOPClassUID, '')
        self.assertNotIn(0x0020000E, item)

    def test_source_uids_are_found_under_other_vrs(self):
        for vr, value in (('LO', self.SOURCE), ('CS', self.SOURCE), ('OB', self.SOURCE.encode('ascii') + b'\0')):
            item = Dataset()
            item.add(DataElement(0x0020000E, vr, value))
            ds = Dataset()
            ds.ReferencedImageSequence = Sequence([item])
            self.assertEqual(engine.source_uids(ds, set()), {self.SOURCE}, vr)

    def test_shared_frame_declared_as_text_stops_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, output = root / 'input', root / 'output'
            make_dicom(source / '00001' / 'a.dcm', frame=self.SOURCE)
            path = source / '00002' / 'b.dcm'
            ds = make_dicom(path, identity='second-source-id', frame=self.SOURCE)
            ds[0x00200052] = DataElement(0x00200052, 'LO', self.SOURCE)
            ds.save_as(path, enforce_file_format=True)
            with self.assertRaises(engine.BatchError) as caught:
                engine.run(source, output, progress=lambda *a, **k: None)
            self.assertIn('00001 and 00002 contain files with the same patient frame of reference', str(caught.exception))
            self.assertFalse(output.exists())


class UnknownAndForeignTests(unittest.TestCase):
    def test_unknown_public_and_foreign_group_elements_are_removed(self):
        tags = (0x0008FFF0, 0x0028FFF0, 0x00000002, 0x00020013, 0x00041500, 0x00060010)
        item = Dataset()
        ds = Dataset()
        for target in (ds, item):
            for tag in tags:
                target.add(DataElement(tag, 'LO', 'PLANTED'))
        ds.PixelMeasuresSequence = Sequence([item])
        engine.clean(ds, PATIENT, {})
        self.assertEqual([tag for target in (ds, item) for tag in tags if tag in target], [])

    def test_registered_recent_attributes_survive(self):
        code, algorithm, reduction, ds = Dataset(), Dataset(), Dataset(), Dataset()
        code.CodeValue = '113100'
        algorithm.AlgorithmName = 'ReductionNet'
        algorithm.AlgorithmVersion = '2.1'
        reduction.MetalArtifactReductionApplied = 'YES'
        reduction.MetalArtifactReductionAlgorithmIdentificationSequence = Sequence([algorithm])
        ds.SensitiveContentCodeSequence = Sequence([code])
        ds.MetalArtifactReductionSequence = Sequence([reduction])
        ds.TotalNumberOfFramesInConcatenation = 12
        engine.clean(ds, PATIENT, {})
        self.assertEqual(ds[0x0008001D].value[0].CodeValue, '113100')
        kept = ds[0x00189390].value[0]
        self.assertEqual(kept[0x00189391].value, 'YES')
        self.assertEqual((kept[0x00189392].value[0].AlgorithmName, kept[0x00189392].value[0].AlgorithmVersion),
                         ('ReductionNet', '2.1'))
        self.assertEqual(ds[0x00209168].value, 12)


class AgeTests(unittest.TestCase):
    def test_ages_above_89_years_and_malformed_ages(self):
        cases = {'089Y': '089Y', '090Y': '090Y', '091Y': '090Y', '103Y': '090Y', '999D': '999D', '999W': '999W',
                 '999M': '999M', '45Y': '045Y', '': '', 'ABC': '', '12345': ''}
        for value, expected in cases.items():
            for vr in ('AS', 'LO'):
                with self.subTest(value=value, vr=vr):
                    element = cleaned(0x00101010, vr, value)
                    self.assertEqual((element.VR, element.value), ('AS', expected))
        self.assertEqual(cleaned(0x00101010, 'AS', ['095Y', '020Y']).value, '')


class MarkerTests(unittest.TestCase):
    def test_inherited_statements_are_replaced_in_the_output(self):
        inherited = 'Cleaned earlier at ' + ' '.join(('Riverbend', 'Hospital'))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, output = root / 'input', root / 'output'
            path = source / '00001' / 'a.dcm'
            ds = make_dicom(path)
            ds.PatientIdentityRemoved = 'NO'
            ds.DeidentificationMethod = inherited
            code, nested = Dataset(), Dataset()
            code.CodeValue = '113100'
            code.CodeMeaning = inherited
            ds.DeidentificationMethodCodeSequence = Sequence([code])
            ds.LongitudinalTemporalInformationModified = 'UNMODIFIED'
            nested.DeidentificationMethod = inherited
            ds.PixelMeasuresSequence = Sequence([nested])
            ds.save_as(path, enforce_file_format=True)
            engine.run(source, output, progress=lambda *a, **k: None)
            written, = output.rglob('*.dcm')
            out = pydicom.dcmread(written)
            self.assertEqual(out.PatientIdentityRemoved, 'YES')
            self.assertEqual(out.DeidentificationMethod,
                             f"DICOM Anonymizer policy {engine.POLICY['version']}; review retained content")
            self.assertEqual(out.LongitudinalTemporalInformationModified, 'REMOVED')
            self.assertNotIn('DeidentificationMethodCodeSequence', out)
            self.assertEqual(out.PixelMeasuresSequence[0].DeidentificationMethod, '')
            for item in output.rglob('*'):
                if item.is_file():
                    self.assertNotIn(b'Riverbend', item.read_bytes(), item.name)
            json.loads((output / 'anonymization-report.json').read_text())


def marked_dataset():
    nested = Dataset()
    nested.ReferencedSOPClassUID = MRImageStorage
    ds = Dataset()
    ds.SOPClassUID = MRImageStorage
    ds.SOPInstanceUID = '2.25.3'
    ds.SeriesDescription = 'ADC'
    ds.ReferencedImageSequence = Sequence([nested])
    engine.clean(ds, PATIENT, {})
    engine.mark(ds, PATIENT)
    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    return ds


class AuditTests(unittest.TestCase):
    def test_cleaned_and_marked_dataset_passes(self):
        ds = marked_dataset()
        engine.audit_dataset(ds, PATIENT, set())
        engine.audit_markers(ds)

    def test_each_unpublishable_element_is_rejected_at_either_level(self):
        unlisted = tag_for_keyword('AcquisitionDeviceProcessingCode')
        self.assertNotIn(unlisted, engine.CLEAR_TAGS | engine.REMOVE_TAGS | engine.RETAINED_TEXT_TAGS)
        self.assertNotIn(keyword_for_tag(unlisted), engine.REMOVE_KEYS)
        cases = {
            'unlisted text': DataElement(unlisted, 'LO', 'PLANTED'),
            'unlisted binary': DataElement(0x00282000, 'OB', b'PLANTED!'),
            'unknown public tag': DataElement(0x0028FFF0, 'LO', 'PLANTED'),
            'group 0004': DataElement(0x00041500, 'CS', 'PLANTED'),
            'UID declared LO': DataElement(0x0020000E, 'LO', '2.25.9'),
            'invalid preserved UID': DataElement(0x0008010C, 'UI', 'PLANTED'),
            'value under a sequence tag': DataElement(0x00082112, 'LO', 'PLANTED'),
            'age 095Y': DataElement(0x00101010, 'AS', '095Y'),
            'text in IS': read_raw(raw(0x00200011, 'LO', b'PLANTED '))[0x00200011],
            'CS declared LO': DataElement(0x00080060, 'LO', 'MR'),
            'identifying sequence': DataElement(tag_for_keyword('OtherPatientIDsSequence'), 'SQ', [Dataset()]),
            'cleared number': DataElement(tag_for_keyword('OtherStudyNumbers'), 'IS', '7'),
            'pixel data declared LO': DataElement(0x7FE00010, 'LO', 'PLANTED'),
        }
        # pydicom refuses to build an IS holding text, so relabel one that was read as text.
        cases['text in IS'].VR = 'IS'
        for name, element in cases.items():
            for nested in (False, True):
                with self.subTest(name=name, nested=nested):
                    ds = marked_dataset()
                    (ds.ReferencedImageSequence[0] if nested else ds).add(element)
                    self.assertFalse(engine.publishable(element, PATIENT))
                    with self.assertRaises(engine.BatchError):
                        engine.audit_dataset(ds, PATIENT, set())

    def test_missing_or_different_markers_are_rejected(self):
        for keyword in ('PatientIdentityRemoved', 'DeidentificationMethod', 'LongitudinalTemporalInformationModified'):
            for value in (None, 'OTHER'):
                with self.subTest(keyword=keyword, value=value):
                    ds = marked_dataset()
                    if value is None:
                        del ds[tag_for_keyword(keyword)]
                    else:
                        setattr(ds, keyword, value)
                    with self.assertRaises(engine.BatchError):
                        engine.audit_markers(ds)

    def test_leak_after_cleaning_blocks_the_whole_run(self):
        original = engine.clean

        def leaky_clean(ds, patient, uid_map):
            original(ds, patient, uid_map)
            ds.AcquisitionDeviceProcessingCode = 'PLANTED'

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, output = root / 'input', root / 'output'
            make_dicom(source / '00001' / 'a.dcm')
            with patch.object(engine, 'clean', leaky_clean), self.assertRaises(engine.BatchError) as caught:
                engine.run(source, output, progress=lambda *a, **k: None)
            self.assertEqual(str(caught.exception), engine.AUDIT_FAILURE)
            self.assertFalse(output.exists())
            self.assertEqual(list(root.glob('.dicom-batch-*')), [])


def rich_dataset(path, modality, transfer):
    """An image carrying the lookup tables, labels and codes a viewer needs."""
    ds = make_dicom(path, identity=f'synthetic-{modality}')
    ds.Modality = modality
    if modality == 'CT':
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
    ds.ImageType = ['ORIGINAL', 'PRIMARY', 'AXIAL']
    ds.PixelSpacing = ['0.500', '0.500']
    ds.SliceThickness = '3.00'
    ds.ReceiveCoilName = 'Body18'
    ds.ConvolutionKernel = 'B30f'
    lut = Dataset()
    lut.add_new(0x00283002, 'US', [4, 0, 16])
    lut.ModalityLUTType = 'HU'
    lut.add_new(0x00283006, 'OW', b'\0\0\x10\0\x20\0\x30\0')
    ds.ModalityLUTSequence = Sequence([lut])
    for offset, data in enumerate((b'\1\0\2\0\3\0\4\0', b'\5\0\6\0\7\0\x08\0', b'\x09\0\x0a\0\x0b\0\x0c\0')):
        ds.add_new(0x00281101 + offset, 'US', [4, 0, 16])
        ds.add_new(0x00281201 + offset, 'OW', data)
    code = Dataset()
    code.CodeValue = 'T-D4000'
    code.CodingSchemeDesignator = 'SRT'
    code.CodeMeaning = 'Abdomen'
    ds.AnatomicRegionSequence = Sequence([code])
    ds.file_meta.TransferSyntaxUID = transfer
    ds.save_as(path, implicit_vr=transfer == ImplicitVRLittleEndian, little_endian=True, enforce_file_format=True)


def needed_values(ds):
    lut, code = ds.ModalityLUTSequence[0], ds.AnatomicRegionSequence[0]
    data = lut[0x00283006].value
    if not isinstance(data, bytes):
        data = struct.pack('<%dH' % len(data), *data)
    return (list(ds.ImageType), [str(v) for v in ds.PixelSpacing], str(ds.SliceThickness), ds.ReceiveCoilName,
            ds.ConvolutionKernel, list(lut[0x00283002].value), lut.ModalityLUTType, data,
            [list(ds[0x00281101 + i].value) for i in range(3)], [ds[0x00281201 + i].value for i in range(3)], code.CodeValue, code.CodingSchemeDesignator,
            code.CodeMeaning, ds.PixelData)


class LongValueTests(unittest.TestCase):
    """Explicit encodings store numbers over 64 KB as UN, which the library leaves as unknown bytes."""
    POINTS = ['-123.456789'] * 6000  # 71,999 bytes

    def run_structure_set(self, root, transfer, edit=lambda data: data):
        source, output = root / 'input', root / 'output'
        path = source / '00001' / 'a.dcm'
        image = make_dicom(source / '00001' / 'image.dcm')
        ds = make_dicom(path, ref=image.SOPInstanceUID)
        contour = Dataset()
        contour.ContourGeometricType, contour.NumberOfContourPoints = 'CLOSED_PLANAR', len(self.POINTS) // 3
        contour.ContourData = self.POINTS
        roi = Dataset()
        roi.ReferencedROINumber, roi.ContourSequence = 1, Sequence([contour])
        ds.ROIContourSequence = Sequence([roi])
        ds.file_meta.TransferSyntaxUID = transfer
        pydicom.dcmwrite(path, ds, enforce_file_format=True)
        path.write_bytes(edit(path.read_bytes()))
        engine.run(source, output, progress=lambda *a, **k: None)
        engine._verify_module().verify(output, engine, progress=lambda *a, **k: None)
        written = next(p for p in output.rglob('*.dcm') if pydicom.dcmread(p).Modality == 'RTSTRUCT')
        return path.read_bytes(), written.read_bytes(), pydicom.dcmread(written).ROIContourSequence[0].ContourSequence[0]

    def test_long_contour_is_kept_in_every_encoding(self):
        for transfer, stored in ((ExplicitVRLittleEndian, b'\x06\x30\x50\x00UN'), (ExplicitVRBigEndian, b'\x30\x06\x00\x50UN'),
                                 (ImplicitVRLittleEndian, b'\x06\x30\x50\x00')):
            with self.subTest(transfer=transfer.name), tempfile.TemporaryDirectory() as tmp:
                before, after, contour = self.run_structure_set(Path(tmp), transfer)
                self.assertIn(stored, before)
                self.assertIn(stored, after)
                self.assertEqual([str(value) for value in contour.ContourData], self.POINTS)

    def test_text_in_a_long_number_list_is_emptied(self):
        tag = tag_for_keyword('FrameTimeVector')
        ds = read_raw(raw(tag, 'UN', b'1.5\\' * 20000 + b'PLANTED '))
        self.assertIn('PLANTED', texts(ds[tag]))
        engine.clean(ds, PATIENT, {})
        self.assertFalse(ds[tag].value)

    def test_text_in_a_long_contour_stops_the_run(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(engine.BatchError) as caught:
            self.run_structure_set(Path(tmp), ExplicitVRLittleEndian, lambda data: data.replace(b'-123.456789', b'PLANTED^ONE', 1))
        self.assertEqual(caught.exception.blocked['blocked_files'], {'unreadable': 1})

    def test_long_sequence_stored_as_unknown_is_cleaned_and_kept(self):
        # Values inside UN are implicit VR. This inner length reads as the letters BB, which could be taken for a VR.
        name = struct.pack('<HHI', 0x0008, 0x1070, 8) + b'PLANTED^'
        kept = 0x4242 - 8 - len(name) - 8
        content = name + struct.pack('<HHI', 0x0018, 0x9004, kept) + b'A' * kept
        measures = struct.pack('<HHI', 0xFFFE, 0xE000, len(content)) + content
        self.assertEqual(len(measures), 0x4242)
        group = struct.pack('<HHI', 0x0028, 0x9110, len(measures)) + measures
        value = (struct.pack('<HHI', 0xFFFE, 0xE000, len(group)) + group) * 5
        self.assertGreater(len(value), 0xFFFF)
        ds = read_raw(raw(0x52009230, 'UN', value))
        engine.clean(ds, PATIENT, {})
        items = [item.PixelMeasuresSequence[0] for item in ds.PerFrameFunctionalGroupsSequence]
        self.assertEqual([(item.OperatorsName, len(item.ContentQualification)) for item in items], [('', kept)] * 5)

    def test_other_long_unknown_values_are_removed(self):
        value = b'PLANTED!' * 10000
        ds = read_raw(raw(0x0028FFF0, 'UN', value), raw(0x00282000, 'UN', value), raw(0x52011001, 'UN', value))
        engine.clean(ds, PATIENT, {})
        self.assertEqual(list(ds.keys()), [])


class KeptDataTests(unittest.TestCase):
    def test_display_and_measurement_data_pass_through_a_run(self):
        for transfer in (ExplicitVRLittleEndian, ImplicitVRLittleEndian):
            with self.subTest(transfer=transfer.name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source, output = root / 'input', root / 'output'
                for number, modality in (('00001', 'MR'), ('00002', 'CT')):
                    rich_dataset(source / number / 'a.dcm', modality, transfer)
                before = {p.parent.name: needed_values(pydicom.dcmread(p)) for p in source.rglob('*.dcm')}
                engine.run(source, output, progress=lambda *a, **k: None)
                after = {p.relative_to(output).parts[0]: needed_values(pydicom.dcmread(p)) for p in output.rglob('*.dcm')}
                self.assertEqual(after, before)


if __name__ == '__main__':
    unittest.main()
