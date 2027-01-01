"""Names, numbers and dates of a patient in the labels that stay: from the source files to the published folder.

tests/test_patient_words.py covers which words count. Here: where they are learned, which attributes are searched,
and what the run, the report, the self-audit, explain mode and output verification do. All data is synthetic.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pydicom
from pydicom.datadict import dictionary_VR, keyword_for_tag, tag_for_keyword
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence

import test_engine as fixtures

engine = fixtures.engine

# Attributes in which people can type. Listed here again on purpose: moving one to the fixed texts must be a decision.
LABELS = '''
SeriesDescription ContrastBolusAgent SequenceName ProtocolName ROIName ROIObservationLabel VideoImageFormatAcquired
DigitalImageFormatAcquired ContrastBolusRoute TriggerSourceOrType CardiacFramingType PVCRejection FilterType ConvolutionKernel
ReceiveCoilName TransmitCoilName PulseSequenceName MultiCoilConfiguration MultiCoilElementName ApplicableSafetyStandardDescription
ASLTechniqueDescription ASLCrusherDescription ASLBolusCutoffTechnique ImageFilter DimensionDescriptionLabel FrameLabel
WindowCenterWidthExplanation LUTExplanation LUTLabel
'''.split()


def silent(*_args, **_kwargs):
    pass


class LabelCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR'))
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source, self.output = self.root / 'input', self.root / 'output'
        self.events = []

    def image(self, patient='001', name='IM1.dcm', like=None, change=None, **values):
        """Write one MR image; like= puts it into the series of another image."""
        path = self.source / patient / name
        same = {} if like is None else {'study': like.StudyInstanceUID, 'series': like.SeriesInstanceUID}
        ds = fixtures.make_dicom(path, **same)
        del ds.ReferencedPatientSequence
        for keyword, value in {'PatientName': 'SMITH^JOHN', 'PatientID': '1234567', 'StudyDate': '20250914', **values}.items():
            setattr(ds, keyword, value)
        if change:
            change(ds)
        ds.save_as(path, enforce_file_format=True)
        return ds

    def structures(self, image, names, patient='001', name='RS1.dcm', **values):
        path = self.source / patient / name
        ds = fixtures.make_dicom(path, study=image.StudyInstanceUID, ref=image.SOPInstanceUID)
        del ds.ReferencedPatientSequence
        for keyword, value in {'PatientName': 'SMITH^JOHN', 'PatientID': '1234567', 'StudyDate': '20250914', **values}.items():
            setattr(ds, keyword, value)
        ds.StructureSetROISequence, ds.RTROIObservationsSequence = Sequence(), Sequence()
        for number, roi_name in enumerate(names, 1):
            roi, observation = Dataset(), Dataset()
            roi.ROINumber = observation.ObservationNumber = observation.ReferencedROINumber = number
            roi.ROIName, observation.ROIObservationLabel = roi_name, roi_name[:16]
            roi.ReferencedFrameOfReferenceUID = image.FrameOfReferenceUID
            ds.StructureSetROISequence.append(roi)
            ds.RTROIObservationsSequence.append(observation)
        ds.save_as(path, enforce_file_format=True)
        return ds

    def run_batch(self, **options):
        return engine.run(self.source, self.output, progress=lambda event, **values: self.events.append((event, values)), **options)

    def published(self, patient='001', modality='MR'):
        found = [pydicom.dcmread(path) for path in sorted((self.output / patient).rglob('*.dcm'))]
        return [ds for ds in found if ds.Modality == modality]

    def report(self):
        return json.loads((self.output / 'anonymization-report.json').read_text())


class AttributeTests(LabelCase):
    def test_every_kept_text_is_a_label_or_a_fixed_text(self):
        self.assertEqual(sorted(map(keyword_for_tag, engine.LABEL_TAGS)), sorted(LABELS))
        self.assertLess(engine.FIXED_TEXT_TAGS, engine.RETAINED_TEXT_TAGS)
        self.assertEqual(engine.LABEL_TAGS | engine.FIXED_TEXT_TAGS, engine.RETAINED_TEXT_TAGS)
        self.assertFalse(engine.LABEL_TAGS & engine.FIXED_TEXT_TAGS)

    def test_every_label_is_searched_at_every_level(self):
        def label_all(ds):
            nested = Dataset()
            for keyword in LABELS:
                setattr(ds, keyword, 'SMITH T2')
                setattr(nested, keyword, 'T2 SMITH')
            inner = Dataset()
            inner.SeriesDescription = 'JSMITH'
            nested.ReferencedImageSequence = Sequence([inner])
            ds.SourceImageSequence = Sequence([nested])

        self.image(change=label_all)
        self.run_batch()
        [ds] = self.published()
        nested = ds.SourceImageSequence[0]
        for keyword in LABELS:
            self.assertEqual((ds[keyword].value, nested[keyword].value), ('X T2', 'T2 X'), keyword)
        self.assertEqual(nested.ReferencedImageSequence[0].SeriesDescription, 'X')

    def test_fixed_texts_and_coded_strings_are_not_searched(self):
        def fill(ds):
            for tag in engine.FIXED_TEXT_TAGS:
                ds.add_new(tag, dictionary_VR(tag), 'Smith 1')
            ds.BodyPartExamined = 'SMITH'

        self.image(change=fill)
        self.run_batch()
        [ds] = self.published()
        for tag in engine.FIXED_TEXT_TAGS:
            self.assertEqual(ds[tag].value, 'Smith 1', keyword_for_tag(tag))
        self.assertEqual(ds.BodyPartExamined, 'SMITH')

    def test_each_value_of_a_label_with_several_values_is_searched(self):
        self.image(change=lambda ds: setattr(ds, 'WindowCenterWidthExplanation', ['SMITH', 'WINDOW2', 'JSMITH']))
        self.run_batch()
        self.assertEqual(list(self.published()[0].WindowCenterWidthExplanation), ['X', 'WINDOW2', 'X'])
        self.assertEqual(self.report()['masked_labels'], {'WindowCenterWidthExplanation': 2})

    def test_a_label_or_name_under_another_vr_is_searched_too(self):
        def relabel(ds):
            del ds.SeriesDescription, ds.PatientName, ds.StudyDate
            ds.add_new(0x0008103E, 'CS', 'SMITH 2025-09')
            ds.add_new(0x00100010, 'LO', 'SMITH^JOHN')
            ds.add_new(0x00080020, 'LO', '20250914')

        self.image(change=relabel)
        self.run_batch()
        self.assertEqual(self.published()[0].SeriesDescription, 'X')

    def test_text_in_other_scripts_stays_readable(self):
        def rename(ds):
            ds.SpecificCharacterSet = 'ISO_IR 192'
            ds.PatientName = 'YAMADA^TARO=山田^太郎'
            ds.SeriesDescription = '前立腺 山田 T2'

        self.image(change=rename)
        self.run_batch()
        self.assertEqual(self.published()[0].SeriesDescription, '前立腺 X T2')


    def test_ages_that_are_published_as_90_years(self):
        cases = {'94Y brain': 'XY brain', 'Brain 094Y': 'Brain XY', 'age 94': 'age X', 'Aged: 91 T2': 'Aged: X T2', '94yo F': 'Xyo F',
                 '101-year-old': 'X-year-old', '90 yrs': 'X yrs', 'T2 95 y/o': 'T2 X y/o', '89Y brain': '89Y brain',
                 '90Y SPECT': '90Y SPECT', 'Y90 post': 'Y90 post', 'FOV 94 mm': 'FOV 94 mm', 'b100 TE 95': 'b100 TE 95', '94F': '94F',
                 'image 94': 'image 94', '95% iso': '95% iso', '194Y': '194Y', 'PTV_95': 'PTV_95'}
        for label, expected in cases.items():
            self.assertEqual(engine.patient_words.PatientWords('60001').hide(label), expected, label)

    def test_a_recorded_age_is_also_found_beside_the_sex(self):
        own = engine.patient_words.PatientWords('60001')
        own.learn('age', '094Y')
        for label, expected in {'94F T2': 'XF T2', 'M94': 'MX', '94 M': 'X M', '94 mm': '94 mm', '94': '94', '95F': '95F'}.items():
            self.assertEqual(own.hide(label), expected, label)
        own.learn('age', '090Y')
        self.assertEqual([own.hide(label) for label in ('90Y SIRT', 'Liver 90Y', '90F T2')], ['90Y SIRT', 'Liver 90Y', 'XF T2'])
        self.image(PatientAge='094Y', SeriesDescription='94F T2')
        self.run_batch()
        [ds] = self.published()
        self.assertEqual((ds.PatientAge, ds.SeriesDescription), ('090Y', 'XF T2'))


class SourceTests(LabelCase):
    """Which source values count, and for which labels."""

    def test_each_recorded_name_number_and_date_is_found(self):
        cases = {
            'PatientName': ('SMITH^JOHN', 'Smith T2', 'X T2'),
            'PatientBirthName': ('HOLLOWAY^JANE', 'Holloway T2', 'X T2'),
            'OtherPatientNames': ('HOLLOWAY^JANE', 'Holloway T2', 'X T2'),
            'ResponsiblePerson': ('HOLLOWAY^JANE', 'Holloway T2', 'X T2'),
            'ReferringPhysicianName': ('HARTWELL^JUNE', 'Hartwell T2', 'X T2'),
            'OperatorsName': ('HARTWELL^JUNE', 'Hartwell T2', 'X T2'),
            'PatientID': ('HN-012', 'HN012 T2', 'X T2'),
            'OtherPatientIDs': ('HN-012', 'HN012 T2', 'X T2'),
            'ClinicalTrialSubjectID': ('HN-012', 'HN012 T2', 'X T2'),
            'ClinicalTrialSubjectReadingID': ('HN-012', 'HN012 T2', 'X T2'),
            'AccessionNumber': ('A55512', '55512 T2', 'X T2'),
            'StudyID': ('55512', '55512 T2', 'X T2'),
            'AdmissionID': ('55512', '55512 T2', 'X T2'),
            'MedicalRecordLocator': ('55512', '55512 T2', 'X T2'),
            'PatientBirthDate': ('19500312', 'DOB 12.3.50', 'DOB X'),
            'AcquisitionDateTime': ('20260702103000', 'T2 Jul 2', 'T2 X'),
        }
        for number, (keyword, (value, label, _expected)) in enumerate(cases.items(), 1):
            values = {'PatientName': 'ELSE^SOMEONE', 'PatientID': f'S-{number}', keyword: value, 'SeriesDescription': label}
            self.image(patient=str(number), **values)
        self.run_batch()
        for number, (keyword, (_value, _label, expected)) in enumerate(cases.items(), 1):
            self.assertEqual(self.published(str(number))[0].SeriesDescription, expected, keyword)

    def test_names_in_nested_items_and_private_elements_count(self):
        def add(ds):
            alias, code = Dataset(), Dataset()
            alias.PatientName, alias.PatientID = 'HOLLOWAY^JANE', '7'
            ds.ReferencedPatientAliasSequence = Sequence([alias])
            code.PersonName = 'HARTWELL^JUNE'
            ds.VerifyingObserverSequence = Sequence([code])
            ds.add_new(0x00111001, 'PN', 'KESTREL^ADA')

        self.image(change=add, SeriesDescription='Holloway Hartwell Kestrel T2')
        self.run_batch()
        self.assertEqual(self.published()[0].SeriesDescription, 'X T2')

    def test_all_files_of_a_patient_folder_count_and_no_other(self):
        first = self.image(SeriesDescription='Holloway T2')
        self.image(name='IM2.dcm', like=first, OtherPatientNames='HOLLOWAY^JANE', SeriesDescription='Smith T2')
        self.image(patient='002', PatientName='DUNN^MAX', PatientID='88', SeriesDescription='Smith Holloway T2')
        self.run_batch()
        self.assertEqual([ds.SeriesDescription for ds in self.published()], ['X T2', 'X T2'])
        self.assertEqual(self.published('002')[0].SeriesDescription, 'Smith Holloway T2')

    def test_the_folder_number_may_stand_in_a_label(self):
        self.image(patient='0012345678', PatientID='0012345678', SeriesDescription='Pat 12345678 T2')
        self.run_batch(accept_record_numbers=['0012345678'])
        self.assertEqual(self.published('0012345678')[0].SeriesDescription, 'Pat 12345678 T2')

    def test_scanner_names_in_a_staff_field_do_not_count(self):
        self.image(OperatorsName='ROOMSEVEN', StationName='RoomSeven', SeriesDescription='RoomSeven T2')
        self.run_batch()
        self.assertEqual(self.published()[0].SeriesDescription, 'RoomSeven T2')

    def test_records_built_by_a_caller_are_searched_with_the_words_of_each_file(self):
        ds = self.image(SeriesDescription='Smith T2')
        path = self.source / '001' / 'IM1.dcm'
        record = engine.Record(path, '001', (ds.StudyInstanceUID, ds.SeriesInstanceUID), ds.SOPInstanceUID, '1234567', engine.fingerprint(path))
        with patch.object(engine, 'scan', return_value=([record], [{'id': '001', 'files': 1, 'series': 1}], 0)):
            engine.run(self.source, self.output, progress=silent)
        self.assertEqual(self.published()[0].SeriesDescription, 'X T2')


class StructureNameTests(LabelCase):
    NAMES = ['GTV 2025-09-14', 'GTV 2025-09-21', 'GTV X', 'Bladder']
    CLEAN = ['GTV X_2', 'GTV X_3', 'GTV X', 'Bladder']

    def names(self, ds):
        return [roi.ROIName for roi in ds.StructureSetROISequence]

    def test_different_names_stay_different_and_equal_in_every_structure_set(self):
        image = self.image()
        self.structures(image, self.NAMES)
        self.structures(image, self.NAMES[::-1], name='RS2.dcm')
        self.run_batch()
        first, second = sorted(self.published(modality='RTSTRUCT'), key=lambda ds: self.names(ds) != self.CLEAN)
        self.assertEqual((self.names(first), self.names(second)), (self.CLEAN, self.CLEAN[::-1]))
        for ds in (first, second):
            self.assertEqual([roi.ROINumber for roi in ds.StructureSetROISequence], [1, 2, 3, 4])
            self.assertEqual([item.ReferencedROINumber for item in ds.RTROIObservationsSequence], [1, 2, 3, 4])
        # The short labels of the observations are not a key; equal ones may appear.
        self.assertEqual([item.ROIObservationLabel for item in first.RTROIObservationsSequence], ['GTV X', 'GTV X', 'GTV X', 'Bladder'])
        self.assertEqual(self.report()['masked_labels'], {'ROIName': 2, 'ROIObservationLabel': 2})


class OutcomeTests(LabelCase):
    def test_report_and_last_event_count_different_labels_without_showing_them(self):
        first = self.image(SeriesDescription='Smith T2', ProtocolName='T2 1234567')
        self.image(name='IM2.dcm', like=first, SeriesDescription='Smith T2', ProtocolName='T2 1234567')
        self.image(name='IM3.dcm', SeriesDescription='Smith T1')
        self.image(patient='002', PatientID='88', SeriesDescription='Smith T2')
        result = self.run_batch()
        self.assertEqual(self.report()['masked_labels'], {'ProtocolName': 1, 'SeriesDescription': 3})
        self.assertEqual((result['masked_labels'], self.events[-1]), (4, ('complete', result)))
        text = (self.output / 'anonymization-report.json').read_text() + json.dumps(self.events)
        for value in ('Smith', 'SMITH', '1234567', '20250914'):
            self.assertNotIn(value, text)
        self.assertIn('names, numbers and dates that the files record for the patient replaced in retained labels',
                      self.report()['self_audit']['checks'])

    def test_a_run_without_such_labels_says_so(self):
        self.image()
        self.assertEqual(self.run_batch()['masked_labels'], 0)
        self.assertEqual(self.report()['masked_labels'], {})

    def test_source_files_are_not_changed(self):
        self.image(SeriesDescription='Smith T2')
        before = (self.source / '001' / 'IM1.dcm').read_bytes()
        self.run_batch()
        self.assertEqual((self.source / '001' / 'IM1.dcm').read_bytes(), before)

    def test_a_label_that_escapes_cleaning_stops_publication(self):
        image = self.image(SeriesDescription='Smith T2')
        self.structures(image, ['GTV Smith'])
        for keyword in ('SeriesDescription', 'ROIName', 'ROIObservationLabel'):
            original = engine.hide_names

            def leaky(ds, own, keyword=keyword, original=original):
                kept = [(element, element.value) for element in ds.iterall() if element.keyword == keyword]
                original(ds, own)
                for element, value in kept:
                    element.value = value

            with self.subTest(keyword), patch.object(engine, 'hide_names', leaky):
                with self.assertRaises(engine.BatchError) as caught:
                    self.run_batch()
                self.assertEqual(str(caught.exception), engine.AUDIT_FAILURE)
                self.assertFalse(self.output.exists())
                self.assertEqual(list(self.root.glob('.dicom-batch-*')), [])

    def test_explain_mode_names_the_attribute_and_not_the_label(self):
        self.image(SeriesDescription='Smith T2', ProtocolName='T2 axial')
        ds = engine.checked_read(self.source / '001' / 'IM1.dcm')
        rows, counts = engine._sibling('explain_mode').explain_dataset(engine, ds)
        actions = {row['keyword']: row['action'] for row in rows}
        self.assertEqual((actions['SeriesDescription'], counts['masked']), ('masked', 1))
        self.assertNotIn('ProtocolName', actions)
        self.assertNotIn('Smith', json.dumps(rows))
        self.assertEqual(ds.SeriesDescription, 'Smith T2')

    def test_output_verification_says_that_it_cannot_search_for_names(self):
        self.image(SeriesDescription='Smith T2')
        self.run_batch()
        result = engine._verify_module().verify(self.output, engine, progress=silent)
        self.assertEqual((result['files_audited'], result['label_name_check']), (1, 'not_performed'))


class TagTableTests(unittest.TestCase):
    def test_learned_attributes_are_the_intended_ones(self):
        self.assertEqual({keyword_for_tag(tag): kind for tag, kind in engine.LEARNED_TAGS.items()}, {
            'PatientID': 'id', 'OtherPatientIDs': 'id', 'ClinicalTrialSubjectID': 'id', 'ClinicalTrialSubjectReadingID': 'id',
            'PatientAge': 'age', 'AccessionNumber': 'numbers', 'StudyID': 'numbers', 'AdmissionID': 'numbers', 'MedicalRecordLocator': 'numbers',
            'Manufacturer': 'equipment', 'ManufacturerModelName': 'equipment', 'StationName': 'equipment', 'ROIName': 'structure'})
        self.assertEqual(tag_for_keyword('ROIName') in engine.LABEL_TAGS, True)


if __name__ == '__main__':
    unittest.main()
