"""What a run compares with the check before it: folder numbers that the files record, the state of the files and Cancel.

All data is synthetic.
"""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_label_names

engine = test_label_names.engine
ENGINE = test_label_names.fixtures.ENGINE


class CheckedBatchCase(test_label_names.LabelCase):
    def cli(self, *options):
        result = subprocess.run([sys.executable, '-B', str(ENGINE), '--source', str(self.source), *map(str, options)],
                                capture_output=True, text=True)
        return result.returncode, [json.loads(line) for line in result.stdout.splitlines()]


class FolderNumberTests(CheckedBatchCase):
    def test_numbers_that_the_files_record(self):
        cases = (('7654321', {'PatientID': '7654321'}, True), ('0007654321', {'PatientID': '7654321'}, True),
                 ('7654321', {'PatientID': 'P-007654321'}, True), ('8811223', {'AccessionNumber': 'A8811223'}, True),
                 ('19700102', {'PatientBirthDate': '19700102'}, True), ('01021970', {'PatientBirthDate': '19700102'}, True),
                 ('7654321', {'OtherPatientIDs': ['X', '7654321']}, True), ('7654321', {'PatientID': '17654321'}, False),
                 ('7654321', {'SeriesDescription': '7654321'}, False), ('1234', {'PatientID': '1234'}, False),
                 ('0001234', {'PatientID': '0001234'}, True), ('001234', {'AccessionNumber': '001234'}, True),
                 ('0001234', {'PatientID': '1234'}, False), ('00001', {'PatientID': 'PT-001', 'PatientName': 'PHANTOM^1'}, False),
                 ('00105', {'PatientBirthDate': '20000105'}, False))
        for number, (folder, values, expected) in enumerate(cases):
            with self.subTest(folder=folder, values=values):
                self.source = self.root / f'input {number}'
                self.image(patient=folder, **values)
                records, *_ = engine.scan(self.source)
                self.assertEqual(engine.record_numbers(records), [folder] if expected else [])

    def test_a_run_needs_a_confirmation(self):
        self.image(patient='7654321', PatientID='7654321')
        self.image(patient='60002', PatientID='1111', PatientName='ROE^JANE')
        code, events = self.cli('--scan')
        self.assertEqual((code, events[-1]['record_numbers']), (0, {'patients': ['7654321']}))
        code, events = self.cli('--destination', self.output)
        self.assertEqual((code, events[-1]['event'], events[-1]['record_numbers']), (1, 'error', {'patients': ['7654321']}))
        self.assertIn('Patient folder 7654321 is named with a number that its files record', events[-1]['message'])
        self.assertFalse(self.output.exists())
        code, events = self.cli('--destination', self.output, '--accept-record-number', '7654321')
        self.assertEqual((code, events[-1]['event'], events[-1]['record_numbers_accepted']), (0, 'complete', 1))
        self.assertEqual(self.report()['record_numbers_accepted'], 1)

    def test_a_confirmation_covers_only_its_folders(self):
        self.image(patient='7654321', PatientID='7654321')
        self.image(patient='8811223', PatientID='8811223', PatientName='ROE^JANE')
        with self.assertRaises(engine.BatchError) as caught:
            self.run_batch(accept_record_numbers=['7654321'])
        self.assertEqual(caught.exception.blocked, {'record_numbers': {'patients': ['8811223']}})
        self.assertFalse(self.output.exists())

    def test_a_folder_that_is_left_out_does_not_count(self):
        self.image(patient='7654321', PatientID='7654321')
        self.image(patient='60002', PatientID='1111', PatientName='ROE^JANE')
        self.run_batch(leave_out=engine.LeaveOut(patients=['7654321']))
        self.assertNotIn('record_numbers_accepted', self.events[-1][1])

    def test_output_of_an_earlier_run_can_be_processed_again(self):
        self.image(patient='7654321')
        self.run_batch()
        self.source, self.output = self.output, self.root / 'second output'
        (self.source / 'anonymization-report.json').rename(self.root / 'report.json')
        self.assertEqual(engine.record_numbers(engine.scan(self.source)[0]), [])


class StateTests(CheckedBatchCase):
    def states(self, *without):
        [scan] = [event for event in self.cli('--scan')[1] if event['event'] == 'scan']
        return [f"--expect-folder={row['id']}={row['state']}" for row in scan['patients'] if row['id'] not in without]

    def run_ends(self, *options):
        code, events = self.cli('--destination', self.output, *options)
        self.assertEqual(self.output.exists(), code == 0)
        return events[-1]

    def test_a_changed_batch_is_checked_again(self):
        self.image()
        self.image(patient='002', PatientID='2222', PatientName='ROE^JANE')
        checked, less = self.states(), self.states('002')
        self.assertEqual(self.states(), checked)
        self.image(patient='003', PatientID='3333', PatientName='POE^ANN')
        for options in (checked, [*less, '--leave-out-patient', '002']):        # a folder that was never shown
            self.assertTrue(self.run_ends(*options)['batch_changed'])
        without = ['--leave-out-patient', '002', '--leave-out-patient', '003']
        self.assertTrue(self.run_ends(*checked, *without)['batch_changed'])     # one that is no longer there
        self.image(name='IM2.dcm')
        self.assertTrue(self.run_ends(*less, *without)['batch_changed'])        # one file more
        self.assertEqual(self.run_ends(*self.states('002', '003'), *without)['event'], 'complete')

    def test_a_choice_after_the_check_keeps_the_other_folders(self):
        self.image()
        self.image(patient='002', PatientID='2222', PatientName='ROE^JANE')
        states = self.states('002')
        self.assertEqual(self.run_ends(*states, '--leave-out-patient', '002')['event'], 'complete')
        self.assertNotIn(states[0].rpartition('=')[2], (self.output / 'anonymization-report.json').read_text())

    def test_these_flags_belong_to_a_run(self):
        self.image()
        for options in (('--journal', self.root / 'record.json'), ('--expect-folder', '001=x'), ('--accept-record-number', '001')):
            self.assertEqual(self.cli('--scan', *options), (2, []))


class CancelTests(CheckedBatchCase):
    """A request can arrive while a library reads a file, which may take it for damage or pass over it."""

    def cancelled_in(self, function, swallow, scan):
        cancellation, whole = engine.Cancellation(), getattr(engine, function)

        def interrupted(*args, **values):
            try:
                cancellation.cancel()
            except engine.BatchError:
                if not swallow:
                    raise ValueError('a library made this of the request') from None
            return whole(*args, **values)

        with patch.object(engine, function, interrupted), self.assertRaises(engine.BatchError) as caught:
            if scan:
                engine.check_batch(self.source, cancellation, test_label_names.silent)
            else:
                self.run_batch(cancellation=cancellation)
        self.assertTrue(caught.exception.cancelled)
        self.assertEqual(str(caught.exception), engine.CANCELLED)
        self.assertFalse(self.output.exists())

    def test_a_request_is_never_taken_for_damage_or_lost(self):
        self.image()
        for function in ('_decode', 'payload_problem', 'learn'):
            for swallow in (True, False):
                for scan in (True, False):
                    with self.subTest(function, swallow=swallow, scan=scan):
                        self.cancelled_in(function, swallow, scan)


class SystemItemTests(CheckedBatchCase):
    def test_items_of_the_system_at_the_batch_root(self):
        self.image()
        for name in ('.localized', '.DS_Store', 'Thumbs.db', 'desktop.ini', 'Icon\r'):
            (self.source / name).write_text('')
        (self.source / '.Spotlight-V100').mkdir()
        self.run_batch()
        self.assertEqual(self.events[-1][0], 'complete')


if __name__ == '__main__':
    unittest.main()
