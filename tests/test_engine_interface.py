"""Conformance of engine events and report keys with docs/ENGINE-INTERFACE.md."""
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_engine as fixtures

REPO = Path(fixtures.ENGINE).parents[1]
DOC = (REPO / 'docs' / 'ENGINE-INTERFACE.md').read_text()


def section(title):
    match = re.search(r'^(##+) %s\n(.*?)(?=^##+ |\Z)' % re.escape(title), DOC, re.S | re.M)
    return match.group(2)


REGISTRATION_KEYS = fixtures.engine.Registrations.FIELDS      # tests/test_registration.py covers them


def table_names(title):
    return set(re.findall(r'^\| `([a-z_]+)`', section(title), re.M))


def emitted_names():
    names = set()
    for name in ('engine.py', 'sidecar_deid.py'):
        tree = ast.parse((REPO / 'engine' / name).read_text())
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and
                    node.func.id in {'emit', 'progress'} and node.args and
                    isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                names.add(node.args[0].value)
    return names


class EngineInterfaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ['DICOM_TEST_TMPDIR'])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'input'
        fixtures.make_dicom(self.source / '00001' / 'image.dcm')
        (self.source / '00001' / 'side.json').write_text('{"EchoTime": 0.003}')

    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', str(fixtures.ENGINE), '--source', str(self.source), *args],
                                capture_output=True, text=True)
        lines = result.stdout.splitlines()
        events = [json.loads(line) for line in lines]
        for event in events:
            self.assertIsInstance(event, dict)
            self.assertIsInstance(event['event'], str)
        return result.returncode, events

    def check_counters(self, events):
        last = {}
        for event in events:
            for key in ('files_examined', 'folders_examined', 'processed', 'audited_files'):
                if key in event:
                    marker = (event['event'], key)
                    self.assertGreaterEqual(event[key], last.get(marker, 0))
                    last[marker] = event[key]

    def test_main_raises_the_collection_thresholds_before_any_work(self):
        with patch.object(fixtures.engine.gc, 'set_threshold') as threshold, patch.object(fixtures.engine, 'emit'), \
                patch.object(fixtures.engine.sys, 'argv', ['engine.py', '--create-project-key', str(self.root / 'key')]), \
                patch.object(fixtures.engine.signal, 'signal'), \
                patch.object(fixtures.engine, 'create_project_key',
                             side_effect=lambda path: threshold.assert_called_once_with(100_000, 50, 100)) as work:
            self.assertEqual(fixtures.engine.main(), 0)
        work.assert_called_once()

    def test_documented_events_match_engine_code(self):
        self.assertEqual(emitted_names(), table_names('Events'))

    def test_scan_run(self):
        code, events = self.cli('--scan', '--clean-json-sidecars')
        self.assertEqual(code, 0)
        self.check_counters(events)
        self.assertEqual([e['event'] for e in events].count('scan'), 1)
        self.assertEqual(events[-1]['event'], 'scan')
        self.assertTrue({e['event'] for e in events} <= table_names('Events'))

    def test_processing_run_events_and_report_keys(self):
        output = self.root / 'output'
        fixtures.engine.create_project_key(self.root / 'project.key')
        code, events = self.cli('--destination', str(output), '--clean-json-sidecars', '--leave-out', 'unsupported', '--list-labels', '--summary',
                                '--keep-intervals', '--project-key', str(self.root / 'project.key'))
        self.assertEqual(code, 0)
        self.check_counters(events)
        names = [e['event'] for e in events]
        self.assertEqual(names[-1], 'complete')
        self.assertEqual(sum(n in {'complete', 'error'} for n in names), 1)
        self.assertTrue(set(names) <= table_names('Events'))
        # Every documented event appears in a run with all options, plus the scan, but error and the one of --create-project-key.
        self.assertEqual(set(names), table_names('Events') - {'error', 'project_key_created'})
        report = json.loads((output / 'anonymization-report.json').read_text())
        # tests/test_lost_diffusion.py covers the key that needs images of that kind.
        self.assertEqual(set(report), table_names('Report keys') - {'diffusion_values_removed', *REGISTRATION_KEYS})
        fields = table_names('Fields for what was left out')
        self.assertEqual(set(next(event for event in events if event['event'] == 'scan')['left_out']), fields)
        self.assertEqual(set(report['left_out']), fields - {'patients'})
        self.assertEqual(events[-1]['left_out'], report['left_out'])
        references = next(line for line in section('Report keys').splitlines() if line.startswith('| `rtstruct_image_references`'))
        for key in report['rtstruct_image_references']:
            self.assertIn(f'`{key}`', references)
        self.assertEqual(report['audit_coverage']['schema_version'], 1)
        coverage_line = [l for l in section('Report keys').splitlines() if l.startswith('| `audit_coverage`')][0]
        for key in report['audit_coverage']:
            self.assertIn('`%s`' % key, coverage_line)

    def test_default_run_report_has_no_keys_of_options(self):
        output = self.root / 'output'
        code, events = self.cli('--destination', str(output))
        self.assertEqual(code, 0)
        report = json.loads((output / 'anonymization-report.json').read_text())
        self.assertEqual(set(report), table_names('Report keys') - {'json_sidecars', 'left_out', 'diffusion_values_removed', 'time_intervals', 'project_key',
                                                                          *REGISTRATION_KEYS})

    def test_failing_run_has_one_terminal_error(self):
        output = self.root / 'output'
        output.mkdir()
        code, events = self.cli('--destination', str(output))
        self.assertEqual(code, 1)
        names = [e['event'] for e in events]
        self.assertEqual(names[-1], 'error')
        self.assertEqual(sum(n in {'complete', 'error'} for n in names), 1)
        self.assertNotIn('complete', names)
        self.assertEqual({'message', 'cancelled', 'cleanup_failed'} - set(events[-1]), set())
        self.assertNotIn(str(self.root), events[-1]['message'])

    def test_blocked_batch_fields_match_the_document(self):
        folder = self.source / '00002'
        ds = fixtures.make_dicom(folder / 'image.dcm')
        ds.Modality = 'PT'
        ds.save_as(folder / 'image.dcm', enforce_file_format=True)
        (folder / 'cut.dcm').write_bytes((self.source / '00001' / 'image.dcm').read_bytes()[:-3])
        code, events = self.cli('--scan')
        self.assertEqual(code, 1)
        fields = section('Fields for files that cannot be accepted')
        documented = table_names('Fields for files that cannot be accepted')
        self.assertEqual(set(events[-1]) - {'event', 'message', 'cancelled', 'cleanup_failed'}, documented)
        for name in documented | {key for problem in events[-1]['problems'] for key in problem} | set(fixtures.engine.FILE_PROBLEMS) | set(events[-1]['can_leave_out']):
            self.assertIn(f'`{name}`', fields)
        for name in documented:
            self.assertIn(f'`{name}`', next(line for line in section('Events').splitlines() if line.startswith('| `error`')))

    def test_documented_flags_exist(self):
        flags = set(re.findall(r'^\| `(--[a-z-]+)', section('Flags'), re.M))
        text = (fixtures.ENGINE).read_text()
        self.assertEqual(flags, set(re.findall(r"add_argument\('(--[a-z-]+)'", text)))


if __name__ == '__main__':
    unittest.main()
