"""Spatial and deformable registrations: which are accepted, what happens to their content and how their links are counted.

The sections REGISTRATION and DEFORMABLE of rt_module_attributes_2026e.txt are a transcription of the standard that the
engine never reads. All values are synthetic.
"""
import json
import struct
import unittest

import pydicom
from pydicom.dataset import Dataset
from pydicom.uid import (CTImageStorage, DeformableSpatialRegistrationStorage, ExplicitVRBigEndian, ExplicitVRLittleEndian,
                         ImplicitVRLittleEndian, MRImageStorage, RTDoseStorage, SegmentationStorage, SpatialFiducialsStorage,
                         SpatialRegistrationStorage)

import canary_fixtures as fx
from test_engine import engine
from test_rt_dose_plan import ATTRIBUTES, Planter, RTBatch, add_grid, rt_object, tree

verify_output = engine._verify_module()
MATRIX = ['1', '0', '0', '10.5', '0', '1', '0', '-3', '0', '0', '1', '0', '0', '0', '0', '1']
VECTORS = struct.pack('<12f', 1.5, -2, 0, *[float('nan')] * 3, 0, 0, 0, 3, 4, 5)        # 2 x 2 x 1 points, one of them undefined
ATLAS = '1.2.840.10008.1.4.1.1'         # the Talairach frame of reference, which DICOM defines
NAME = 'Quorven^Tamsin'
REMOVED_SEQUENCES = {'ContentCreatorIdentificationCodeSequence'}
KEPT_VRS = ('CS', 'DS', 'FD', 'IS', 'OF', 'UL', 'US')     # DerivationDescription (ST) is emptied like other free text


def matrix(kind='RIGID'):
    return fx.item(FrameOfReferenceTransformationMatrix=MATRIX, FrameOfReferenceTransformationMatrixType=kind)


def grid(**changes):
    values = dict(ImagePositionPatient=['0', '0', '0'], ImageOrientationPatient=['1', '0', '0', '0', '1', '0'],
                  GridDimensions=[2, 2, 1], GridResolution=[2.5, 2.5, 3.0], VectorGridData=VECTORS)
    values.update(changes)
    return fx.item(**{key: value for key, value in values.items() if value is not None})


def registration(sop_class=SpatialRegistrationStorage, name='registration', images=(), frames=('frame', 'moving'), modality='REG'):
    """A registration in the frame frames[0] of the images; frames[1] is the other one."""
    ds = rt_object(sop_class, modality, name)
    ds.FrameOfReferenceUID = fx.uid(frames[0])
    ds.ContentLabel = 'QUORVEN_REG'
    item = fx.item(ReferencedImageSequence=fx.seq(*[fx.ref_item(image.SOPClassUID, image.SOPInstanceUID) for image in images]))
    other = frames[1] if frames[1].startswith('1.2.840.') else fx.uid(frames[1])
    if sop_class == SpatialRegistrationStorage:
        item.FrameOfReferenceUID = other
        item.MatrixRegistrationSequence = fx.seq(fx.item(MatrixSequence=fx.seq(matrix())))
        ds.RegistrationSequence = fx.seq(item)
    else:
        item.SourceFrameOfReferenceUID = other
        item.PreDeformationMatrixRegistrationSequence = fx.seq(matrix('AFFINE'))
        item.DeformableRegistrationGridSequence = fx.seq(grid())
        ds.DeformableRegistrationSequence = fx.seq(item)
    return ds


def image(sop_class, modality, name, frame='frame'):
    ds = add_grid(rt_object(sop_class, modality, name), frames=1)
    ds.FrameOfReferenceUID = fx.uid(frame)
    return ds


class RegistrationBatch(RTBatch):
    def outputs(self):
        return [pydicom.dcmread(path) for path in sorted(self.output.rglob('*.dcm'))]

    def run_batch(self):
        events = {}
        engine.run(self.batch, self.output, progress=lambda event, **values: events.__setitem__(event, values))
        report = json.loads((self.output / 'anonymization-report.json').read_text())
        return report, events['complete']

    def verified(self):
        verify_output.verify(self.output, engine)

    def linked_batch(self):
        """A CT and an MR image in one frame of reference each, and a rigid registration between them."""
        ct, mr = image(CTImageStorage, 'CT', 'ct'), image(MRImageStorage, 'MR', 'mr', 'moving')
        rigid = registration(images=[mr])
        rigid.ReferencedSeriesSequence = fx.seq(fx.item(SeriesInstanceUID=ct.SeriesInstanceUID, ReferencedInstanceSequence=fx.seq(
            fx.ref_item(CTImageStorage, ct.SOPInstanceUID))))
        for name, ds in (('ct', ct), ('mr', mr), ('rigid', rigid)):
            self.put(name, ds)


class EveryAttributeTests(RegistrationBatch):
    """Each attribute of the two objects' modules, at every place where the standard allows it."""
    def structural(self, ds):
        """Values that the content check can use, where a planted one is none."""
        fixed = dict(FrameOfReferenceTransformationMatrix=MATRIX, FrameOfReferenceTransformationMatrixType='RIGID',
                     GridDimensions=[2, 2, 1], GridResolution=[2.5, 2.5, 3.0], VectorGridData=VECTORS,
                     ImagePositionPatient=['1', '2', '3'], ImageOrientationPatient=['1', '0', '0', '0', '1', '0'])
        for element in list(ds):
            if element.keyword in fixed:
                setattr(ds, element.keyword, fixed[element.keyword])
            elif element.VR == 'SQ':
                for item in element.value:
                    self.structural(item)
        return ds

    def compare(self, source, output, node, path=''):
        for keyword, (vr, nested) in node.items():
            here = path + keyword
            with self.subTest(here):
                if keyword in REMOVED_SEQUENCES:
                    self.assertNotIn(keyword, output)
                    continue
                before, after = source[keyword].value, output[keyword].value
                if vr == 'SQ':
                    self.assertEqual(len(after), 1)
                    if nested:
                        self.compare(before[0], after[0], nested, here + '/')
                    else:
                        self.assertEqual(after[0], before[0])
                elif keyword == 'ContentLabel':
                    self.assertEqual(after, 'REMOVED')
                elif vr == 'UI' and 'SOPClassUID' not in keyword:
                    self.assertTrue(engine.valid_uid(after) and after != before)
                elif vr in KEPT_VRS or vr == 'UI':
                    self.assertEqual(after, before)
                else:
                    self.assertFalse(after)

    def check(self, sop_class, section):
        node = tree(section)
        for syntax in (ExplicitVRLittleEndian, ImplicitVRLittleEndian):
            with self.subTest(syntax=syntax.name):
                self.setUp()
                ds = self.structural(Planter().fill(rt_object(sop_class, 'REG', 'every attribute'), node))
                ds.file_meta.TransferSyntaxUID = syntax
                source = pydicom.dcmread(self.put('source', ds))
                output = self.process()['REG']
                self.compare(source, output, node)
                self.assertFalse([element.keyword for element in output.iterall() if element.VR != 'SQ' and 'PLANTED' in str(element.value)])

    def test_spatial(self):
        self.check(SpatialRegistrationStorage, 'REGISTRATION')

    def test_deformable(self):
        self.check(DeformableSpatialRegistrationStorage, 'DEFORMABLE')

    def test_the_list_agrees_with_the_dictionary(self):
        for name, count in (('REGISTRATION', 84), ('DEFORMABLE', 84)):
            lines = ATTRIBUTES.read_text(encoding='utf-8').split(f'[{name}]\n')[1].split('[')[0].splitlines()
            self.assertEqual(len(lines), count)
            for line in lines:
                _, keyword, vr = line.split()
                self.assertEqual(pydicom.datadict.dictionary_VR(keyword), vr, keyword)

    def test_an_invented_name_in_every_text_field_is_nowhere_in_the_output(self):
        class Names(Planter):
            def value(self, vr, keyword):
                if vr in ('LO', 'LT', 'PN', 'SH', 'ST', 'UC', 'UT'):
                    return NAME if vr == 'PN' else 'Quorven Tamsin'
                return 'QUORVEN' if keyword == 'ContentLabel' else super().value(vr, keyword)        # other coded strings are kept
        for sop_class, section in ((SpatialRegistrationStorage, 'REGISTRATION'), (DeformableSpatialRegistrationStorage, 'DEFORMABLE')):
            ds = self.structural(Names().fill(rt_object(sop_class, 'REG', section), tree(section)))
            ds.PatientName, ds.SeriesDescription = NAME, 'Quorven fusion'
            self.put(section, ds)
        self.run_batch()
        self.verified()
        for path in self.output.rglob('*'):
            if path.is_file():
                data = path.read_bytes().lower()
                self.assertNotIn(b'quorven', data, path.name)
                self.assertNotIn(b'tamsin', data, path.name)
        self.assertEqual({str(ds.SeriesDescription) for ds in self.outputs()}, {'X fusion'})


class LinkTests(RegistrationBatch):
    def test_a_rigid_registration_of_mr_and_ct_keeps_its_links(self):
        self.linked_batch()
        report, complete = self.run_batch()
        self.verified()
        counts = {'in_output': 2, 'not_in_output': 0, 'in_other_patient': 0}
        for values in (report, complete):
            self.assertEqual(values['registration_references'], counts)
            self.assertNotIn('registrations_without_frame', values)
        found = {str(ds.Modality): ds for ds in self.outputs()}
        item = found['REG'].RegistrationSequence[0]
        self.assertEqual(item.ReferencedImageSequence[0].ReferencedSOPInstanceUID, found['MR'].SOPInstanceUID)
        self.assertEqual(item.FrameOfReferenceUID, found['MR'].FrameOfReferenceUID)
        self.assertEqual(found['REG'].FrameOfReferenceUID, found['CT'].FrameOfReferenceUID)
        series = found['REG'].ReferencedSeriesSequence[0]
        self.assertEqual(series.SeriesInstanceUID, found['CT'].SeriesInstanceUID)
        self.assertEqual(series.ReferencedInstanceSequence[0].ReferencedSOPInstanceUID, found['CT'].SOPInstanceUID)
        self.assertEqual([str(v) for v in item.MatrixRegistrationSequence[0].MatrixSequence[0].FrameOfReferenceTransformationMatrix], MATRIX)

    def test_deformation_vectors_are_byte_identical(self):
        for syntax in (ExplicitVRLittleEndian, ImplicitVRLittleEndian, ExplicitVRBigEndian):
            with self.subTest(syntax=syntax.name):
                self.setUp()
                ds = registration(DeformableSpatialRegistrationStorage)
                ds.file_meta.TransferSyntaxUID = syntax
                path = self.put('deformable', ds)
                self.assertIn(VECTORS, path.read_bytes())
                self.run_batch()
                self.verified()
                output = self.outputs()[0]
                written = output.DeformableRegistrationSequence[0].DeformableRegistrationGridSequence[0].VectorGridData
                self.assertEqual(written, VECTORS)
                self.assertEqual(output.file_meta.TransferSyntaxUID, syntax)
                self.assertEqual(output.ContentLabel, 'REMOVED')

    def test_missing_objects_are_counted_once_for_each_file_and_stop_nothing(self):
        ct = image(CTImageStorage, 'CT', 'ct')
        absent = image(MRImageStorage, 'MR', 'absent')
        rigid = registration(images=[ct, absent, absent])
        rigid.RegistrationSequence[0].UsedRTStructureSetROISequence = fx.seq(fx.ref_item('1.2.840.10008.5.1.4.1.1.481.3', fx.uid('rs')))
        rigid.ReferencedStudySequence = fx.seq(fx.ref_item('1.2.840.10008.3.1.2.3.2', fx.uid('study')))       # not counted
        self.put('ct', ct)
        self.put('rigid', rigid)
        report, complete = self.run_batch()
        self.verified()
        for values in (report, complete):
            self.assertEqual(values['registration_references'], {'in_output': 1, 'not_in_output': 2, 'in_other_patient': 0})
            self.assertEqual(values['registrations_without_frame'], 1)

    def test_a_dose_gives_a_frame_and_a_structure_set_does_not(self):
        dose = image(RTDoseStorage, 'RTDOSE', 'dose', 'moving')
        dose.GridFrameOffsetVector = ['0']
        self.put('dose', dose)
        self.put('ct', image(CTImageStorage, 'CT', 'ct'))
        self.put('rigid', registration())
        self.assertNotIn('registrations_without_frame', self.run_batch()[0])

    def test_an_atlas_frame_stays_and_is_not_missed(self):
        self.put('ct', image(CTImageStorage, 'CT', 'ct'))
        self.put('rigid', registration(frames=('frame', ATLAS)))
        report, _ = self.run_batch()
        self.verified()
        self.assertNotIn('registrations_without_frame', report)
        output = [ds for ds in self.outputs() if ds.Modality == 'REG'][0]
        self.assertEqual(output.RegistrationSequence[0].FrameOfReferenceUID, ATLAS)

    def test_an_atlas_frame_in_two_folders_stops_nothing(self):
        for patient, person in (('00042', 'First'), ('00043', 'Second')):
            ds = registration(name=person, frames=(person, ATLAS))
            ds.StudyInstanceUID, ds.PatientName, ds.PatientID = fx.uid('study', person), f'{person}^Person', person.upper()
            self.put('rigid', ds, patient)
        self.run_batch()
        self.verified()

    def test_a_link_to_another_patient_stops_the_batch(self):
        other = image(CTImageStorage, 'CT', 'other', 'other frame')
        other.StudyInstanceUID, other.PatientName, other.PatientID = fx.uid('study', 'other'), 'Other^Person', 'OTHER'
        def images(ds):
            ds.RegistrationSequence[0].ReferencedImageSequence = fx.seq(fx.ref_item(CTImageStorage, other.SOPInstanceUID))
        def series(ds):
            ds.ReferencedSeriesSequence = fx.seq(fx.item(SeriesInstanceUID=other.SeriesInstanceUID))
        def studies(ds):
            ds.StudiesContainingOtherReferencedInstancesSequence = fx.seq(fx.item(StudyInstanceUID=other.StudyInstanceUID))
        def frame(ds):
            ds.RegistrationSequence[0].FrameOfReferenceUID = other.FrameOfReferenceUID
        def source_frame(ds):
            ds.DeformableRegistrationSequence[0].SourceFrameOfReferenceUID = other.FrameOfReferenceUID
        def deep(ds):
            ds.RegistrationSequence[0].UsedFiducialsSequence = fx.seq(fx.item(SourceFrameOfReferenceUID=other.FrameOfReferenceUID))
        headlines = dict.fromkeys((images, series, studies), 'A registration in patient folder 00042 refers to ')
        headlines.update(dict.fromkeys((frame, source_frame, deep),
                                       'Patient folders 00042 and 00043 contain files with the same patient frame of reference.'))
        for change in (images, series, studies, frame, source_frame, deep):
            with self.subTest(change.__name__):
                self.setUp()
                self.put('other', other, '00043')
                self.put('ct', image(CTImageStorage, 'CT', 'ct'))
                ds = registration(DeformableSpatialRegistrationStorage if change is source_frame else SpatialRegistrationStorage)
                self.put('registration', ds)
                engine.scan(self.batch)         # the batch without the link goes through
                change(ds)
                self.put('registration', ds)
                message = str(self.blocked())
                self.assertIn(headlines[change], message)
                self.assertIn('00043', message)

    def test_a_folder_of_registrations_is_not_taken_for_the_home_of_a_study(self):
        self.put('image', image(CTImageStorage, 'CT', 'image'), '60001')
        for name in ('one', 'two'):
            self.put(name, registration(name=name), '60002')
        message = str(self.blocked())
        self.assertRegex(message, r'• directly inside 60002 \(2 files, .*\), likely misfiled')


class CheckTests(RegistrationBatch):
    def test_a_registration_that_cannot_be_used_is_reported(self):
        rigid = lambda ds: ds.RegistrationSequence[0].MatrixRegistrationSequence[0]
        item = lambda ds: ds.DeformableRegistrationSequence[0]
        cases = [
            (False, 'unreadable', lambda ds: delattr(ds, 'RegistrationSequence')),
            (False, 'unreadable', lambda ds: setattr(ds, 'RegistrationSequence', fx.seq())),
            (False, 'unreadable', lambda ds: delattr(ds.RegistrationSequence[0], 'MatrixRegistrationSequence')),
            (False, 'unreadable', lambda ds: setattr(rigid(ds), 'MatrixSequence', fx.seq())),
            (False, 'unreadable', lambda ds: rigid(ds).MatrixSequence.append(Dataset())),
            (False, 'unreadable', lambda ds: setattr(rigid(ds).MatrixSequence[0], 'FrameOfReferenceTransformationMatrix', MATRIX[:12])),
            (False, 'unreadable', lambda ds: setattr(rigid(ds).MatrixSequence[0], 'FrameOfReferenceTransformationMatrix',
                                                     ['nan', *MATRIX[1:]])),
            (False, 'unreadable', lambda ds: setattr(rigid(ds).MatrixSequence[0], 'FrameOfReferenceTransformationMatrixType', 'ELASTIC')),
            (True, 'unreadable', lambda ds: delattr(ds, 'DeformableRegistrationSequence')),
            (True, 'unreadable', lambda ds: delattr(item(ds), 'SourceFrameOfReferenceUID')),
            (True, 'unreadable', lambda ds: setattr(item(ds), 'PreDeformationMatrixRegistrationSequence', fx.seq(matrix('ELASTIC')))),
            (True, 'unreadable', lambda ds: setattr(item(ds), 'PostDeformationMatrixRegistrationSequence', fx.seq(Dataset()))),
        ]
        for changes, kind in ((dict(GridDimensions=[2, 2]), 'unreadable'), (dict(GridDimensions=[2, 2, 0]), 'unreadable'),
                              (dict(GridDimensions=None), 'unreadable'), (dict(GridResolution=[2.5, 0.0, 3.0]), 'unreadable'),
                              (dict(GridResolution=[2.5, float('inf'), 3.0]), 'unreadable'),
                              (dict(ImagePositionPatient=None), 'unreadable'), (dict(ImageOrientationPatient=['1', '0', '0']), 'unreadable'),
                              (dict(VectorGridData=None), 'incomplete'), (dict(VectorGridData=b''), 'incomplete'),
                              (dict(VectorGridData=VECTORS[:-4]), 'incomplete'), (dict(VectorGridData=VECTORS + bytes(4)), 'unreadable')):
            cases.append((True, kind, lambda ds, changes=changes: setattr(item(ds), 'DeformableRegistrationGridSequence',
                                                                          fx.seq(grid(**changes)))))
        for number, (deformable, kind, change) in enumerate(cases):
            with self.subTest(number=number, kind=kind):
                ds = registration(DeformableSpatialRegistrationStorage if deformable else SpatialRegistrationStorage)
                engine.validate(ds)
                change(ds)
                with self.assertRaises(engine.FileProblem) as raised:
                    engine.validate(ds)
                self.assertEqual(raised.exception.kind, kind)

    def test_layouts_without_a_grid_or_a_matrix_are_accepted(self):
        ds = registration(DeformableSpatialRegistrationStorage)
        ds.DeformableRegistrationSequence.append(fx.item(SourceFrameOfReferenceUID=fx.uid('frame')))     # nothing to deform
        del ds.DeformableRegistrationSequence[0].PreDeformationMatrixRegistrationSequence
        ds.DeformableRegistrationSequence[0].PostDeformationMatrixRegistrationSequence = fx.seq()
        engine.validate(ds)

    def test_a_damaged_registration_stops_the_batch_with_its_location(self):
        ds = registration()
        del ds.RegistrationSequence
        self.put('damaged', ds)
        self.assertIn('• 1 file could not be read: 00042/damaged.dcm', str(self.blocked()))

    def test_other_classes_are_unsupported_as_before(self):
        for sop_class, modality, code in ((SpatialFiducialsStorage, 'FID', 'FID'), (SegmentationStorage, 'SEG', 'SEG'),
                                          (SpatialFiducialsStorage, 'REG', 'other'), (SegmentationStorage, 'REG', 'other'),
                                          ('1.2.840.10008.5.1.4.1.1.66.7', 'REG', 'other'), (RTDoseStorage, 'REG', 'other')):
            with self.subTest(sop_class=str(sop_class), modality=modality):
                self.setUp()
                self.put('other', rt_object(sop_class, modality, 'other'))
                error = self.blocked()
                self.assertEqual((error.blocked['blocked_files'], error.blocked['unsupported_types']), ({'unsupported': 1}, {code: 1}))

    def test_a_registration_labelled_ct_is_treated_by_its_label_as_before(self):
        ds = registration(modality='CT')
        with self.assertRaises(engine.FileProblem) as raised:
            engine.validate(ds)
        self.assertEqual(raised.exception.kind, 'raw_data')     # a CT file without an image
        add_grid(ds, frames=1)
        del ds.RegistrationSequence
        engine.validate(ds)

    def test_the_content_label_of_every_type_is_replaced(self):
        ct = image(CTImageStorage, 'CT', 'ct')
        ct.ContentLabel = 'QUORVEN_CT'
        ct.ReferencedImageSequence = fx.seq(fx.item(ContentLabel='QUORVEN_ITEM'))
        self.put('ct', ct)
        self.run_batch()
        self.verified()
        output = self.outputs()[0]
        self.assertEqual([element.value for element in output.iterall() if element.keyword == 'ContentLabel'], ['REMOVED'] * 2)
        output.ContentLabel = 'QUORVEN_CT'
        with self.assertRaises(engine.BatchError):
            engine.audit_dataset(output, '00042', set())

    def test_vectors_stay_only_in_deformable_registrations(self):
        ct, rigid = image(CTImageStorage, 'CT', 'ct'), registration()
        ct.ReferencedImageSequence = fx.seq(fx.item(VectorGridData=VECTORS))
        ct.VectorGridData = VECTORS
        rigid.RegistrationSequence[0].VectorGridData = VECTORS
        self.put('ct', ct)
        self.put('rigid', rigid)
        self.run_batch()
        self.verified()
        for ds in self.outputs():
            self.assertNotIn('VectorGridData', [element.keyword for element in ds.iterall()])

    def test_vectors_stay_only_in_the_grids_of_a_deformable_registration(self):
        ds = registration(DeformableSpatialRegistrationStorage)
        ds.DeviceSerialNumber = 'QUORVEN7'      # Type 1 here, so replaced by a fixed text
        ds.VectorGridData = VECTORS
        ds.DeformableRegistrationSequence[0].PreDeformationMatrixRegistrationSequence[0].VectorGridData = VECTORS
        self.put('deformable', ds)
        self.run_batch()
        self.verified()
        output = self.outputs()[0]
        self.assertEqual(output.DeviceSerialNumber, 'REMOVED')
        self.assertEqual([element.value for element in output.iterall() if element.keyword == 'VectorGridData'], [VECTORS])
        self.assertEqual(output.DeformableRegistrationSequence[0].DeformableRegistrationGridSequence[0].VectorGridData, VECTORS)
        output.VectorGridData = VECTORS
        with self.assertRaises(engine.BatchError):
            engine.audit_dataset(output, '00042', set())

    def test_the_audit_refuses_vectors_elsewhere_and_a_typed_label(self):
        self.linked_batch()
        self.run_batch()
        def vectors(ds):
            ds.VectorGridData = VECTORS
        def label(ds):
            ds.ContentLabel = 'QUORVEN_REG'
        for modality, change in (('CT', vectors), ('REG', vectors), ('REG', label)):
            with self.subTest(modality=modality, change=change.__name__):
                ds = [ds for ds in self.outputs() if ds.Modality == modality][0]
                engine.audit_dataset(ds, '00042', set())
                change(ds)
                with self.assertRaises(engine.BatchError):
                    engine.audit_dataset(ds, '00042', set())

    def test_verification_counts_again(self):
        self.linked_batch()
        self.run_batch()
        path = self.output / 'anonymization-report.json'
        good = path.read_text()
        for change in (dict(registration_references={'in_output': 1, 'not_in_output': 1, 'in_other_patient': 0}),
                       dict(registration_references=None), dict(registrations_without_frame=1)):
            with self.subTest(change=change):
                report = json.loads(good) | change
                path.write_text(json.dumps({key: value for key, value in report.items() if value is not None}))
                with self.assertRaises(engine.BatchError) as raised:
                    self.verified()
                self.assertEqual(str(raised.exception), verify_output.E_REGISTRATION)
        path.write_text(good)
        self.verified()

    def test_the_self_audit_compares_the_counts(self):
        self.linked_batch()
        self.run_batch()
        written = [(path, '00042') for path in self.output.rglob('*.dcm')]
        counts = {'registration_references': {'in_output': 2, 'not_in_output': 0, 'in_other_patient': 0}}
        engine.self_audit(self.output, written, set(), registrations=counts)
        with self.assertRaises(engine.BatchError) as raised:
            engine.self_audit(self.output, written, set(), registrations={})
        self.assertEqual(str(raised.exception), engine.REFERENCE_FAILURE)

    def test_explain_says_that_the_label_is_replaced(self):
        path = self.put('rigid', registration())
        rows, _ = engine._sibling('explain_mode').explain_file(engine, path)
        self.assertIn(('ContentLabel', 'replaced'), {(row['keyword'], row['action']) for row in rows})


if __name__ == '__main__':
    unittest.main()
