"""Links between patient folders: one series in two of them, and files that refer to files of another patient. All data is synthetic."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pydicom
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence
from pydicom.uid import RTDoseStorage, RTPlanStorage

from test_blocked_files import NAME, OTHER
from test_engine import engine
from test_leave_out import LeaveOutCase, reference, uid, verify_output
from test_rt_dose_plan import add_grid, rt_object

CLASSES = {'RTPLAN': RTPlanStorage, 'RTDOSE': RTDoseStorage}


def items(keyword, value):
    item = Dataset()
    setattr(item, keyword, value)
    return Sequence([item])


class LinkCase(LeaveOutCase):
    def setUp(self):
        super().setUp()
        self.own = self.put('60001/T2/IM0001.dcm')
        self.other = self.put('60002/T2/IM0001.dcm', name=OTHER)
        self.put('60003/T2/IM0001.dcm')

    def rt(self, relative, modality, study, **values):
        path, folder = self.source / relative, relative.split('/')[0]
        path.parent.mkdir(parents=True, exist_ok=True)
        ds = rt_object(CLASSES[modality], modality, relative)
        if modality == 'RTDOSE':
            add_grid(ds)
        ds.PatientName, ds.PatientID = OTHER if folder == '60002' else NAME, '7' + folder
        ds.StudyInstanceUID, ds.FrameOfReferenceUID = study, uid()
        for keyword, value in values.items():
            setattr(ds, keyword, value)
        ds.save_as(path, enforce_file_format=True)
        return ds

    def image(self, **values):
        """One more image in 60001 with these attributes."""
        return self.put('60001/T2/IM0002.dcm', study=self.own.StudyInstanceUID, SeriesInstanceUID=self.own.SeriesInstanceUID, **values)

    def assert_linked(self, headline):
        """The batch stops with this message until both folders are left out."""
        for patients, offered in ([], ['60001', '60002']), (['60001'], ['60002']), (['60002'], ['60001']):
            error = self.stopped(patients=patients)
            self.assertEqual(str(error).splitlines()[0], headline)
            self.assertEqual(self.offer(error), (offered, 1))
        self.assertEqual(self.scan(patients=['60001', '60002'])[0], ['60003/T2/IM0001.dcm'])
        return str(self.stopped()).splitlines()


class SeriesTests(LinkCase):
    def test_one_series_in_two_folders(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, SeriesInstanceUID=self.own.SeriesInstanceUID)
        lines = self.assert_linked('Patient folders 60001 and 60002 contain files of the same series.')
        self.assertEqual([line.split(' (')[0] for line in lines[1:3]], ['• 60001/T2', '• 60002/T1'])
        self.assertEqual(lines[3], 'One series belongs to one patient. In one batch it would link different patient numbers.')

    def test_a_split_study_is_not_reported_as_a_shared_series_as_well(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, study=self.own.StudyInstanceUID, SeriesInstanceUID=self.own.SeriesInstanceUID)
        message = str(self.stopped())
        self.assertIn('from the same study', message)
        self.assertNotIn('Also found', message)

    def test_beside_another_problem_and_in_two_groups(self):
        self.put('60002/T1/IM0001.dcm', name=OTHER, SeriesInstanceUID=self.own.SeriesInstanceUID)
        series = self.put('60004/T2/IM0001.dcm').SeriesInstanceUID
        self.put('60005/T2/IM0001.dcm', SeriesInstanceUID=series)
        lines = str(self.stopped()).splitlines()
        self.assertEqual((lines[0], lines[1]), ('Patient folders 60001, 60002, 60004 and 60005 share series.', 'Same series in 60001 and 60002:'))
        study = self.put('60006/T2/IM0001.dcm').StudyInstanceUID
        self.put('60007/T2/IM0001.dcm', study=study)
        self.assertIn('Also found: a series shared between folders (60001 and 60002; 60004 and 60005).', str(self.stopped()))


class ReferenceTests(LinkCase):
    """Any file, any attribute, any level."""
    def test_images(self):
        sop, study, series = self.other.SOPInstanceUID, self.other.StudyInstanceUID, self.other.SeriesInstanceUID
        for values in ({'ReferencedImageSequence': Sequence([reference(sop)])},
                       {'SourceImageSequence': Sequence([reference(sop)])},
                       {'DerivationCodeSequence': items('SourceImageSequence', Sequence([reference(sop)]))},
                       {'ReferencedStudySequence': Sequence([reference(study)])},
                       {'RequestAttributesSequence': items('StudyInstanceUID', study)},
                       {'ReferencedSeriesSequence': items('SeriesInstanceUID', series)},
                       {'ReferencedImageSequence': items('ReferencedFrameOfReferenceUID', series)},
                       {'SOPInstanceUIDOfConcatenationSource': sop}):
            with self.subTest(list(values)):
                self.image(**values)
                lines = self.assert_linked('An image in patient folder 60001 refers to images in patient folder 60002.')
                self.assertTrue(lines[1].startswith('• 60001/T2/IM0002.dcm (MR series'), lines[1])
                self.assertIn(' refers to images in 60002/T2 (1 file, MR series', lines[1])
                self.assertEqual(lines[2], 'Files that refer to each other must be in the folder of one patient, or the output would link '
                                           'different patient numbers.')

    def test_plans_doses_and_structure_sets(self):
        study, theirs = self.own.StudyInstanceUID, self.other.StudyInstanceUID
        structures = self.structures('60002/RT/RS1.dcm', theirs, [self.other.SOPInstanceUID], PatientName=OTHER)
        plan, dose = self.rt('60002/RT/RP1.dcm', 'RTPLAN', theirs), self.rt('60002/RT/RD1.dcm', 'RTDOSE', theirs)
        path = '60001/RT/X1.dcm'
        for words, make in (
                ('A treatment plan in patient folder 60001 refers to a structure set in', lambda: self.rt(
                    path, 'RTPLAN', study, ReferencedStructureSetSequence=Sequence([reference(structures.SOPInstanceUID)]))),
                ('A treatment plan in patient folder 60001 refers to a dose file in', lambda: self.rt(
                    path, 'RTPLAN', study, ReferencedDoseSequence=Sequence([reference(dose.SOPInstanceUID)]))),
                ('A treatment plan in patient folder 60001 refers to a treatment plan in', lambda: self.rt(
                    path, 'RTPLAN', study, ReferencedRTPlanSequence=Sequence([reference(plan.SOPInstanceUID)]))),
                ('A dose file in patient folder 60001 refers to a treatment plan in', lambda: self.rt(
                    path, 'RTDOSE', study, ReferencedRTPlanSequence=Sequence([reference(plan.SOPInstanceUID)]))),
                ('A dose file in patient folder 60001 refers to files in', lambda: self.rt(
                    path, 'RTDOSE', study, ReferencedRTPlanSequence=Sequence([reference(plan.SOPInstanceUID)]),
                    ReferencedImageSequence=Sequence([reference(self.other.SOPInstanceUID)]))),
                ('A structure set in patient folder 60001 refers to a structure set in', lambda: self.structures(
                    path, study, [self.own.SOPInstanceUID], PredecessorStructureSetSequence=Sequence([reference(structures.SOPInstanceUID)])))):
            with self.subTest(words):
                make()
                self.assert_linked(f'{words} patient folder 60002.')

    def test_the_two_sides_are_told_apart_if_they_are_of_one_kind(self):
        self.put('60001/T1/IM0001.dcm', ReferencedImageSequence=Sequence([reference(self.other.SOPInstanceUID)]), PatientID='', name='',
                 FrameOfReferenceUID=uid())
        fix = self.assert_linked('An image in patient folder 60001 refers to images in patient folder 60002.')[-1]
        self.assertTrue(fix.startswith('To fix: if the image listed in 60001 belongs to the patient in 60002, move it there. '
                                       'Otherwise export the image listed in 60001 again with the right patient and references, '), fix)

    def test_a_series_is_named_beside_a_file_of_another_series(self):
        """Moving the file alone would not help, so it is not suggested."""
        loose = self.put('60002/T1/IM0001.dcm', name='', PatientID='', FrameOfReferenceUID=uid())
        values = dict(SourceImageSequence=Sequence([reference(loose.SOPInstanceUID)]), FrameOfReferenceUID=uid())
        for series, suggested in ((loose.SeriesInstanceUID, True), (self.other.SeriesInstanceUID, False)):
            self.put('60001/X/IM0001.dcm', ReferencedSeriesSequence=items('SeriesInstanceUID', series), **values)
            message = str(self.stopped())
            self.assertIn('60002/T1', message)
            self.assertEqual('60002/T2' in message, not suggested)
            self.assertEqual('move them there' in message, suggested, message)

    def test_a_whole_series_takes_one_line(self):
        for number in range(2, 40):
            self.put(f'60001/T2/IM{number:04}.dcm', study=self.own.StudyInstanceUID, SeriesInstanceUID=self.own.SeriesInstanceUID,
                     ReferencedImageSequence=Sequence([reference(self.other.SOPInstanceUID)]))
        self.rt('60001/RT/RP1.dcm', 'RTPLAN', self.own.StudyInstanceUID, ReferencedImageSequence=Sequence([reference(self.other.SOPInstanceUID)]))
        lines = self.assert_linked('39 files in patient folder 60001 refer to images in patient folder 60002.')
        self.assertTrue(lines[1].startswith('• 60001/RT/RP1.dcm (RTPLAN series'), lines[1])
        self.assertTrue(lines[2].startswith('• 60001/T2 (38 files, MR series') and ' refer to images in 60002/T2 (1 file' in lines[2], lines[2])
        self.assertEqual(len(lines), 5)

    def test_beside_another_problem(self):
        self.image(ReferencedImageSequence=Sequence([reference(self.other.SOPInstanceUID)]))
        study = self.put('60004/T2/IM0001.dcm').StudyInstanceUID
        self.put('60005/T2/IM0001.dcm', study=study)
        self.assertIn('Also found: 1 image referring to images in another patient folder (60001 and 60002).', str(self.stopped()))

    def test_files_that_are_left_out_by_type_count(self):
        self.put('60001/SEG/IM0001.dcm', SOPClassUID='1.2.840.10008.5.1.4.1.1.66.4', Modality='SEG',
                 ReferencedSeriesSequence=items('ReferencedInstanceSequence', Sequence([reference(self.other.SOPInstanceUID)])))
        error = self.stopped('unsupported')
        self.assertTrue(str(error).startswith('A file in patient folder 60001 refers to images in patient folder 60002.'), error)
        self.assertEqual(self.offer(error), (['60001', '60002'], 1))

    def test_a_uid_declared_as_text_or_in_a_damaged_file_counts(self):
        path = self.source / '60001/T2/IM0002.dcm'
        for damaged in (False, True):
            self.image()
            ds, item = pydicom.dcmread(path), Dataset()
            item.add(DataElement(0x00081155, 'LO', self.other.SOPInstanceUID))
            ds.ReferencedImageSequence = Sequence([item])
            ds.save_as(path, enforce_file_format=True)
            if damaged:
                path.write_bytes(path.read_bytes()[:-3])
            with self.subTest(damaged=damaged):
                self.assertIn('An image in patient folder 60001 refers to images in patient folder 60002.',
                              str(self.stopped(patients=['60001'] if damaged else [])))

    def test_what_does_not_stop_the_batch(self):
        """References inside a patient folder, to nothing in the batch, and UIDs that name no file, series or study."""
        absent, device = uid(), uid()
        plan = self.rt('60001/RT/RP1.dcm', 'RTPLAN', self.own.StudyInstanceUID)
        self.rt('60001/RT/RD1.dcm', 'RTDOSE', self.own.StudyInstanceUID, ReferencedRTPlanSequence=Sequence([reference(plan.SOPInstanceUID)]))
        self.image(ReferencedImageSequence=Sequence([reference(self.own.SOPInstanceUID), reference(absent)]), DeviceUID=device,
                   ReferencedStudySequence=Sequence([reference(self.own.StudyInstanceUID)]),
                   RequestAttributesSequence=items('StudyInstanceUID', self.own.StudyInstanceUID))
        self.put('60002/T2/IM0002.dcm', name=OTHER, study=self.other.StudyInstanceUID, SeriesInstanceUID=self.other.SeriesInstanceUID,
                 ReferencedImageSequence=Sequence([reference(absent)]), DeviceUID=device)
        self.assertEqual(len(self.scan()[0]), 7)

    def test_copies_are_reported_as_copies_only(self):
        self.put('60001/T1/IM0001.dcm', SOPInstanceUID=self.other.SOPInstanceUID)
        self.image(ReferencedImageSequence=Sequence([reference(self.other.SOPInstanceUID)]))
        message = str(self.stopped())
        self.assertIn('contain two files with the same instance UID but different content', message)
        self.assertNotIn('Also found', message)


class SeparateUIDTests(LinkCase):
    """Each patient folder has its own new UIDs, so that nothing it has in common with another shows in the output."""
    def written(self):
        """{patient folder: [datasets]} of the output."""
        found = {}
        for path in sorted(self.output.rglob('*.dcm')):
            found.setdefault(path.relative_to(self.output).parts[0], []).append(pydicom.dcmread(path))
        return found

    def test_what_two_folders_have_in_common_gets_different_uids(self):
        absent, device, clock, study = uid(), uid(), uid(), uid()
        for folder, name in (('60001', NAME), ('60002', OTHER)):
            for number in (2, 3):
                self.put(f'{folder}/T3/IM000{number}.dcm', name=name, DeviceUID=device, SynchronizationFrameOfReferenceUID=clock,
                         FailedSOPInstanceUIDList=[absent, device], ReferencedStudySequence=Sequence([reference(study)]),
                         ReferencedImageSequence=Sequence([reference(absent)]))
        self.run_batch()
        seen = {}
        for folder, files in self.written().items():
            named = [(ds.DeviceUID, ds.SynchronizationFrameOfReferenceUID, ds.ReferencedStudySequence[0].ReferencedSOPInstanceUID,
                      ds.ReferencedImageSequence[0].ReferencedSOPInstanceUID, *ds.FailedSOPInstanceUIDList) for ds in files if 'DeviceUID' in ds]
            if named:
                self.assertEqual((len(named), len(set(named))), (2, 1))     # the same in all files of one patient
                self.assertEqual((named[0][3], named[0][0]), named[0][4:])
                seen[folder] = set(named[0])
        self.assertEqual([len(found) for found in seen.values()], [4, 4])
        self.assertFalse(seen['60001'] & seen['60002'])
        self.assertFalse((seen['60001'] | seen['60002']) & {absent, device, clock, study})
        verify_output.verify(self.output, engine)

    def test_references_inside_a_folder_still_lead_to_their_files(self):
        plans, structures = {}, {}
        for folder, image in (('60001', self.own), ('60002', self.other)):
            study = image.StudyInstanceUID
            structures[folder] = self.structures(f'{folder}/RT/RS1.dcm', study, [image.SOPInstanceUID], PatientName=image.PatientName)
            plans[folder] = self.rt(f'{folder}/RT/RP1.dcm', 'RTPLAN', study,
                                    ReferencedStructureSetSequence=Sequence([reference(structures[folder].SOPInstanceUID)]))
            self.rt(f'{folder}/RT/RD1.dcm', 'RTDOSE', study, ReferencedRTPlanSequence=Sequence([reference(plans[folder].SOPInstanceUID)]))
        _, report = self.run_batch()
        self.assertEqual(report['rtstruct_image_references'], {'in_output': 2, 'not_in_output': 0, 'in_other_patient': 0})
        written = self.written()
        for folder in ('60001', '60002'):
            files = {ds.Modality: ds for ds in written[folder]}
            self.assertEqual(files['RTDOSE'].ReferencedRTPlanSequence[0].ReferencedSOPInstanceUID, files['RTPLAN'].SOPInstanceUID)
            self.assertEqual(files['RTPLAN'].ReferencedStructureSetSequence[0].ReferencedSOPInstanceUID, files['RTSTRUCT'].SOPInstanceUID)
            self.assertEqual(files['RTSTRUCT'].ReferencedImageSequence[0].ReferencedSOPInstanceUID, files['MR'].SOPInstanceUID)
            self.assertEqual(len({ds.StudyInstanceUID for ds in written[folder]}), 1)
        verify_output.verify(self.output, engine)

    def test_verification_rejects_any_uid_in_two_folders(self):
        self.image(DeviceUID=uid())
        self.run_batch()
        ours, theirs = (next(self.output.glob(f'{folder}/*/*.dcm')) for folder in ('60001', '60002'))
        other = pydicom.dcmread(theirs)
        series = {path: path.read_bytes() for path in ours.parent.glob('*.dcm')}
        for values, message in ((dict(StudyInstanceUID=other.StudyInstanceUID), verify_output.E_LINK),
                                (dict(SeriesInstanceUID=other.SeriesInstanceUID), verify_output.E_LINK),
                                (dict(ReferencedImageSequence=Sequence([reference(other.SOPInstanceUID)])), verify_output.E_LINK),
                                (dict(ReferencedImageSequence=items('ReferencedFrameOfReferenceUID', other.StudyInstanceUID)), verify_output.E_LINK),
                                (dict(ReferencedImageSequence=Sequence([reference(other.FrameOfReferenceUID)])), verify_output.E_LINK),
                                (dict(FrameOfReferenceUID=other.FrameOfReferenceUID), verify_output.E_STRUCTURE)):
            with self.subTest(list(values)):
                for path in series:                         # all files of a series, or it would disagree with itself
                    ds = pydicom.dcmread(path)
                    for keyword, value in values.items():
                        setattr(ds, keyword, value)
                    ds.save_as(path, enforce_file_format=True)
                with self.assertRaises(engine.BatchError) as caught:
                    verify_output.verify(self.output, engine)
                self.assertEqual(str(caught.exception), message)
                for path, content in series.items():
                    path.write_bytes(content)
                verify_output.verify(self.output, engine)

    def test_uids_of_definitions_may_be_the_same(self):
        """The coding scheme and the class of a file say nothing about a patient."""
        for folder, name in (('60001', NAME), ('60002', OTHER)):
            code = Dataset()
            code.CodeValue, code.CodingSchemeDesignator, code.CodeMeaning, code.ContextUID = 'T1', '99TEST', 'Test', '1.2.840.10008.6.1.1'
            self.put(f'{folder}/T3/IM0002.dcm', name=name, AnatomicRegionSequence=Sequence([code]))
        self.run_batch()
        verify_output.verify(self.output, engine)


if __name__ == '__main__':
    unittest.main()
