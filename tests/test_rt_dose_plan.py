"""RT Dose and RT Plan: which objects are accepted, and what happens to their text, numbers and links.

rt_module_attributes_2026e.txt is a transcription of the standard that the engine never reads, so an attribute that
the policy treats wrongly shows up here whatever the engine's own tables say. All values are synthetic.
"""
from pathlib import Path
import struct
import tempfile
import unittest

import pydicom
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence
from pydicom.uid import (CTImageStorage, ExplicitVRLittleEndian, ImplicitVRLittleEndian, RTBeamsTreatmentRecordStorage, RTDoseStorage,
                         RTImageStorage, RTIonPlanStorage, RTPlanStorage, RTStructureSetStorage)

import canary_fixtures as fx
from test_engine import engine

ATTRIBUTES = Path(__file__).with_name('rt_module_attributes_2026e.txt')
PATIENT = '00042'
# What docs/DATA-HANDLING.md says about the text of these modules: this stays, this gets a fixed value, the rest is emptied.
KEPT_TEXT = {
    'AlgorithmName', 'AlgorithmVersion', 'FluenceModeID', 'Manufacturer', 'ManufacturerModelName', 'ManufacturerModelVersion',
    'SoftwareVersions', 'SourceIsotopeName',
}
FIXED_TEXT = {
    'RTPlanLabel': 'Plan', 'ApplicatorID': 'REMOVED', 'DeviceLabel': 'REMOVED', 'EntityLongLabel': 'REMOVED',
    'GeneralAccessoryID': 'REMOVED', 'PatientAdditionalPosition': 'REMOVED',
}
# Removed with everything in them: who approved a plan, device identifiers made of serial and lot numbers, and the department.
REMOVED_SEQUENCES = {'RTAssertionsSequence', 'UDISequence', 'InstitutionalDepartmentTypeCodeSequence'}
TEXT = ('LO', 'SH', 'UC')
KEPT_VRS = ('CS', 'DS', 'FD', 'FL', 'IS', 'OF', 'SL', 'UL', 'US')


def tree(name):
    """{keyword: (VR, {attributes of its items})} for one object, in the order of the standard."""
    section = ATTRIBUTES.read_text(encoding='utf-8').split(f'[{name}]\n')[1].split('[')[0]
    levels = [{}]
    for line in section.splitlines():
        depth, keyword, vr = line.split()
        nested = {}
        del levels[int(depth) + 1:]
        levels[-1][keyword] = (vr, nested)
        levels.append(nested)
    return levels[0]


class Planter:
    """Gives every attribute of a tree its own value, so that a value in the wrong place can be told apart."""
    def __init__(self):
        self.count = 0

    def value(self, vr, keyword):
        self.count += 1
        n = self.count
        if vr == 'UI':
            return RTStructureSetStorage if 'SOPClassUID' in keyword else f'2.25.{10 ** 20 + n}'
        return {
            'AE': f'PLANTED {n}', 'CS': f'CODED_{n}', 'DA': '19990901', 'DS': f'{n}.5', 'DT': '19990901120000', 'FD': n + 0.125,
            'FL': n + 0.25, 'IS': str(n), 'LO': f'PLANTED {n}', 'LT': f'PLANTED {n}', 'OF': struct.pack('<2f', n, n + 0.5),
            'PN': f'PLANTED^{n}', 'SH': f'PLANTED {n}', 'SL': -n, 'ST': f'PLANTED {n}', 'TM': '120000', 'UC': f'PLANTED {n}',
            'UL': n, 'UR': f'urn:planted:{n}', 'US': n, 'UT': f'PLANTED {n}',
        }[vr]

    def fill(self, ds, node):
        for keyword, (vr, nested) in node.items():
            if vr != 'SQ':
                setattr(ds, keyword, self.value(vr, keyword))
            elif nested:
                setattr(ds, keyword, Sequence([self.fill(Dataset(), nested)]))
            else:
                self.count += 1
                setattr(ds, keyword, Sequence([fx.item(CodeValue=f'C{self.count}', CodingSchemeDesignator='99TEST',
                                                       CodeMeaning=f'Meaning {self.count}')]))
        return ds


def rt_object(sop_class, modality, name):
    ds = fx.base(sop_class, modality, fx.uid('sop', name), fx.uid('series', name), fx.uid('study'), fx.uid('frame'), name)
    ds.PatientID = 'SRC'
    return ds


def add_grid(ds, frames=2):
    ds.Rows, ds.Columns, ds.NumberOfFrames, ds.SamplesPerPixel = 4, 3, frames, 1
    ds.PhotometricInterpretation, ds.PixelRepresentation = 'MONOCHROME2', 0
    ds.BitsAllocated = ds.BitsStored = 32
    ds.HighBit = 31
    ds.FrameIncrementPointer, ds.GridFrameOffsetVector = 0x3004000C, ['0', '2.5']
    ds.DoseGridScaling = '1.25e-05'
    ds.PixelData = struct.pack(f'<{12 * frames}I', *range(12 * frames))
    return ds


class RTBatch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.batch, self.output = Path(temporary.name) / 'batch', Path(temporary.name) / 'output'

    def put(self, name, ds, patient=PATIENT):
        path = self.batch / patient / f'{name}.dcm'
        path.parent.mkdir(parents=True, exist_ok=True)
        ds.save_as(path, enforce_file_format=True)
        return path

    def process(self):
        """Run the batch and the check of its output. Returns the output datasets by modality; the last of each kind."""
        engine.run(self.batch, self.output)
        engine._verify_module().verify(self.output, engine)
        return {str(ds.Modality): ds for ds in map(pydicom.dcmread, sorted(self.output.rglob('*.dcm')))}

    def blocked(self):
        with self.assertRaises(engine.BatchError) as raised:
            engine.scan(self.batch)
        return raised.exception


class EveryAttributeTests(RTBatch):
    """Each attribute of the two objects' own modules, at every place where the standard allows it."""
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
                elif keyword in FIXED_TEXT:
                    self.assertEqual(after, FIXED_TEXT[keyword])
                elif vr == 'UI' and 'SOPClassUID' not in keyword:
                    self.assertTrue(engine.valid_uid(after) and after != before)
                elif vr in KEPT_VRS or vr == 'UI' or keyword in KEPT_TEXT:
                    self.assertEqual(after, before)
                else:
                    self.assertFalse(after)

    def check(self, sop_class, modality):
        node = tree(modality)
        for syntax in (ExplicitVRLittleEndian, ImplicitVRLittleEndian):
            with self.subTest(syntax=syntax.name):
                self.setUp()
                ds = Planter().fill(rt_object(sop_class, modality, 'every attribute'), node)
                ds.file_meta.TransferSyntaxUID = syntax
                source = pydicom.dcmread(self.put('source', ds))
                output = self.process()[modality]
                self.compare(source, output, node)
                left = {element.keyword for element in output.iterall() if 'PLANTED' in str(element.value) and element.VR != 'SQ'}
                self.assertLessEqual(left, KEPT_TEXT)

    def test_plan(self):
        self.check(RTPlanStorage, 'RTPLAN')

    def test_dose(self):
        self.check(RTDoseStorage, 'RTDOSE')

    def test_the_list_holds_both_objects_and_every_text_rule(self):
        found = {}
        def collect(node):
            for keyword, (vr, nested) in node.items():
                found[keyword] = vr
                collect(nested)
        for name, count in (('RTPLAN', 634), ('RTDOSE', 177)):
            lines = ATTRIBUTES.read_text(encoding='utf-8').split(f'[{name}]\n')[1].split('[')[0].splitlines()
            self.assertEqual(len(lines), count)
            collect(tree(name))
        self.assertLessEqual(KEPT_TEXT | set(FIXED_TEXT) | REMOVED_SEQUENCES, set(found))
        for keyword, vr in found.items():
            self.assertEqual(pydicom.datadict.dictionary_VR(keyword) if pydicom.datadict.tag_for_keyword(keyword) else vr, vr, keyword)


class ValueTests(RTBatch):
    def test_dose_grid_is_unchanged(self):
        source = add_grid(rt_object(RTDoseStorage, 'RTDOSE', 'dose'))
        self.put('dose', source)
        output = self.process()['RTDOSE']
        for keyword in ('PixelData', 'DoseGridScaling', 'GridFrameOffsetVector', 'FrameIncrementPointer', 'Rows', 'Columns',
                        'NumberOfFrames', 'BitsAllocated'):
            self.assertEqual(output[keyword].value, source[keyword].value, keyword)

    def test_a_dimension_in_another_representation_never_cuts_the_image_data(self):
        for keyword, value in (('NumberOfFrames', ('LO', '2')), ('NumberOfFrames', ('UT', ' 2 ')), ('Rows', ('SH', '4')),
                               ('SamplesPerPixel', ('CS', '1'))):
            with self.subTest(keyword=keyword, vr=value[0]):
                self.setUp()
                source = add_grid(rt_object(RTDoseStorage, 'RTDOSE', 'dose'))
                source[keyword] = pydicom.dataelem.DataElement(pydicom.datadict.tag_for_keyword(keyword), *value)
                self.put('dose', source)
                output = self.process()['RTDOSE']
                self.assertEqual(output.PixelData, source.PixelData)
                self.assertEqual(output[keyword].VR, pydicom.datadict.dictionary_VR(keyword))
                self.assertEqual(int(output[keyword].value), int(str(value[1])))

    def test_a_dimension_that_is_no_whole_number_makes_the_file_unreadable(self):
        for vr, value in (('LO', 'two'), ('LO', ['2', '2']), ('DS', '1.5'), ('SS', -1)):
            with self.subTest(vr=vr, value=value):
                self.setUp()
                source = add_grid(rt_object(RTDoseStorage, 'RTDOSE', 'dose'))
                source['NumberOfFrames'] = pydicom.dataelem.DataElement(0x00280008, vr, value, validation_mode=pydicom.config.IGNORE)
                self.put('dose', source)
                with self.assertRaises(engine.BatchError) as caught:
                    engine.run(self.batch, self.output)
                self.assertEqual(caught.exception.blocked['blocked_files'], {'unreadable': 1})

    def test_a_frame_count_that_is_no_number_never_cuts_the_image_data(self):
        path = self.put('dose', add_grid(rt_object(RTDoseStorage, 'RTDOSE', 'dose')))
        data, element = path.read_bytes(), b'\x28\x00\x08\x00IS\x02\x00'
        self.assertEqual(data.count(element + b'2 '), 1)
        path.write_bytes(data.replace(element + b'2 ', element + b'x '))
        with self.assertRaises(engine.BatchError) as caught:
            engine.run(self.batch, self.output)
        self.assertEqual(caught.exception.blocked['blocked_files'], {'unreadable': 1})

    def test_long_number_lists_survive_every_encoding(self):
        # Explicit VR files must store a value over 65,534 bytes as UN; a finely binned histogram gets that long.
        histogram = [f'{n / 1000:.3f}' for n in range(16000)]
        thickness = [f'{n % 97}.25' for n in range(16000)]
        for syntax in (ExplicitVRLittleEndian, ImplicitVRLittleEndian):
            with self.subTest(syntax=syntax.name):
                self.setUp()
                dose = rt_object(RTDoseStorage, 'RTDOSE', 'dose')
                dose.DVHSequence = fx.seq(fx.item(DVHType='CUMULATIVE', DVHNumberOfBins=8000, DVHData=histogram))
                plan = rt_object(RTPlanStorage, 'RTPLAN', 'plan')
                plan.BeamSequence = fx.seq(fx.item(BeamNumber=1, CompensatorSequence=fx.seq(fx.item(
                    CompensatorNumber=1, CompensatorThicknessData=thickness))))
                for name, ds in (('dose', dose), ('plan', plan)):
                    ds.file_meta.TransferSyntaxUID = syntax
                    path = self.put(name, ds)
                    if syntax == ExplicitVRLittleEndian:
                        self.assertIn(b'UN\0\0', path.read_bytes(), 'the fixture must hold a value stored as UN')
                output = self.process()
                self.assertEqual([str(v) for v in output['RTDOSE'].DVHSequence[0].DVHData], histogram)
                compensator = output['RTPLAN'].BeamSequence[0].CompensatorSequence[0]
                self.assertEqual([str(v) for v in compensator.CompensatorThicknessData], thickness)

    def test_links_between_the_objects_follow_the_new_uids(self):
        chain = fx.build_chain()
        source = {name: chain.datasets[name] for name in ('ct1', 'ct2', 'rtstruct', 'plan', 'dose')}
        for name, ds in source.items():
            ds.PatientID = 'SRC'
            if ds.SOPClassUID == CTImageStorage:
                add_grid(ds, frames=1)
            self.put(name, ds)
        output = self.process()
        structure, plan, dose = output['RTSTRUCT'], output['RTPLAN'], output['RTDOSE']
        self.assertEqual(dose.ReferencedRTPlanSequence[0].ReferencedSOPInstanceUID, plan.SOPInstanceUID)
        self.assertEqual(dose.ReferencedStructureSetSequence[0].ReferencedSOPInstanceUID, structure.SOPInstanceUID)
        self.assertEqual(plan.ReferencedStructureSetSequence[0].ReferencedSOPInstanceUID, structure.SOPInstanceUID)
        self.assertEqual(plan.ReferencedDoseSequence[0].ReferencedSOPInstanceUID, dose.SOPInstanceUID)
        # A plan that was not exported keeps a link of its own, and it is not the source UID.
        prior = plan.ReferencedRTPlanSequence[0].ReferencedSOPInstanceUID
        self.assertNotIn(prior, {plan.SOPInstanceUID, chain.external['prior_plan']})
        for keyword in ('StudyInstanceUID', 'FrameOfReferenceUID'):
            self.assertEqual(len({str(ds[keyword].value) for ds in output.values()}), 1, keyword)
            self.assertNotEqual(output['CT'][keyword].value, source['ct1'][keyword].value)


class AdmissionTests(RTBatch):
    def test_dose_and_plan_are_accepted_only_with_their_own_class(self):
        for sop_class, modality, accepted in (
                (RTDoseStorage, 'RTDOSE', True), (RTPlanStorage, 'RTPLAN', True),
                (RTIonPlanStorage, 'RTPLAN', False), (RTDoseStorage, 'RTPLAN', False), (RTPlanStorage, 'RTDOSE', False),
                (RTImageStorage, 'RTPLAN', False), ('1.2.3.4', 'RTDOSE', False), (RTPlanStorage, 'rtplan', False),
                (RTPlanStorage, '', False), (RTImageStorage, 'RTIMAGE', False), (RTBeamsTreatmentRecordStorage, 'RTRECORD', False)):
            with self.subTest(sop_class=str(sop_class), modality=modality):
                ds = rt_object(sop_class, modality, 'pair')
                if accepted:
                    engine.validate(ds)
                    continue
                with self.assertRaises(engine.FileProblem) as raised:
                    engine.validate(ds)
                self.assertEqual(raised.exception.kind, 'unsupported')

    def test_ion_plan_is_named_and_a_wrong_class_is_another_type(self):
        self.put('ion', rt_object(RTIonPlanStorage, 'RTPLAN', 'ion'))
        error = self.blocked()
        self.assertIn('• 1 file is of an unsupported type (RT Ion Plan): 00042/ion.dcm', str(error))
        self.assertEqual(error.blocked['unsupported_types'], {'RTPLAN': 1})
        self.put('swapped', rt_object(RTDoseStorage, 'RTPLAN', 'swapped'))
        self.put('private', rt_object('1.2.3.4', 'RTDOSE', 'private'))
        error = self.blocked()
        self.assertIn('(1 RT Ion Plan, 2 of other types)', str(error))
        self.assertEqual(error.blocked['unsupported_types'], {'RTPLAN': 1, 'other': 2})

    def test_dose_without_a_grid_is_accepted(self):
        ds = rt_object(RTDoseStorage, 'RTDOSE', 'histogram')
        ds.DVHSequence = fx.seq(fx.item(DVHType='CUMULATIVE', DVHNumberOfBins=2, DVHData=['1', '100', '1', '40']))
        self.put('histogram', ds)
        self.assertEqual([str(v) for v in self.process()['RTDOSE'].DVHSequence[0].DVHData], ['1', '100', '1', '40'])

    def test_dose_grid_without_all_its_data_is_reported(self):
        missing, short = (add_grid(rt_object(RTDoseStorage, 'RTDOSE', name)) for name in ('missing', 'short'))
        del missing.PixelData
        short.PixelData = short.PixelData[:-8]
        self.put('missing', missing)
        self.put('short', short)
        error = self.blocked()
        self.assertEqual(error.blocked['blocked_files'], {'incomplete': 1, 'no_image': 1})
        self.assertIn('• 1 image or dose file holds no readable image data: 00042/missing.dcm', str(error))
        self.assertIn('• 1 file is incomplete: 00042/short.dcm', str(error))

    def test_zeros_at_the_end_are_padding_only_behind_a_grid(self):
        # An interrupted copy can end in zeros. Nothing in a plan or a histogram shows that all of it is there.
        histogram, plan = rt_object(RTDoseStorage, 'RTDOSE', 'histogram'), rt_object(RTPlanStorage, 'RTPLAN', 'plan')
        histogram.DVHSequence = fx.seq(fx.item(DVHType='CUMULATIVE', DVHNumberOfBins=1, DVHData=['1', '100']))
        plan.BeamSequence = fx.seq(fx.item(BeamNumber=1, FinalCumulativeMetersetWeight='1'))
        for name, ds in (('grid', add_grid(rt_object(RTDoseStorage, 'RTDOSE', 'grid'))), ('histogram', histogram), ('plan', plan)):
            path = self.put(name, ds)
            path.write_bytes(path.read_bytes() + bytes(512))
        error = self.blocked()
        self.assertEqual(error.blocked['blocked_files'], {'incomplete': 2})
        self.assertIn('• 2 files are incomplete: 00042/histogram.dcm and 00042/plan.dcm', str(error))

    def test_damaged_dose_scaling_or_leaf_positions_stop_the_file(self):
        for keyword, name in (('DoseGridScaling', 'dose'), ('GridFrameOffsetVector', 'dose'), ('LeafJawPositions', 'plan')):
            with self.subTest(keyword):
                ds = add_grid(rt_object(RTDoseStorage, 'RTDOSE', name)) if name == 'dose' else rt_object(RTPlanStorage, 'RTPLAN', name)
                target = ds
                if name == 'plan':
                    ds.BeamSequence = fx.seq(fx.item(ControlPointSequence=fx.seq(fx.item(BeamLimitingDevicePositionSequence=fx.seq(
                        fx.item(RTBeamLimitingDeviceType='MLCX'))))))
                    target = ds.BeamSequence[0].ControlPointSequence[0].BeamLimitingDevicePositionSequence[0]
                target[keyword] = pydicom.DataElement(pydicom.datadict.tag_for_keyword(keyword), 'LO', '-5.0\\#####\\5.0')
                with self.assertRaises(engine.FileProblem) as raised:
                    engine.validate(ds)
                self.assertEqual(raised.exception.kind, 'unreadable')

    def test_overlay_and_burned_in_text_stop_these_objects_too(self):
        overlay, burned = (add_grid(rt_object(RTDoseStorage, 'RTDOSE', name)) for name in ('overlay', 'burned'))
        overlay.add_new(0x60003000, 'OW', b'\0\0')
        burned.BurnedInAnnotation = 'YES'
        self.put('overlay', overlay)
        self.put('burned', burned)
        self.assertEqual(self.blocked().blocked['blocked_files'], {'burned_in': 1, 'overlay': 1})

    def test_a_folder_with_only_rt_files_is_not_taken_for_the_home_of_a_study(self):
        image = add_grid(rt_object(CTImageStorage, 'CT', 'image'), frames=1)
        self.put('image', image, '60001')
        for name, sop_class, modality in (('dose', RTDoseStorage, 'RTDOSE'), ('plan', RTPlanStorage, 'RTPLAN'),
                                          ('structures', RTStructureSetStorage, 'RTSTRUCT')):
            self.put(name, rt_object(sop_class, modality, name), '60002')
        message = str(self.blocked())
        self.assertIn('Patient folders 60001 and 60002 contain images from the same study.', message)
        self.assertRegex(message, r'• directly inside 60002 \(3 files, .*\), likely misfiled')
        self.assertNotRegex(message, r'60001 \(.*\), likely misfiled')


if __name__ == '__main__':
    unittest.main()
