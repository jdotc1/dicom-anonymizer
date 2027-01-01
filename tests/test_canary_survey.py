"""Canary retention survey: answer key vs. engine.clean() vs. engine.audit_dataset(), synthetic data only.

Manual run (never part of an automatic job). The survey table is deterministic and
the (empty) known-gap list in canary_known_gaps.py is pinned to pydicom 3.0.2.
"""
import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pydicom
from pydicom.datadict import dictionary_VR, keyword_for_tag

import canary_answer_key as key
import canary_known_gaps as known
import canary_survey as survey
from test_engine import engine

PINNED = pydicom.__version__ == '3.0.2'


class AnswerKeyTests(unittest.TestCase):
    def test_key_does_not_import_or_name_the_engine_tables(self):
        text = Path(key.__file__).read_text(encoding='utf-8')
        imports = [n for node in ast.walk(ast.parse(text)) for n in
                   ([a.name for a in node.names] if isinstance(node, ast.Import) else
                    [node.module or ''] if isinstance(node, ast.ImportFrom) else [])]
        self.assertFalse([i for i in imports if 'engine' in i])
        names = {n.id for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Name)}
        self.assertFalse(names & {'engine', 'REMOVE_KEYS', 'CLEAR_TAGS', 'REMOVE_TAGS', 'RETAINED_TEXT_TAGS', 'RETAINED_BINARY_TAGS'})

    @unittest.skipUnless(PINNED, 'dictionary cross-check pinned to pydicom 3.0.2')
    def test_key_entries_agree_with_the_dictionary(self):
        for entry in key.NAMED:
            self.assertEqual(keyword_for_tag(entry.tag), entry.keyword, entry)
            self.assertEqual(dictionary_VR(entry.tag), entry.vr, entry)
        self.assertEqual(len({e.tag for e in key.NAMED}), len(key.NAMED))

    @unittest.skipUnless(PINNED, 'dictionary cross-check pinned to pydicom 3.0.2')
    def test_intended_retained_list_is_complete_and_labelled(self):
        lines = Path(key.__file__).read_text(encoding='utf-8').split('SURVEY_INTENDED_RETAINED = frozenset({\n')[1].split('})')[0].splitlines()
        entries = [(int(tag.strip(' ,'), 16), keyword.strip()) for tag, keyword in (line.split('#') for line in lines)]
        self.assertEqual(len(entries), 55)
        self.assertEqual({tag for tag, _ in entries}, set(key.SURVEY_INTENDED_RETAINED))
        self.assertEqual(len(key.SURVEY_INTENDED_RETAINED), 55)
        for tag, keyword in entries:
            self.assertEqual(keyword_for_tag(tag), keyword)
            self.assertIn(dictionary_VR(tag), ('LO', 'SH', 'UC'), keyword)

    def test_every_canary_is_unique_per_tag_and_depth(self):
        tokens = set()
        text = [e for e in key.NAMED if e.vr in ('LO', 'SH', 'ST', 'LT', 'UT', 'UR', 'PN', 'UI')]
        for entry in text:
            for depth in survey.DEPTHS:
                tokens.add(survey.canary(entry.tag, entry.vr, depth))
        self.assertEqual(len(tokens), len(text) * len(survey.DEPTHS))


@unittest.skipUnless(PINNED, 'survey table is pinned to pydicom 3.0.2')
class SurveyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = survey.run_survey(engine)

    def test_table_is_deterministic(self):
        again = survey.run_survey(engine)
        self.assertEqual(survey.render(self.rows), survey.render(again))
        with tempfile.TemporaryDirectory(dir=os.environ.get('DICOM_TEST_TMPDIR')) as tmp:
            path = Path(tmp) / 'survivors.tsv'
            path.write_text(survey.render(self.rows), encoding='utf-8')
            self.assertEqual(path.read_text(encoding='utf-8').splitlines()[0], '\t'.join(survey.HEADER))

    def test_named_and_private_classes_follow_the_key(self):
        self.assertEqual(tuple(survey.violations(self.rows)),
                         tuple((t, k, 'named:GONE') for t, k in known.KNOWN_NAMED_VIOLATIONS))
        classes = {r.cls.split(':')[0] for r in self.rows}
        self.assertEqual(classes, {'named', 'private', 'other', 'survey'})
        for r in self.rows:
            if r.cls in ('private:GONE', 'other:GONE'):
                self.assertEqual(r.actions, 'REMOVED', r)

    def test_no_survivor_is_outside_the_intended_list(self):
        self.assertEqual(survey.gaps(self.rows), sorted(known.KNOWN_GAPS))

    def test_survivors_are_exactly_the_intended_list(self):
        rows = [r for r in self.rows if r.cls == 'survey']
        self.assertEqual({r.tag >> 16 for r in rows} & {0x0008, 0x0010, 0x0018, 0x0040, 0x300A}, {0x0008, 0x0010, 0x0018, 0x0040, 0x300A})
        retained = [r for r in rows if 'KEPT' in r.actions]
        self.assertEqual({r.tag for r in retained}, set(key.SURVEY_INTENDED_RETAINED))
        for r in retained:
            self.assertEqual((r.actions, r.verdict), ('KEPT', 'OK-retained-by-design'), r)
        # StructureSetLabel and PatientID are short text too but are replaced, so they are not counted as retained.
        self.assertFalse({'StructureSetLabel', 'PatientID'} & {r.keyword for r in retained})

    def test_audit_sees_everything_that_is_not_retained(self):
        blind = {r.tag for r in self.rows if r.cls == 'survey' and not r.audit_sees}
        self.assertEqual(blind, set(key.SURVEY_INTENDED_RETAINED))
        for r in self.rows:
            if 'KEPT' not in r.actions:
                self.assertTrue(r.audit_sees, r)

    def test_nested_depths_agree_with_top_level(self):
        for r in self.rows:
            self.assertNotIn(';', r.actions, r)

    def test_entries_lost_from_the_removal_tables_do_not_leak(self):
        # Remove one tag and one keyword from patched copies of the policy tables, as a maintainer's slip would.
        clear = set(engine.CLEAR_TAGS) - {0x300A0003}           # RTPlanName
        keys = set(engine.REMOVE_KEYS) - {'InstitutionName'}
        with patch.object(engine, 'CLEAR_TAGS', clear), patch.object(engine, 'REMOVE_KEYS', keys):
            rows = survey.run_survey(engine)
        self.assertEqual(survey.violations(rows), [])
        self.assertEqual(survey.gaps(rows), [])
        dropped = [r for r in rows if r.keyword in ('RTPlanName', 'InstitutionName')]
        self.assertEqual({r.keyword for r in dropped}, {'RTPlanName', 'InstitutionName'})
        for r in dropped:
            self.assertEqual((r.actions, r.audit_sees), ('BLANKED', True), r)
        # The real tables are untouched after the context exits.
        self.assertIn(0x300A0003, engine.CLEAR_TAGS)
        self.assertIn('InstitutionName', engine.REMOVE_KEYS)

    def test_planted_retained_entry_is_detected_by_the_key(self):
        tag = 0x00620005                                        # SegmentLabel: no removal table names it
        self.assertNotIn(tag, engine.RETAINED_TEXT_TAGS | engine.CLEAR_TAGS | engine.REMOVE_TAGS)
        self.assertNotIn('SegmentLabel', engine.REMOVE_KEYS)
        with patch.object(engine, 'RETAINED_TEXT_TAGS', engine.RETAINED_TEXT_TAGS | {tag}):
            rows = survey.run_survey(engine)
        self.assertEqual(set(survey.gaps(rows)) - set(known.KNOWN_GAPS), {(tag, 'SegmentLabel')})
        # The audit reads the same list, so only the hand-written key catches a wrong entry.
        self.assertFalse([r for r in rows if r.tag == tag][0].audit_sees)
        self.assertNotIn(tag, engine.RETAINED_TEXT_TAGS)


if __name__ == '__main__':
    unittest.main()
