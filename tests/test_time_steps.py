"""The run says for how many images of a dynamic series the time step is lost with the dates and times.

All data is synthetic.
"""
import unittest

from pydicom.dataset import Dataset
from pydicom.sequence import Sequence

import test_label_names
from test_lost_diffusion import ge_direction

engine = test_label_names.engine

AXIAL, CORONAL = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0], [1.0, 0.0, 0.0, 0.0, 0.0, -1.0]
TIMES = ('101500.000000', '101504.500000', '101509.000000')


def place(z=0.0, orientation=AXIAL, **values):
    return {'ImagePositionPatient': [0.0, 0.0, z], 'ImageOrientationPatient': orientation, 'RepetitionTime': 4.5,
            'EchoTime': 1.8, 'ImageType': ['ORIGINAL', 'PRIMARY', 'M'], **values}


def dynamic(times=TIMES, keyword='AcquisitionTime', **values):
    """Two slices at each time."""
    return [place(z, **{keyword: time}, **values) for time in times for z in (0.0, 3.0)]


class TimeStepRunTests(test_label_names.LabelCase):
    def lost(self, *series, **options):
        """time_steps_removed of a run with these series, each a list of the values of its images."""
        number = len(list(self.root.glob('output*')))
        self.source, self.output = self.root / f'input{number}', self.root / f'output{number}'
        self.events.clear()
        for index, images in enumerate(series):
            first = None
            for count, values in enumerate(images):
                values = dict(values)
                change = values.pop('change', None)
                ds = self.image(name=f'S{index}_{count:03}.dcm', like=first, change=change, **values)
                first = first or ds
        self.run_batch(**options)
        named = dict(self.events)
        counts = [found.get('time_steps_removed') for found in (named['scan'], named['complete'], self.report())]
        self.assertEqual(len(set(counts)), 1)
        return counts[0]

    def test_a_series_whose_times_are_only_clock_times_counts(self):
        for keyword, times in (('AcquisitionTime', TIMES), ('ContentTime', TIMES),
                               ('AcquisitionDateTime', ['20250914' + time for time in TIMES])):
            with self.subTest(keyword):
                self.assertEqual(self.lost(dynamic(times, keyword)), 6)
                self.assertFalse(any(ds.get(keyword) for ds in self.published()))

    def test_time_points_in_the_content_time_beside_one_acquisition_time_count(self):
        images = [dict(image, AcquisitionTime='101500', ContentTime=image['AcquisitionTime']) for image in dynamic()]
        self.assertEqual(self.lost(images), 6)

    def test_the_order_of_the_time_points_is_not_the_step(self):
        images = [dict(image, TemporalPositionIdentifier=index // 2 + 1) for index, image in enumerate(dynamic())]
        self.assertEqual(self.lost(images), 6)

    def test_ct_perfusion_counts(self):
        def ct(ds):
            ds.Modality = 'CT'
            ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = '1.2.840.10008.5.1.4.1.1.2'
        images = [dict(image, change=ct) for image in dynamic()]
        for image in images:
            del image['RepetitionTime'], image['EchoTime']
        self.assertEqual(self.lost(images), 6)

    def test_every_series_is_judged_by_itself_and_counted_whole(self):
        localizer = [place(0.0, CORONAL, AcquisitionTime='100000')]
        self.assertEqual(self.lost(dynamic() + [place(9.0, AcquisitionTime='101500')], localizer, dynamic()), 13)

    def test_a_value_that_stays_and_differs_gives_the_step(self):
        for keyword in ('TriggerTime', 'FrameReferenceTime'):
            with self.subTest(keyword):
                images = [dict(image, **{keyword: index // 2 * 4500}) for index, image in enumerate(dynamic())]
                self.assertIsNone(self.lost(images))
                self.assertEqual(sorted({float(ds[keyword].value) for ds in self.published()}), [0.0, 4500.0, 9000.0])
        images = [dict(image, TemporalResolution=4500) for image in dynamic()]
        self.assertIsNone(self.lost(images))
        self.assertEqual(self.published()[0].TemporalResolution, 4500)

    def test_a_value_that_does_not_differ_or_does_not_stay_gives_nothing(self):
        self.assertEqual(self.lost([dict(image, TriggerTime=0) for image in dynamic()]), 6)
        def text(value):
            return lambda ds: ds.add_new(0x00181060, 'LO', value)
        self.assertEqual(self.lost([dict(image, change=text(str(index))) for index, image in enumerate(dynamic())]), 6)

    def test_functional_mri_has_the_repetition_time_as_its_step(self):
        times = ('101500', '101502.05', '101503.98', '101506')
        self.assertIsNone(self.lost(dynamic(times, RepetitionTime=2000)))
        self.assertEqual(self.published()[0].RepetitionTime, 2000)
        self.assertEqual(self.lost(dynamic(times, RepetitionTime=2500)), 8)

    def test_midnight_does_not_change_the_step(self):
        times = ('235958', '000000', '000002')      # as clock times alone, the median step would be 43199 s
        self.assertIsNone(self.lost(dynamic(times, RepetitionTime=2000)))
        days = ('20250914235956', '20250914235958', '20250915000000')
        self.assertIsNone(self.lost(dynamic(days, 'AcquisitionDateTime', RepetitionTime=2000)))

    def test_an_image_without_a_place_is_counted_with_its_series(self):
        self.assertEqual(self.lost(dynamic() + [{'AcquisitionTime': '101500', 'RepetitionTime': 4.5}]), 7)

    def test_missing_and_invalid_times_say_nothing(self):
        for times in (('', '', ''), ('noon', '256161', '1015'), ('101500', '101500', '101500'), ('101500', 'noon', '')):
            with self.subTest(times=times):
                self.assertIsNone(self.lost(dynamic(times)))
        self.assertIsNone(self.lost(dynamic(('20251399101500', '20251399101504', '2025'), 'AcquisitionDateTime')))

    def test_images_that_differ_in_kind_or_place_do_not_repeat(self):
        for label, values in {'echoes': ({'EchoTime': 2.4}, {'EchoTime': 4.8}),
                              'inversions': ({'InversionTime': 100}, {'InversionTime': 900}),
                              'magnitude and phase': ({}, {'ImageType': ['ORIGINAL', 'PRIMARY', 'P']}),
                              'localizer planes': ({}, {'ImageOrientationPatient': CORONAL}),
                              'slices': ({}, {'ImagePositionPatient': [0.0, 0.0, 3.0]})}.items():
            with self.subTest(label):
                self.assertIsNone(self.lost([place(**{'AcquisitionTime': time, **value}) for time, value in zip(TIMES, values)]))

    def test_images_without_a_place_say_nothing(self):
        images = [{'AcquisitionTime': time, 'RepetitionTime': 4.5} for time in TIMES]
        self.assertIsNone(self.lost(images))

    def test_cine_with_trigger_times_and_repeated_scans_in_separate_series(self):
        cine = [place(AcquisitionTime=time, TriggerTime=index * 40) for index, time in enumerate(TIMES)]
        self.assertIsNone(self.lost(cine, dynamic(('101500',)), dynamic(('102500',))))

    def test_diffusion_series_are_not_counted(self):
        public = [dict(image, DiffusionBValue=0.0 if index < 4 else 700.0) for index, image in enumerate(dynamic())]
        self.assertIsNone(self.lost(public))
        self.assertIsNone(self.lost([dict(image, change=ge_direction) for image in dynamic()]))
        self.assertEqual(self.lost([dict(image, DiffusionBValue=0.0) for image in dynamic()]), 6)


class MovedTimeStepTests(test_label_names.LabelCase):
    """With --keep-intervals the step counts as lost only if the values that carry it are not written."""
    def lost(self, images):
        return TimeStepRunTests.lost(self, images, keep_intervals=True)

    def dated(self, times=TIMES, **values):
        return [dict(image, AcquisitionDate='20250914', **values) for image in dynamic(times)]

    def test_moved_times_keep_the_step(self):
        self.assertIsNone(self.lost(self.dated()))
        self.assertEqual(sorted({str(ds.AcquisitionTime) for ds in self.published()}), ['000000.000000', '000004.500000', '000009.000000'])
        self.assertNotIn('Time steps removed', engine.summary_text(self.report()))
        self.assertIsNone(self.lost(dynamic(['20250914' + time for time in TIMES], 'AcquisitionDateTime')))
        self.assertTrue(all(ds.AcquisitionDateTime for ds in self.published()))

    def test_a_second_clock_that_is_written_keeps_the_step(self):
        images = [dict(image, AcquisitionDateTime=f'20250914{image["AcquisitionTime"]}+0100') for image in self.dated()]
        self.assertIsNone(self.lost(images))

    def test_values_that_are_not_written_lose_it(self):
        midnight = [dict(image, AcquisitionDate=day) for day, time in
                    (('20250914', '235950'), ('20250914', '235954.5'), ('20250915', '000003.5'))
                    for image in dynamic((time,))]
        days = [dict(image, AcquisitionDate=day) for day in ('20250914', '20250916')
                for image in dynamic(('101500',) if day.endswith('4') else ('101504.5',))]
        for label, images in (('no date', dynamic()), ('folder not moved', self.dated(PatientAge='095Y')),
                              ('around midnight', midnight), ('hours between days', days),
                              ('midnight stands for unknown', self.dated(('000000', '000004.5', '000009'))),
                              ('time zone', dynamic([f'20250914{time}+0100' for time in TIMES], 'AcquisitionDateTime'))):
            with self.subTest(label):
                self.assertEqual(self.lost(images), len(images))


def holder(**values):
    item = Dataset()
    for keyword, value in values.items():
        setattr(item, keyword, value)
    return Sequence([item])


class MultiFrameTests(unittest.TestCase):
    def image(self, times=TIMES, key='FrameAcquisitionDateTime', offsets=None):
        ds = Dataset()
        ds.Modality, ds.ImageType = 'MR', ['ORIGINAL', 'PRIMARY']
        ds.SharedFunctionalGroupsSequence = holder(PlaneOrientationSequence=holder(ImageOrientationPatient=AXIAL),
                                                   MRTimingAndRelatedParametersSequence=holder(RepetitionTime=4.5))
        frames = []
        for index, time in enumerate(times):
            [frame] = holder(PlanePositionSequence=holder(ImagePositionPatient=[0.0, 0.0, 0.0]),
                             FrameContentSequence=holder(**{key: '20250914' + time}))
            if offsets:
                frame.TemporalPositionSequence = holder(TemporalPositionTimeOffset=offsets[index])
            frames.append(frame)
        ds.PerFrameFunctionalGroupsSequence = Sequence(frames)
        return ds

    def lost(self, *images):
        return engine.time_step_lost([engine.timed_frames(ds) for ds in images])

    def test_frames_at_one_place_and_different_times_count(self):
        for key in ('FrameAcquisitionDateTime', 'FrameReferenceDateTime'):
            with self.subTest(key):
                self.assertTrue(self.lost(self.image(key=key)))
        self.assertTrue(self.lost(self.image(TIMES[:1]), self.image(TIMES[1:2])))       # one time point per file

    def test_time_offsets_and_single_times_do_not(self):
        self.assertFalse(self.lost(self.image(offsets=[0.0, 4.5, 9.0])))
        self.assertFalse(self.lost(self.image(TIMES[:1] * 3)))
        diffusion = self.image()
        diffusion.PerFrameFunctionalGroupsSequence[1].MRDiffusionSequence = holder(DiffusionBValue=700.0)
        self.assertFalse(self.lost(diffusion))

    def test_cardiac_delays_give_the_step(self):
        ds = self.image()
        for index, frame in enumerate(ds.PerFrameFunctionalGroupsSequence):
            frame.CardiacSynchronizationSequence = holder(NominalCardiacTriggerDelayTime=index * 40.0)
        self.assertFalse(self.lost(ds))
        single = [dict(image, NominalCardiacTriggerDelayTime=index // 2 * 40.0) for index, image in enumerate(dynamic())]
        datasets = []
        for values in single:
            datasets.append(Dataset())
            for keyword, value in {'Modality': 'MR', **values}.items():
                setattr(datasets[-1], keyword, value)
        self.assertFalse(self.lost(*datasets))

    def test_a_sequence_that_holds_something_else_says_nothing(self):
        for keyword in ('PerFrameFunctionalGroupsSequence', 'SharedFunctionalGroupsSequence'):
            with self.subTest(keyword):
                ds = self.image()
                del ds[keyword]
                ds.add_new(keyword, 'LO', 'text')
                self.assertFalse(self.lost(ds))


if __name__ == '__main__':
    unittest.main()
