"""--keep-intervals: which dates and times stay, how they are moved, and what the checks reject. All values are invented."""
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pydicom
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence

import canary_fixtures as fx
from test_engine import ENGINE, engine, make_dicom
from test_registration import DeformableSpatialRegistrationStorage, SpatialRegistrationStorage, registration

FIRST, SECOND = '00001', '00002'


def number(text):
    return datetime.strptime(text, '%Y%m%d').date()


def seconds(text):
    return int(text[:2]) * 3600 + int(text[2:4]) * 60 + float(text[4:])


class KeepIntervalsCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ['DICOM_TEST_TMPDIR'])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'input'
        self.output = self.root / 'output'
        self.events = []

    def add(self, folder, name, ref=None, sop=None, study=None, series=None, **values):
        path = self.source / folder / name
        make_dicom(path, identity=f'source-{int(folder)}', ref=ref, sop=sop, study=study, series=series)
        ds = pydicom.dcmread(path)
        del ds.PatientBirthDate
        for keyword, value in values.items():
            setattr(ds, keyword, value)
        ds.save_as(path, enforce_file_format=True)
        return ds

    def run_engine(self, days=(1000,), keep_intervals=True, **options):
        given = iter(days)
        with patch.object(engine.shift_dates, 'secrets', SimpleNamespace(randbelow=lambda _n: next(given) - 365)):
            return engine.run(self.source, self.output, progress=lambda event, **v: self.events.append((event, v)),
                              keep_intervals=keep_intervals, **options)

    def read(self, folder=FIRST):
        """The output files of a patient folder, by the InstanceNumber that the test gave them."""
        files = [pydicom.dcmread(path) for path in sorted((self.output / folder).rglob('*.dcm'))]
        return {int(ds.get('InstanceNumber', index)): ds for index, ds in enumerate(files)}

    def report(self):
        return json.loads((self.output / 'anonymization-report.json').read_text())

    def intervals(self):
        return self.report()['time_intervals']


class MovedDatesTests(KeepIntervalsCase):
    def test_without_the_option_nothing_changes(self):
        self.add(FIRST, 'a.dcm', StudyDate='20200301', StudyTime='101500')
        self.run_engine(keep_intervals=False)
        ds = self.read()[0]
        self.assertEqual((ds.StudyDate, ds.StudyTime, ds.LongitudinalTemporalInformationModified), ('', '', 'REMOVED'))
        self.assertNotIn('time_intervals', self.report())
        self.assertEqual(self.report()['policy'], engine.POLICY)
        self.assertNotIn('time_intervals', dict(self.events)['scan'])
        self.assertNotIn('time_intervals', dict(self.events)['complete'])
        self.assertIn('no dates/times', self.report()['self_audit']['checks'])

    def test_day_differences_are_kept_with_one_number_for_each_folder(self):
        for folder in (FIRST, SECOND):
            for index, day in enumerate(('20200301', '20200530', '20210301'), 1):
                self.add(folder, f'{index}.dcm', InstanceNumber=index, StudyDate=day, SeriesDate=day, AcquisitionDate=day, ContentDate=day)
        self.run_engine(days=(400, 3000))
        for folder, shift in ((FIRST, 400), (SECOND, 3000)):
            files = self.read(folder)
            written = [number(files[index].StudyDate) for index in (1, 2, 3)]
            self.assertEqual([(number(source) - out).days for source, out in zip(('20200301', '20200530', '20210301'), written)], [shift] * 3)
            self.assertEqual([(out - written[0]).days for out in written], [0, 90, 365])
            for ds in files.values():
                self.assertEqual({ds.SeriesDate, ds.AcquisitionDate, ds.ContentDate}, {ds.StudyDate})
                self.assertEqual(ds.LongitudinalTemporalInformationModified, 'MODIFIED')
                self.assertEqual(ds.DeidentificationMethod, engine.OUTPUT_MARKERS['DeidentificationMethod'])
                self.assertNotIn('DeidentificationMethodCodeSequence', ds)
        counts = dict(folders_moved=2, folders_not_moved=0, values_not_kept=0)
        self.assertEqual(self.intervals(), counts)
        self.assertEqual(dict(self.events)['scan']['time_intervals'], counts)
        self.assertEqual(dict(self.events)['complete']['time_intervals'], counts)
        self.assertIn('random number of days', self.report()['policy']['dates_times'])
        self.assertEqual(self.report()['policy']['version'], engine.POLICY['version'])
        self.assertIn('only listed dates, each patient folder moved by one number of days; times counted from the first of each day',
                      self.report()['self_audit']['checks'])

    def test_random_number_stays_in_its_range(self):
        for bound, expected in ((lambda n: 0, 365), (lambda n: n - 1, 3650)):
            with patch.object(engine.shift_dates.secrets, 'randbelow', bound):
                self.assertEqual(engine.shift_dates.Intervals().days(FIRST), expected)

    def test_times_count_from_the_first_of_the_day_and_keep_their_fractions(self):
        day = dict(StudyDate='20200301', AcquisitionDate='20200301')
        self.add(FIRST, '1.dcm', InstanceNumber=1, StudyTime='093000.75', AcquisitionTime='100000.1', **day)
        self.add(FIRST, '2.dcm', InstanceNumber=2, StudyTime='093000.75', AcquisitionTime='100007.350000', **day)
        self.add(FIRST, '3.dcm', InstanceNumber=3, AcquisitionDateTime='20200302143000.5', FrameReferenceDateTime='20200302143010')
        self.run_engine()
        files = self.read()
        self.assertEqual([files[1].StudyTime, files[1].AcquisitionTime, files[2].AcquisitionTime], ['000000.75', '003000.1', '003007.350000'])
        moved = (number('20200302') - timedelta(1000)).strftime('%Y%m%d')
        self.assertEqual([files[3].AcquisitionDateTime, files[3].FrameReferenceDateTime], [moved + '000000.5', moved + '000010'])
        written = b''.join(path.read_bytes() for path in self.output.rglob('*.dcm'))
        for clock in (b'093000', b'100000', b'100007', b'143000', b'143010', b'20200301', b'20200302'):
            self.assertNotIn(clock, written)

    def test_contrast_before_the_first_acquisition_gives_the_delay(self):
        self.add(FIRST, '1.dcm', AcquisitionDate='20200301', AcquisitionTime='100500', ContrastBolusStartTime='100000',
                 ContrastBolusStopTime='100030')
        self.run_engine()
        ds = self.read()[0]
        self.assertEqual((ds.ContrastBolusStartTime, ds.ContrastBolusStopTime, ds.AcquisitionTime), ('000000', '000030', '000500'))

    def test_contrast_time_of_an_enhanced_item_takes_the_date_of_the_file(self):
        item = Dataset()
        item.ContrastBolusStartTime = '100000'
        self.add(FIRST, '1.dcm', AcquisitionDateTime='20200301100500', ContrastAdministrationProfileSequence=Sequence([item]))
        self.run_engine()
        ds = self.read()[0]
        self.assertEqual(ds.ContrastAdministrationProfileSequence[0].ContrastBolusStartTime, '000000')
        self.assertEqual(ds.AcquisitionDateTime[8:], '000500')

    def test_around_midnight_dates_stay_and_times_are_emptied(self):
        self.add(FIRST, '1.dcm', InstanceNumber=1, StudyDate='20200301', StudyTime='233000')
        self.add(FIRST, '2.dcm', InstanceNumber=2, StudyDate='20200302', StudyTime='002000', AcquisitionDateTime='20200302002000')
        self.add(FIRST, '3.dcm', InstanceNumber=3, StudyDate='20200310', StudyTime='120000')
        self.run_engine()
        files = self.read()
        self.assertEqual([files[1].StudyTime, files[2].StudyTime, files[2].AcquisitionDateTime, files[3].StudyTime], ['', '', '', '000000'])
        self.assertEqual((number(files[2].StudyDate) - number(files[1].StudyDate)).days, 1)
        self.assertEqual(self.intervals()['values_not_kept'], 3)

    def test_more_than_six_hours_from_midnight_keeps_the_times(self):
        self.add(FIRST, '1.dcm', InstanceNumber=1, StudyDate='20200301', StudyTime='170000')
        self.add(FIRST, '2.dcm', InstanceNumber=2, StudyDate='20200302', StudyTime='090000')
        self.run_engine()
        self.assertEqual([ds.StudyTime for ds in self.read().values()], ['000000', '000000'])

    def test_injection_before_midnight_empties_both_days(self):
        self.add(FIRST, '1.dcm', InstanceNumber=1, StudyDate='20200301', StudyTime='090000')
        self.add(FIRST, '2.dcm', InstanceNumber=2, AcquisitionDate='20200302', AcquisitionTime='000500', ContrastBolusStartTime='235500')
        self.run_engine()
        files = self.read()
        self.assertEqual([files[1].StudyTime, files[2].AcquisitionTime, files[2].ContrastBolusStartTime], ['', '', ''])
        self.assertTrue(files[1].StudyDate and files[2].AcquisitionDate)

    def test_invalid_and_partial_values_are_emptied_counted_and_never_first(self):
        bad = dict(SeriesDate='20200230', SeriesTime='080000',          # no such day, so its time goes too
                   ContentDate='19840101', ContentTime='070000',        # before 1985
                   AcquisitionDate='20990101', AcquisitionDateTime='20200301060000+0100')
        self.add(FIRST, '1.dcm', InstanceNumber=1, StudyDate='20200301', StudyTime='000000.000', **bad)
        self.add(FIRST, '2.dcm', InstanceNumber=2, StudyDate='20200301', StudyTime='1000', AcquisitionTime='050000')
        self.add(FIRST, '3.dcm', InstanceNumber=3, StudyDate='20200301', StudyTime='120000', ContentDate='20200301', ContentTime='240000')
        self.run_engine()
        files = self.read()
        one = files[1]
        self.assertEqual([one.StudyTime, one.SeriesDate, one.SeriesTime, one.ContentDate, one.ContentTime, one.AcquisitionDate,
                          one.AcquisitionDateTime], [''] * 7)
        self.assertTrue(one.StudyDate)
        self.assertEqual([files[2].StudyTime, files[2].AcquisitionTime], ['', ''])        # a time without a date
        self.assertEqual((files[3].StudyTime, files[3].ContentTime), ('000000', ''))
        self.assertEqual(self.intervals()['values_not_kept'], 10)

    def test_birth_date_and_wrong_representation_are_not_kept(self):
        path = self.source / FIRST / '1.dcm'
        ds = self.add(FIRST, '1.dcm', StudyDate='20200301', SeriesDate='19990505', PatientBirthDate='19990505')
        ds.add_new('ContentDate', 'LO', '20200301')
        ds.save_as(path, enforce_file_format=True)
        self.run_engine()
        ds = self.read()[0]
        self.assertEqual((ds.SeriesDate, ds.get('ContentDate'), ds.PatientBirthDate), ('', '', ''))
        self.assertTrue(ds.StudyDate)

    def test_unlisted_dates_stay_empty(self):
        self.add(FIRST, '1.dcm', StudyDate='20200301', InstanceCreationDate='20200301', InstanceCreationTime='100000',
                 PerformedProcedureStepStartDate='20200301', DateOfLastCalibration='20200301')
        self.run_engine()
        ds = self.read()[0]
        self.assertEqual([ds.InstanceCreationDate, ds.InstanceCreationTime, ds.PerformedProcedureStepStartDate, ds.DateOfLastCalibration],
                         [''] * 4)

    def test_structure_sets_move_the_study_date_and_time_only(self):
        image = pydicom.uid.generate_uid()
        self.add(FIRST, 'a.dcm', sop=image, InstanceNumber=1, StudyDate='20200301', StudyTime='090000')
        self.add(FIRST, 'rs.dcm', ref=image, InstanceNumber=2, StudyDate='20200301', StudyTime='093000', SeriesDate='20200310',
                 SeriesTime='110000', StructureSetDate='20200310', StructureSetTime='110000')
        self.run_engine()
        rt = self.read()[2]
        self.assertEqual((rt.StudyDate, rt.StudyTime), (self.read()[1].StudyDate, '003000'))
        self.assertEqual([rt.SeriesDate, rt.SeriesTime, rt.StructureSetDate, rt.StructureSetTime], [''] * 4)
        self.assertEqual(self.intervals()['values_not_kept'], 0)


    def test_dose_and_plan_files_move_the_study_date_and_time_only(self):
        for modality in ('RTDOSE', 'RTPLAN'):
            with self.subTest(modality):
                ds = Dataset()
                ds.Modality, ds.StudyDate, ds.SeriesDate = modality, '20200301', '20200310'
                intervals = engine.shift_dates.Intervals(lambda _folder: 1000)
                intervals.add(FIRST, ds, True)
                intervals.plan()
                values = intervals.shifts[FIRST].file(ds).values(ds)
                self.assertEqual(list(values.values()), [(number('20200301') - timedelta(1000)).strftime('%Y%m%d')])     # the series date is left to clean()


class FoldersNotMovedTests(KeepIntervalsCase):
    def not_moved(self, folders=1):
        self.run_engine(days=(1000,) * 3)
        ds = next(iter(self.read().values()))
        self.assertEqual((ds.get('StudyDate', ''), ds.LongitudinalTemporalInformationModified), ('', 'REMOVED'))
        self.assertEqual(self.intervals()['folders_not_moved'], folders)

    def test_recorded_age_of_90(self):
        self.add(FIRST, '1.dcm', StudyDate='20200301', PatientAge='090Y')
        self.not_moved()

    def test_age_that_reaches_90_at_a_later_date(self):
        self.add(FIRST, '1.dcm', StudyDate='20180301', PatientAge='088Y')
        self.add(FIRST, '2.dcm', StudyDate='20200301')
        self.not_moved()

    def test_age_89_on_one_date_is_moved(self):
        self.add(FIRST, '1.dcm', StudyDate='20200301', PatientAge='089Y')
        self.run_engine()
        self.assertEqual(self.intervals()['folders_moved'], 1)

    def test_birth_date_90_years_before_a_date(self):
        self.add(FIRST, '1.dcm', StudyDate='20200301', PatientBirthDate='19290101')
        self.not_moved()

    def test_birth_date_in_another_form(self):
        self.add(FIRST, '1.dcm', StudyDate='20200301', PatientBirthDate='1920.01.01')
        self.not_moved()

    def test_a_left_out_file_that_cannot_be_read_through(self):
        intervals = engine.shift_dates.Intervals()
        ds = Dataset()
        ds.StudyDate = '20200301'
        intervals.add(FIRST, ds, True)
        intervals.add(FIRST, None, False)          # its age could be above the limit
        intervals.plan()
        self.assertEqual(intervals.fields(), dict(folders_moved=0, folders_not_moved=1, values_not_kept=0))

    def test_age_only_in_a_file_that_is_left_out(self):
        self.add(FIRST, '1.dcm', StudyDate='20200301')
        self.add(FIRST, '2.dcm', StudyDate='20200301', PatientAge='095Y', Modality='PT')
        self.not_moved_with_leave_out()

    def not_moved_with_leave_out(self):
        self.run_engine(leave_out=engine.LeaveOut(['unsupported']))
        self.assertEqual(self.intervals()['folders_not_moved'], 1)
        self.assertEqual(self.read()[0].StudyDate, '')

    def test_no_valid_date(self):
        self.add(FIRST, '1.dcm')
        self.add(SECOND, '1.dcm', StudyDate='20200301')
        self.run_engine()
        self.assertEqual(self.intervals(), dict(folders_moved=1, folders_not_moved=1, values_not_kept=0))
        self.assertEqual(self.read(FIRST)[0].LongitudinalTemporalInformationModified, 'REMOVED')
        self.assertEqual(self.read(SECOND)[0].LongitudinalTemporalInformationModified, 'MODIFIED')


class SelfAuditTests(KeepIntervalsCase):
    def fails(self, change, folder_number=2):
        """Publish nothing if the written file number folder_number is changed before the audit reads it."""
        image = pydicom.uid.generate_uid()
        self.add(FIRST, '1.dcm', sop=image, InstanceNumber=1, StudyDate='20200301', StudyTime='090000')
        self.add(FIRST, '2.dcm', InstanceNumber=2, StudyDate='20200301', StudyTime='100000')
        self.add(FIRST, '3.dcm', ref=image, InstanceNumber=3, StudyDate='20200301', StudyTime='093000')
        original, count = engine.mark, [0]

        def mark(ds, patient, moved=False):
            original(ds, patient, moved)
            count[0] += 1
            if ds.InstanceNumber == folder_number:
                change(ds)

        with patch.object(engine, 'mark', mark), self.assertRaises(engine.BatchError) as caught:
            self.run_engine()
        self.assertEqual(str(caught.exception), engine.AUDIT_FAILURE)
        self.assertFalse(self.output.exists())

    def test_another_number_of_days_in_one_file(self):
        self.fails(lambda ds: setattr(ds, 'StudyDate', (number(ds.StudyDate) - timedelta(1)).strftime('%Y%m%d')))

    def test_date_that_was_not_moved(self):
        self.fails(lambda ds: setattr(ds, 'StudyDate', '20200301'))

    def test_time_that_was_not_moved(self):
        self.fails(lambda ds: setattr(ds, 'StudyTime', '100000'))

    def test_time_counted_from_another_moment(self):
        self.fails(lambda ds: setattr(ds, 'StudyTime', '000001'))

    def test_filled_unlisted_date(self):
        self.fails(lambda ds: setattr(ds, 'InstanceCreationDate', '20100101'))

    def test_wrong_marker(self):
        self.fails(lambda ds: setattr(ds, 'LongitudinalTemporalInformationModified', 'REMOVED'))

    def test_other_date_in_a_structure_set(self):
        self.fails(lambda ds: setattr(ds, 'SeriesDate', ds.StudyDate), folder_number=3)


class RegistrationDateTests(KeepIntervalsCase):
    """One planning day is shared by many patients, so a registration moves its study date only."""
    PLANNED = ('SeriesDate', 'ContentDate', 'InstanceCreationDate')

    def setUp(self):
        super().setUp()
        for folder in (FIRST, SECOND):
            for index, sop_class in enumerate((SpatialRegistrationStorage, DeformableSpatialRegistrationStorage)):
                ds = registration(sop_class, name=f'{folder}-{index}', frames=(f'{folder}-fixed', f'{folder}-moving'))
                ds.PatientID, ds.StudyInstanceUID = f'source-{int(folder)}', fx.uid('study', folder)
                ds.StudyDate, ds.StudyTime, ds.SeriesTime, ds.ContentTime = '20200301', '090000', '101500', '101500'
                for keyword in self.PLANNED:
                    setattr(ds, keyword, '20200310')
                path = self.source / folder / f'{index}.dcm'
                path.parent.mkdir(parents=True, exist_ok=True)
                ds.save_as(path, enforce_file_format=True)

    def moved(self, day_, days):
        return (number(day_) - timedelta(days)).strftime('%Y%m%d')

    def test_no_moved_copy_of_the_shared_day_is_written(self):
        self.run_engine(days=(400, 3000))
        for folder, days in ((FIRST, 400), (SECOND, 3000)):
            paths = sorted((self.output / folder).rglob('*.dcm'))
            self.assertEqual(len(paths), 2)
            for path in paths:
                ds = pydicom.dcmread(path)
                self.assertEqual((ds.StudyDate, ds.StudyTime), (self.moved('20200301', days), '000000'))
                self.assertEqual((ds.SeriesDate, ds.SeriesTime, ds.ContentDate, ds.ContentTime), ('', '', '', ''))
                self.assertNotIn(self.moved('20200310', days).encode(), path.read_bytes())
        engine._verify_module().verify(self.output, engine)

    def test_the_self_audit_refuses_a_day_that_is_put_back(self):
        original = engine.mark

        def mark(ds, patient, moved=False):
            original(ds, patient, moved)
            ds.ContentDate = self.moved('20200310', 1000)

        with patch.object(engine, 'mark', mark), self.assertRaises(engine.BatchError) as caught:
            self.run_engine(days=(1000, 1000))
        self.assertEqual(str(caught.exception), engine.AUDIT_FAILURE)
        self.assertFalse(self.output.exists())

    def test_the_output_check_refuses_a_day_that_is_put_back(self):
        self.run_engine(days=(1000, 1000))
        path = next((self.output / FIRST).rglob('*.dcm'))
        ds = pydicom.dcmread(path)
        ds.ContentDate = self.moved('20200310', 1000)
        ds.save_as(path, enforce_file_format=True)
        with self.assertRaises(engine.BatchError) as caught:
            engine._verify_module().verify(self.output, engine)
        self.assertEqual(str(caught.exception), engine._verify_module().E_DATES)

    def test_every_accepted_type_but_the_images_is_in_the_one_set(self):
        self.assertIs(engine.RT_MODALITIES, engine.shift_dates.RT_MODALITIES)
        self.assertEqual(set(engine.POLICY['modalities']) - {'MR', 'CT'}, engine.RT_MODALITIES)


class VerifyOutputTests(KeepIntervalsCase):
    def setUp(self):
        super().setUp()
        self.add(FIRST, '1.dcm', InstanceNumber=1, StudyDate='20200301', StudyTime='090000', AcquisitionDateTime='20200301090500')
        self.add(FIRST, '2.dcm', InstanceNumber=2, StudyDate='20200401')
        self.add(SECOND, '1.dcm', InstanceNumber=1)
        self.run_engine()

    def verify(self):
        events = []
        return engine._verify_module().verify(self.output, engine, progress=lambda event, **v: events.append(event))

    def change(self, **values):
        path = sorted((self.output / FIRST).rglob('*.dcm'))[0]
        ds = pydicom.dcmread(path)
        for keyword, value in values.items():
            setattr(ds, keyword, value)
        ds.save_as(path, enforce_file_format=True)

    def fails(self, message):
        verify_output = engine._verify_module()
        with self.assertRaises(engine.BatchError) as caught:
            self.verify()
        self.assertEqual(str(caught.exception), getattr(verify_output, message))

    def test_good_output_passes(self):
        self.assertEqual(self.verify()['date_shift_check'], 'not_performed')

    def test_filled_unlisted_date(self):
        self.change(InstanceCreationDate='20100101')
        self.fails('E_DATES')

    def test_recent_date(self):
        self.change(StudyDate=date.today().strftime('%Y%m%d'))
        self.fails('E_DATES')

    def test_modified_without_the_report_key(self):
        path = self.output / 'anonymization-report.json'
        report = self.report()
        del report['time_intervals']
        path.write_text(json.dumps(report))
        self.fails('E_AUDIT')

    def test_mixed_markers(self):
        self.change(LongitudinalTemporalInformationModified='REMOVED', StudyDate='', StudyTime='', AcquisitionDateTime='')
        self.fails('E_AUDIT')

    def test_other_number_of_moved_folders(self):
        path = self.output / 'anonymization-report.json'
        report = self.report()
        report['time_intervals']['folders_moved'] = 2
        path.write_text(json.dumps(report))
        self.fails('E_AUDIT')


class CommandLineTests(KeepIntervalsCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(ENGINE), *args], capture_output=True, text=True)

    def test_flag_with_scan_destination_and_not_with_verify_output(self):
        self.add(FIRST, '1.dcm', StudyDate='20200301')
        scan = self.cli('--source', str(self.source), '--scan', '--keep-intervals')
        self.assertEqual(json.loads(scan.stdout.splitlines()[-1])['time_intervals']['folders_moved'], 1)
        run = self.cli('--source', str(self.source), '--destination', str(self.output), '--keep-intervals')
        self.assertEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout.splitlines()[-1])['time_intervals']['folders_moved'], 1)
        self.assertEqual(self.cli('--verify-output', str(self.output), '--keep-intervals').returncode, 2)
        self.assertEqual(self.cli('--verify-output', str(self.output)).returncode, 0)


if __name__ == '__main__':
    unittest.main()
