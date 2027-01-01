"""The readable summary of a batch (--summary): counts and rules from the report, without names or folder numbers."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('summary_engine', TESTS.parent / 'engine' / 'engine.py')
engine = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)
helper_spec = importlib.util.spec_from_file_location('engine_test_helpers_sum', TESTS / 'test_engine.py')
helpers = importlib.util.module_from_spec(helper_spec)
helper_spec.loader.exec_module(helpers)


def report(**changes):
    return dict(dict(
        policy=engine.POLICY, software=engine.environment_info(), patient_count=2, total_files=7, excluded_files=0, masked_labels={},
        rtstruct_image_references={'in_output': 0, 'not_in_output': 0, 'in_other_patient': 0},
        self_audit={'result': 'passed', 'files_audited': 7}, audit_coverage={'json_sidecars': {'result': 'not_requested'}}), **changes)


class SummaryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR'))
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        helpers.make_dicom(self.root / 'input' / '60001' / 'Vellacott.dcm', identity='Vellacott-source')
        self.events = []

    def run_batch(self, **options):
        engine.run(self.root / 'input', self.root / 'output', progress=lambda event, **values: self.events.append((event, values)),
                   **options)

    def test_a_run_gives_it_before_complete_without_names_or_folder_numbers(self):
        self.run_batch(summary=True, list_labels=True)
        self.assertEqual([name for name, _ in self.events][-3:], ['summary', 'kept_labels', 'complete'])
        text = dict(self.events)['summary']['text']
        for secret in ('60001', 'Vellacott', str(self.root)):
            self.assertNotIn(secret, text)
        self.assertIn('Patients: 1\nDICOM files: 1\n', text)
        self.assertIn('VALUES LOST OR CHANGED\n- None recorded.', text)
        written = json.loads((self.root / 'output' / 'anonymization-report.json').read_text())
        self.assertEqual(text, engine.summary_text(written))

    def test_it_is_given_only_on_request(self):
        self.run_batch()
        self.assertNotIn('summary', [name for name, _ in self.events])

    def test_a_failure_while_building_it_publishes_nothing(self):
        with patch.object(engine, 'summary_text', side_effect=KeyError('synthetic')), self.assertRaises(KeyError):
            self.run_batch(summary=True)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ['input'])

    def test_what_depends_on_the_policy_is_taken_from_it(self):
        changed = dict(engine.POLICY, version='9.9', modalities=['CT', 'REG'], patient_age='AGE', private_tags='PRIVATE',
                       labels='LABELS', retained='RETAINED')
        text = engine.summary_text(report(policy=changed))
        for part in ('engine policy 9.9;', 'Accepted types: CT and registration.', 'Patient age: AGE.', 'Private tags: PRIVATE.',
                     'In kept labels: LABELS.', 'Kept: RETAINED;'):
            self.assertIn(part, text)

    def test_counts_and_options_of_the_report(self):
        text = engine.summary_text(report(
            left_out={'patient_folders': 1, 'files': 10, 'unsupported_types': {'RTPLAN': 2, 'XYZ': 1}, 'annotated': 1, 'raw_data': 2,
                      'sidecars': 0},
            excluded_files=3, masked_labels={'ROIName': 2}, record_numbers_accepted=1, project_key=True,
            time_intervals={'folders_moved': 2, 'folders_not_moved': 0, 'values_not_kept': 0},
            unused_bits_cleared=4))
        for part in ('left out: 10\n', 'raw data: 2\n', 'Of unsupported types: 3 (RT Ion Plan 2, other type 1)', 'pages: 1\n',
                     'chosen to be left out: 4\n', 'no output: 1\n', 'as DICOM: 3\n', 'date or age: 2\n', 'Unused bits cleared: 4',
                     '1 patient folder is named', 'moved back by a secret number of days in 2 patient folders;', 'private project key'):
            self.assertIn(part, text)
        self.assertNotIn('sidecars', text.lower())
        self.assertNotIn('Date and time attributes', text)
        plain = engine.summary_text(report())
        for part in ('project key', 'moved back', 'Of unsupported', 'recognized as DICOM:'):
            self.assertNotIn(part, plain)

    def test_folders_that_were_not_moved_are_said_and_counted_as_lost(self):
        def of(moved, not_moved, not_kept=0):
            return engine.summary_text(report(time_intervals=dict(folders_moved=moved, folders_not_moved=not_moved,
                                                                  values_not_kept=not_kept)))
        text = of(1, 2, 3)
        for part in ('in 1 patient folder; times count', 'In 2 patient folders all dates were emptied.',
                     '- Patient folders not moved, with all dates emptied: 2\n', '- Dates and times not kept in moved patient folders: 3\n'):
            self.assertIn(part, text)
        self.assertNotIn('None recorded', text)
        none_moved = of(0, 1)
        self.assertNotIn('moved back', none_moved)
        self.assertIn('In 1 patient folder all dates were emptied.', none_moved)
        self.assertIn('VALUES LOST OR CHANGED\n- Patient folders not moved', none_moved)
        self.assertIn('VALUES LOST OR CHANGED\n- None recorded.', of(1, 0))

    def test_registrations_count_as_lost_only_what_is_missing(self):
        whole = engine.summary_text(report(registration_references={'in_output': 4, 'not_in_output': 0, 'in_other_patient': 0}))
        self.assertIn('VALUES LOST OR CHANGED\n- None recorded.', whole)
        text = engine.summary_text(report(registration_references={'in_output': 1, 'not_in_output': 3, 'in_other_patient': 0},
                                          registrations_without_frame=2))
        self.assertIn('- References in registrations to objects not in the output: 3\n', text)
        self.assertIn('- Registrations without frame (a frame of reference that no written image or dose has): 2\n', text)

    def test_the_accepted_types_are_named_as_in_the_app(self):
        self.assertIn('Accepted types: MR, CT, RTSTRUCT, RT Dose, RT Plan and registration.', engine.summary_text(report()))

    def test_a_new_key_is_not_combined_with_it(self):
        with patch.object(sys, 'argv', ['engine', '--create-project-key', str(self.root / 'key'), '--summary']), \
                patch.object(sys, 'stderr') as printed, self.assertRaises(SystemExit):
            engine.main()
        self.assertIn('--create-project-key is used alone', ''.join(str(call) for call in printed.write.call_args_list))
        self.assertFalse((self.root / 'key').exists())

    def test_the_flag_needs_a_destination(self):
        for arguments in (['--source', 'x', '--scan'], ['--verify-output', 'x']):
            with patch.object(sys, 'argv', ['engine', '--summary', *arguments]), patch.object(sys, 'stderr'), \
                    self.assertRaises(SystemExit) as stopped:
                engine.main()
            self.assertEqual(stopped.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
