"""The metadata policy against DICOM PS3.15 Table E.1-1 (Basic Application Level Confidentiality Profile).

The table is a separate transcription of the standard (ps315_basic_profile_2026e.tsv) that the engine never
reads, so an entry lost from the engine's own tables shows up here. It covers what the runtime audit cannot
judge by itself: sequences and coded or numeric attributes. This is a policy regression test on synthetic
values, not a conformance claim; every deliberate difference from the profile is listed in KEPT.
"""
from pathlib import Path
import unittest
from unittest.mock import patch

from pydicom.datadict import keyword_for_tag
from pydicom.dataelem import DataElement
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence

from test_engine import engine

TABLE = Path(__file__).with_name('ps315_basic_profile_2026e.tsv')
PATIENT = '00042'
UID = '2.25.987654321'
# Attributes the profile removes or replaces but this policy keeps, as docs/DATA-HANDLING.md says.
KEPT = {
    0x0008103E: 'SeriesDescription', 0x00180010: 'ContrastBolusAgent', 0x00181030: 'ProtocolName',
    0x30060026: 'ROIName', 0x30060085: 'ROIObservationLabel',
    0x00100040: 'PatientSex', 0x00101010: 'PatientAge', 0x00101020: 'PatientSize', 0x00101030: 'PatientWeight',
}
# Reference sequences that stay so that images, studies and structure sets still point to each other.
KEPT_WITH_CLEANED_ITEMS = {
    0x00081110: 'ReferencedStudySequence', 0x00081111: 'ReferencedPerformedProcedureStepSequence',
    0x00081120: 'ReferencedPatientSequence', 0x00081140: 'ReferencedImageSequence', 0x00082112: 'SourceImageSequence',
}
# A sequence that multi-frame images must have. It stays without its items.
KEPT_EMPTY = {0x00400555: 'AcquisitionContextSequence'}
PLANTED = {
    'AE': 'PLANTED', 'AS': '045Y', 'CS': 'PLANTED', 'DA': '19990901', 'DS': '1.5', 'DT': '19990901120000', 'IS': '3',
    'LO': 'PLANTED', 'LT': 'PLANTED', 'OB': b'PLANTED!', 'PN': 'PLANTED^NAME', 'SH': 'PLANTED', 'ST': 'PLANTED',
    'TM': '120000', 'UC': 'PLANTED', 'UI': UID, 'UN': b'PLANTED!', 'UR': 'urn:planted', 'US': 3, 'UT': 'PLANTED',
}


def rows():
    for line in TABLE.read_text(encoding='utf-8').splitlines():
        if not line.startswith('#'):
            tag, vr, action = line.split('\t')
            yield int(tag, 16), vr, action


def element(tag, vr):
    if vr != 'SQ':
        return DataElement(tag, vr, PLANTED[vr])
    item = Dataset()
    item.PatientComments = 'PLANTED'
    item.ReferencedSOPInstanceUID = UID
    return DataElement(tag, 'SQ', Sequence([item]))


def cleaned(tag, vr, uid_map, nested):
    """The attribute after clean(), alone in a dataset or one level down in a sequence the policy keeps; None if removed."""
    inner = outer = Dataset()
    inner.add(element(tag, vr))
    if nested:
        outer = Dataset()
        outer.PixelMeasuresSequence = Sequence([inner])
    engine.clean(outer, PATIENT, uid_map)
    return inner.get(tag)


def survivors(uid_map):
    found = set()
    for tag, vr, _action in rows():
        for nested in (False, True):
            result = cleaned(tag, vr, uid_map, nested)
            if result is not None and result.value not in ('', None, b'') and (
                    vr == 'SQ' or result.value == element(tag, vr).value):
                found.add(tag)
    return found


class BasicProfileTableTests(unittest.TestCase):
    def test_table_is_the_complete_transcription(self):
        table = list(rows())
        self.assertEqual(len(table), 653)
        self.assertEqual(len({tag for tag, _, _ in table}), 653)
        self.assertEqual({action for _, _, action in table},
                         {'X', 'Z', 'D', 'U', 'X/Z', 'X/D', 'Z/D', 'X/Z/D', 'X/Z/U*'})

    def test_only_the_documented_attributes_survive(self):
        for names in (KEPT, KEPT_WITH_CLEANED_ITEMS, KEPT_EMPTY):
            for tag, keyword in names.items():
                self.assertEqual(keyword_for_tag(tag), keyword)
        self.assertEqual(survivors({}), set(KEPT) | set(KEPT_WITH_CLEANED_ITEMS) | set(KEPT_EMPTY))
        for tag in KEPT_EMPTY:
            for nested in (False, True):
                self.assertEqual(len(cleaned(tag, 'SQ', {}, nested).value), 0)

    def test_items_of_kept_reference_sequences_are_cleaned(self):
        for tag in KEPT_WITH_CLEANED_ITEMS:
            for nested in (False, True):
                uid_map = {}
                [item] = cleaned(tag, 'SQ', uid_map, nested).value
                self.assertEqual(item.PatientComments, '')
                self.assertEqual(item.ReferencedSOPInstanceUID, uid_map[UID])
                self.assertNotEqual(uid_map[UID], UID)

    def test_uids_are_replaced_consistently_or_removed(self):
        uid_map, replaced = {}, 0
        for tag, vr, action in rows():
            if action != 'U':
                continue
            self.assertEqual(vr, 'UI')
            result = cleaned(tag, vr, uid_map, False)
            if result is not None:
                self.assertEqual(result.value, uid_map[UID], f'{tag:08X}')
                replaced += 1
        self.assertGreater(replaced, 40)
        self.assertEqual(len(uid_map), 1)

    def test_pattern_rows(self):
        ds = Dataset()
        ds.add_new(0x00110010, 'LO', 'PLANTED')
        ds.add_new(0x00111001, 'LO', 'PLANTED')
        ds.add_new(0x50003000, 'OB', b'PLANTED!')
        engine.clean(ds, PATIENT, {})
        self.assertEqual(len(ds), 0)
        for tag, vr, value in ((0x60003000, 'OW', b'\1\0'), (0x60004000, 'LT', 'PLANTED')):
            ds = Dataset()
            ds.add_new(tag, vr, value)
            ds.Modality, ds.SOPClassUID = 'MR', '1.2.840.10008.5.1.4.1.1.4'
            ds.SOPInstanceUID = ds.StudyInstanceUID = ds.SeriesInstanceUID = UID
            ds.file_meta = Dataset()
            ds.file_meta.TransferSyntaxUID = '1.2.840.10008.1.2.1'
            with self.assertRaisesRegex(engine.BatchError, 'overlay'):
                engine.validate(ds)

    def test_text_names_dates_uids_and_binary_do_not_depend_on_the_removal_tables(self):
        # A slip that empties the explicit tables can expose only sequences, coded or numeric values and capped ages.
        with patch.object(engine, 'REMOVE_KEYS', set()), patch.object(engine, 'CLEAR_TAGS', set()), \
                patch.object(engine, 'REMOVE_TAGS', set()):
            exposed = survivors({}) - set(KEPT) - set(KEPT_WITH_CLEANED_ITEMS) - set(KEPT_EMPTY)
        self.assertTrue(exposed)
        vrs = {tag: vr for tag, vr, _ in rows()}
        self.assertLessEqual({vrs[tag] for tag in exposed}, {'SQ', 'CS', 'DS', 'IS', 'US', 'AS'})


if __name__ == '__main__':
    unittest.main()
