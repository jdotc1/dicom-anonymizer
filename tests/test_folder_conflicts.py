"""Folder-assignment reports: specific, locatable, actionable, and free of source identity. All inputs are synthetic."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
import tempfile
import unicodedata
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pydicom
from pydicom.uid import CTImageStorage, generate_uid

from test_engine import ENGINE, engine, make_dicom

# Invented source identities (PatientID, PatientName). None of these may ever appear in a message.
QUILL = ('40417719', 'QUILL^AURELIA')
ROE = ('55120334', 'ROE^BARNABY')
VANCE = ('61872005', 'VANCE^CORDELIA')
PEOPLE = [(f'8{i:07d}', f'{surname}^{given}') for i, (surname, given) in enumerate(
    [('ZEPHYRINE', 'ODALYS'), ('KESTRELLA', 'MAXIMO'), ('THIBODEAUX', 'LUCIENNE'), ('WINTERBOURNE', 'ALARIC'),
     ('MARGOLIS', 'TAMSIN'), ('ORLANDOVA', 'BENEDIKT'), ('FAIRWEATHER', 'ISOLDE'), ('BLACKTHORNE', 'CASIMIR')])]
STUDY_DATE = '20260102'
# Folder names as some export tools write them: name, record number, modality, date, time, series.
ALDER = ('16400001', 'ALDER^EDMUND')
BRAMBLE = ('14300002', 'BRAMBLE^OTTILIE')
DWI = 'Pelvis.Plan_DWI.High_n4__00000'
T2 = 'Pelvis.Plan_T2.Axial.3mm.Large_n3__00000'


def exported(person, suffix, kind='MR'):
    return f'{person[1]}_{person[0]}_{kind}_2026-01-02_101010_{suffix}'


def ordinal(number):
    return f'{number}{"th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")}'


class FolderConflictTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # The batch folder's own name can carry identity and dates too; it must never be shown.
        self.source = self.root / 'Batch 01.02.2026 QUILL'
        self.source.mkdir()
        self.output = self.root / 'output'
        self.datasets = []

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, relative, person, study, series, number, description, modality='MR', ref=None):
        path = self.source / relative
        # Two patients do not share a frame of reference, also if their files are in one folder.
        frame = '2.25.' + str(uuid.uuid5(uuid.NAMESPACE_URL, f'{relative.split("/")[0]} {person}').int)
        ds = make_dicom(path, identity=person[0], study=study, series=series, ref=ref if modality == 'RTSTRUCT' else None,
                        frame=frame)
        ds.PatientName = person[1]
        if not person[1].isascii():
            ds.SpecificCharacterSet = 'ISO_IR 192'
        ds.AccessionNumber = 'ACN' + person[0]
        ds.SeriesNumber = number
        ds.SeriesDescription = description
        ds.StudyDate = STUDY_DATE
        if modality == 'CT':
            ds.Modality = 'CT'
            ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
        ds.save_as(path, enforce_file_format=True)
        self.datasets.append(ds)
        return ds

    def series(self, folder, person, study, number, description, count, modality='MR'):
        uid = generate_uid()
        return [self.add(f'{folder}/IM-{i:04d}.dcm', person, study, uid, number, description, modality)
                for i in range(1, count + 1)]

    def redo(self, path, study=None, image=True, person=None):
        """Give a copied file a new image UID, or another study and patient."""
        ds = pydicom.dcmread(path)
        if image:
            ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
        if study:
            ds.StudyInstanceUID, (ds.PatientID, ds.PatientName) = study, person
        ds.save_as(path, enforce_file_format=True)
        self.datasets.append(ds)

    def rtstruct(self, relative, person, study, image, description='Structures'):
        return self.add(relative, person, study, generate_uid(), 1, description, 'RTSTRUCT', ref=image.SOPInstanceUID)

    def exported_patient(self, folder, person, study):
        self.series(f'{folder}/{exported(person, DWI)}', person, study, 301, 'DWI_High', 4)
        self.series(f'{folder}/{exported(person, T2)}', person, study, 201, 'T2 Axial 3mm', 3)

    def patients(self):
        return {row['id']: (row['files'], row['series']) for row in engine.scan(self.source)[1]}

    def conflict(self):
        """Scan and run the batch: both must stop with one identical, safe message and leave nothing behind."""
        before = {p: p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        with self.assertRaises(engine.BatchError) as scanned:
            engine.scan(self.source)
        with self.assertRaises(engine.BatchError) as ran:
            engine.run(self.source, self.output, progress=lambda *a, **k: None)
        message = str(scanned.exception)
        self.assertEqual(str(ran.exception), message)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('.dicom-batch-*')), [])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assert_no_source_identity(message)
        lines = message.splitlines()
        self.assertLessEqual(len(lines), engine.MESSAGE_LINES)
        fixes = [line for line in lines if line.startswith('To fix:')]
        self.assertEqual(len(fixes), 1, message)
        self.assertIn('choose Check Again', fixes[0])
        return lines

    def assert_no_source_identity(self, message):
        forbidden = {str(self.root), str(self.source), self.source.name, '01.02.2026', STUDY_DATE, '2026-01-02', '101010',
                     '1.2.3.4.5', 'Nested'}
        forbidden |= {p.stem for p in self.source.rglob('*.dcm') if re.fullmatch(r'[\d.]+', p.stem)}
        for ds in self.datasets:
            forbidden |= {ds.PatientID, ds.AccessionNumber, ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.SOPInstanceUID}
            forbidden |= {part for part in re.split(r'[\W_]+', unicodedata.normalize('NFC', str(ds.PatientName))) if part}
        forbidden.discard('')
        folded = engine.fold(message)
        for value in forbidden:
            self.assertNotIn(engine.fold(value), folded, f'{value!r} leaked into:\n{message}')
        self.assertIsNone(re.search(r'\d+\.\d+\.\d+', message), message)
        self.assertNotIn(' /', message)
        self.assertFalse(any(line.startswith('/') for line in message.splitlines()))

    # (1) One study in more than one patient folder -------------------------------------------------------
    def test_split_study_names_folders_locations_counts_series_and_likely_misfiled_files(self):
        study = generate_uid()
        images = self.series('60001/T2 Axial', QUILL, study, 201, 'T2 Axial 3mm', 4)
        self.rtstruct('60002/RT Structures/RS.dcm', QUILL, study, images[0], description='Contours_2026-01-02')
        # Exporters name folders after the patient, record number and date; those parts must be masked.
        exporter = 'QUILL^AURELIA_40417719_MR_2026-01-02_101010_DWI.High_n2__00000'
        self.series(f'60002/{exporter}', QUILL, study, 301, 'DWI_High', 2)
        self.series('60002/Own T2', ROE, generate_uid(), 201, 'T2 Axial 3mm', 3)
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folders 60001 and 60002 contain images from the same study.')
        self.assertIn('• 60001/T2 Axial (4 files, MR series 201 "T2 Axial 3mm")', lines)
        self.assertIn('• 60002/RT Structures (1 file, RTSTRUCT series 1 "Contours_…"), likely misfiled', lines)
        self.assertIn('• 60002/…_MR_…_DWI.High_n2__00000 (2 files, MR series 301 "DWI_High"), likely misfiled', lines)
        message = '\n'.join(lines)
        self.assertNotIn('Own T2', message)      # 60002's own study is not part of the problem
        self.assertNotIn('Also found', message)  # identity conflicts caused by the split are not repeated
        fix = lines[-1]
        self.assertTrue(fix.startswith('To fix: move the files in 60002/…_MR_…_DWI.High_n2__00000 and in 60002/RT Structures '
                                       'into 60001. They most likely belong there, because 60001 holds more of this study\'s files'), fix)
        for phrase in ('they carry a different source patient ID from the other files in 60002',
                       'Do not combine 60001 and 60002, because their recorded patient IDs or names differ;',
                       'Then choose Check Again.'):
            self.assertIn(phrase, fix)
        self.assertEqual(lines[-2], 'One study must stay in one patient folder, or the output would link different patient numbers.')

    def test_split_study_file_directly_inside_a_patient_folder(self):
        study = generate_uid()
        images = self.series('60001/MR', QUILL, study, 201, 'T2', 3)
        self.rtstruct('60002/RS.dcm', QUILL, study, images[0])
        self.series('60002/Own', ROE, generate_uid(), 5, 'Own', 2)
        lines = self.conflict()
        self.assertIn('• directly inside 60002 (1 file, RTSTRUCT series 1 "Structures"), likely misfiled', lines)
        self.assertTrue(lines[-1].startswith('To fix: move the files directly inside 60002 into 60001. They most likely belong there'), lines[-1])

    def test_split_study_rtstruct_only_group_is_the_likely_stray_without_patient_ids(self):
        # Without source patient IDs, the folder holding the study's images is the likely home.
        study = generate_uid()
        images = self.series('60001/MR', ('', 'QUILL^AURELIA'), study, 201, 'T2', 1)
        self.rtstruct('60002/RT/RS.dcm', ('', 'QUILL^AURELIA'), study, images[0])
        lines = self.conflict()
        self.assertIn('• 60002/RT (1 file, RTSTRUCT series 1 "Structures"), likely misfiled', lines)
        self.assertIn('because 60001 holds this study\'s images', lines[-1])

    def test_split_study_copied_series_suggests_deleting_the_copies(self):
        study = generate_uid()
        self.series('60001/MR', QUILL, study, 201, 'T2', 3)
        shutil.copytree(self.source / '60001' / 'MR', self.source / '60002' / 'MR copy')
        self.series('60002/Own', ROE, generate_uid(), 5, 'Own', 2)
        lines = self.conflict()
        self.assertIn('• 60002/MR copy (3 files, MR series 201 "T2"), likely misfiled (copies of files in 60001)', lines)
        self.assertTrue(lines[-1].startswith('To fix: delete the files in 60002/MR copy; they are copies of files already in 60001.'), lines[-1])
        shutil.rmtree(self.source / '60002' / 'MR copy')
        self.assertEqual(self.patients(), {'60001': (3, 1), '60002': (2, 1)})

    def test_split_study_across_three_folders_names_every_stray_and_why(self):
        study = generate_uid()
        self.series('60001/MR', QUILL, study, 201, 'T2', 5)
        self.series('60002/MR', QUILL, study, 202, 'T2 b', 3)
        self.series('60003/Stray', QUILL, study, 203, 'DWI', 8)   # the most files, but inside another patient's folder
        self.series('60003/Own', ROE, generate_uid(), 5, 'Own', 2)
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folders 60001, 60002 and 60003 contain images from the same study.')
        self.assertEqual(lines[1], '• 60001/MR (5 files, MR series 201 "T2")')
        self.assertIn('• 60002/MR (3 files, MR series 202 "T2 b"), likely misfiled', lines)
        self.assertIn('• 60003/Stray (8 files, MR series 203 "DWI"), likely misfiled', lines)
        self.assertTrue(lines[-1].startswith(
            'To fix: move the files in 60002/MR and in 60003/Stray into 60001. They most likely belong there, because this study\'s '
            'files in 60003 carry a different source patient ID from the other files in 60003. Do not combine 60001, 60002 and '
            '60003'), lines[-1])

    def test_split_study_with_no_clear_home_says_so(self):
        study = generate_uid()
        self.series('60001/A', QUILL, study, 3, 'T2', 2)
        self.series('60002/B', QUILL, study, 4, 'DWI', 2)
        lines = self.conflict()
        self.assertIn('• 60001/A (2 files, MR series 3 "T2")', lines)
        self.assertIn('• 60002/B (2 files, MR series 4 "DWI")', lines)
        self.assertNotIn('likely misfiled', '\n'.join(lines))
        self.assertTrue(lines[-1].startswith('To fix: decide which patient this study belongs to; 60001 and 60002 hold equal '
                                             'parts of it, so it is unclear.'), lines[-1])

    def test_multiple_split_studies_reported_in_one_message(self):
        pairs = [('60001', '60002'), ('60003', '60004'), ('60005', '60006')]
        for (home, stray), person in zip(pairs, PEOPLE):
            study = generate_uid()
            images = self.series(f'{home}/MR', person, study, 201, 'T2', 3)
            self.rtstruct(f'{stray}/RT Structures/RS.dcm', person, study, images[0])
        lines = self.conflict()
        self.assertEqual(lines[0], 'Images from 3 studies are split across patient folders 60001, 60002, 60003, 60004, 60005 and 60006.')
        for number, (home, stray) in enumerate(pairs, 1):
            self.assertIn(f'Study {number} in {home}/MR (3 files, MR series 201 "T2"), also in:', lines)
            self.assertIn(f'• {stray}/RT Structures (1 file, RTSTRUCT series 1 "Structures"), likely misfiled', lines)
        self.assertNotIn('more split studies', '\n'.join(lines))
        # With several studies the fix points back to each study's line, and no separate explanation takes up space.
        self.assertTrue(lines[-1].startswith('To fix: for each study, move the files marked "likely misfiled" into the folder '
                                             'named on that study\'s "Study N" line.'), lines[-1])
        self.assertEqual(len(lines), 1 + 2 * len(pairs) + 1)

    def test_many_split_studies_are_capped_but_every_folder_is_named(self):
        folders = [f'9{i:04d}' for i in range(1, 17)]
        for index, person in enumerate(PEOPLE):
            study = generate_uid()
            images = self.series(f'{folders[2 * index]}/MR', person, study, 201, 'T2', 2)
            self.rtstruct(f'{folders[2 * index + 1]}/RT/RS.dcm', person, study, images[0])
        lines = self.conflict()
        message = '\n'.join(lines)
        self.assertTrue(lines[0].startswith('Images from 8 studies are split across patient folders'), lines[0])
        self.assertEqual(sum(line.startswith('Study ') for line in lines), engine.CONFLICT_LIMIT)
        self.assertIn('• and 3 more split studies: 90011 and 90012; 90013 and 90014; 90015 and 90016', lines)
        for folder in folders:
            self.assertIn(folder, message)

    # (2) One source patient ID in more than one patient folder ---------------------------------------------
    def test_same_source_patient_id_in_two_folders(self):
        self.series('60001/T2 Axial', QUILL, generate_uid(), 201, 'T2 Axial 3mm', 3)
        self.series('60002/T2 Axial', ROE, generate_uid(), 201, 'T2 Axial 3mm', 2)
        follow_up = generate_uid()
        self.series('60004/Follow-up/DWI', QUILL, follow_up, 301, 'DWI_High', 2)
        self.series('60004/Follow-up/T2', QUILL, follow_up, 201, 'T2 Axial 3mm', 2)
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folders 60001 and 60004 contain images with the same source patient ID.')
        self.assertIn('• 60001/T2 Axial (3 files, MR series 201 "T2 Axial 3mm")', lines)
        self.assertIn('• 60004/Follow-up/DWI and 60004/Follow-up/T2 (4 files, MR series 201 "T2 Axial 3mm", '
                      'MR series 301 "DWI_High")', lines)
        self.assertNotIn('60002', '\n'.join(lines))
        for phrase in ('To fix: if 60001 and 60004 are the same person, combine the folders under one number.',
                       'If they are different people, the source export gave two patients the same patient ID, so check the export.',
                       'Then choose Check Again.'):
            self.assertIn(phrase, lines[-1])

    # (3) More than one source patient identity inside one patient folder ----------------------------------
    def test_conflicting_identities_in_one_folder_are_grouped_by_identity(self):
        self.series('60003/Prostate MR', QUILL, generate_uid(), 201, 'T2 Axial 3mm', 4)
        self.series('60003/Outside CT', VANCE, generate_uid(), 2, 'Pelvis 3mm', 2, modality='CT')
        self.series('60004/CT', VANCE, generate_uid(), 2, 'Pelvis 3mm', 3, modality='CT')
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folder 60003 contains images with 2 different source patient IDs.')
        self.assertIn('• identity 1: 60003/Prostate MR (4 files, MR series 201 "T2 Axial 3mm")', lines)
        self.assertIn('• identity 2: 60003/Outside CT (2 files, CT series 2 "Pelvis 3mm"), also in 60004', lines)
        self.assertIn('To fix: give each identity its own numeric folder. Keep identity 1 in 60003 and move the identity 2 '
                      'files into 60004 (which already holds that patient).', lines[-2])
        self.assertEqual(lines[-1], 'Also involved: 60004.')
        self.assertNotIn('Also found', '\n'.join(lines))

    def test_different_names_under_one_id_and_a_shared_subfolder(self):
        study = generate_uid()
        self.series('60007/Scan', ('77310042', 'LINDQVIST^OSWIN'), study, 3, 'T1', 2)
        self.add('60007/Scan/IM-0099.dcm', ('77310042', 'LINDQVIST^OSWINA'), study, generate_uid(), 4, 'T1 post')
        self.add('60007/IM-0100.dcm', ('', ''), study, generate_uid(), 5, 'Loose')
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folder 60007 contains images with 2 different source patient names under one '
                                   'source patient ID.')
        self.assertIn('• identity 1: 60007/Scan (2 files, MR series 3 "T1")', lines)
        self.assertIn('• identity 2: 60007/Scan (1 file, MR series 4 "T1 post")', lines)
        self.assertIn('• no patient name: directly inside 60007 (1 file, MR series 5 "Loose")', lines)
        self.assertEqual(lines[-1], 'To fix: these files share one source patient ID, so they are most likely one person whose '
                                    'patient name was recorded differently (the names are spelled differently). Moving files into '
                                    'another folder will not clear this, because the same ID would then be in two folders. Correct '
                                    'the patient name in the source system so all files match and re-export this patient; if they '
                                    'are different people, correct the patient ID instead. Then choose Check Again.')

    def test_one_person_recorded_two_ways_is_not_told_to_move_files(self):
        # The scanner and the planning system often write the same patient's name differently. Moving files apart can
        # never clear that: the same ID or the same study would then be in two folders. The fix must say so.
        for studies, next_stop in ((1, 'contain images from the same study.'),
                                   (2, 'contain images with the same source patient ID.')):
            with self.subTest(studies=studies):
                shutil.rmtree(self.source)
                self.source.mkdir()
                study = generate_uid()
                images = self.series('60001/MR', ('77310042', 'LINDQVIST^OSWIN'), study, 201, 'T2', 3)
                other = study if studies == 1 else generate_uid()
                self.rtstruct('60001/RT/RS.dcm', ('77310042', 'LÍNDQVIST^OSWIN'), other, images[0])
                lines = self.conflict()
                self.assertEqual(lines[0], 'Patient folder 60001 contains images with 2 different source patient names '
                                           'under one source patient ID.')
                self.assertIn('• identity 2: 60001/RT (1 file, RTSTRUCT series 1 "Structures")', lines)
                self.assertIn('(the names differ only in capitalization or accents)', lines[-1])
                self.assertIn('Moving files into another folder will not clear this', lines[-1])
                self.assertNotIn('numeric folder', lines[-1])
                # Following the old advice (move identity 2 into a new numeric folder) only trades one stop for another.
                shutil.move(self.source / '60001' / 'RT', self.source / '60007')
                self.assertTrue(self.conflict()[0].endswith(next_stop))

    def test_two_patient_ids_in_one_study_are_treated_as_one_person(self):
        study = generate_uid()
        images = self.series('60001/MR', ('0040417719', QUILL[1]), study, 201, 'T2', 3)
        self.rtstruct('60001/RT/RS.dcm', QUILL, study, images[0])
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folder 60001 contains images with 2 different source patient IDs in one study.')
        self.assertTrue(lines[-1].startswith('To fix: these files belong to the same study, so they are most likely one person '
                                             'whose patient ID was recorded differently. Moving files into another folder will '
                                             'not clear this, because the study would then be split across folders.'), lines[-1])
        self.assertNotIn('numeric folder', lines[-1])
        shutil.move(self.source / '60001' / 'RT', self.source / '60007')
        self.assertEqual(self.conflict()[0], 'Patient folders 60001 and 60007 contain images from the same study.')

    def test_name_difference_is_described_without_the_names(self):
        cases = {
            ('DOE^JANE', 'DOE^JANE^^^'): 'the names differ only in spaces or empty ^ components',
            ('DOE^JANE', 'Doe^Jane'): 'the names differ only in capitalization or accents',
            ('GARCÍA^JOSÉ', 'GARCIA^JOSE'): 'the names differ only in capitalization or accents',
            ('DOE^JANE', 'DOE^JANE^M'): 'the names differ after the family and given names, such as a middle name, prefix or suffix',
            ('DOE^JANE', 'Doe^Jane^M'): 'the names differ after the family and given names, such as a middle name, prefix or '
                                        'suffix and in capitalization or accents',
            ('DOE^JANE', 'DOE^JOAN'): 'the names are spelled differently',
        }
        for names, expected in cases.items():
            self.assertEqual(engine.name_difference(names), expected, names)
            for name in names:
                for part in re.split(r'[\W_]+', name):
                    if len(part) >= 3:
                        self.assertNotIn(engine.fold(part), engine.fold(expected))

    def test_folder_of_many_patients_stays_within_the_line_budget(self):
        people = PEOPLE + [(f'7{i:07d}', f'{surname}^ZED') for i, surname in enumerate(
            ['ABERNATHY', 'BRIGHTWATER', 'COLDHARBOUR', 'DUNSTABLE', 'EVERSHOLT', 'FROBISHER'])]
        for index, person in enumerate(people):
            self.series(f'60001/Patient {index:02d}', person, generate_uid(), 201, 'T2', 2)
        lines = self.conflict()
        self.assertEqual(lines[0], f'Patient folder 60001 contains images with {len(people)} different source patient IDs.')
        self.assertEqual(sum(line.startswith('• identity ') for line in lines), 9)
        self.assertIn(f'• and {len(people) - 9} more identities in 60001 ({2 * (len(people) - 9)} files)', lines)
        self.assertIn(f'move the files of identity 2 to identity {len(people)} each into a new numeric folder of its own.', lines[-1])

    # (4) The same instance stored twice -------------------------------------------------------------------
    def test_duplicate_image_reports_both_relative_file_paths(self):
        self.series('60005/T2 Axial', QUILL, generate_uid(), 201, 'T2 Axial 3mm', 3)
        (self.source / '60005' / 'Extra').mkdir()
        shutil.copyfile(self.source / '60005' / 'T2 Axial' / 'IM-0002.dcm', self.source / '60005' / 'Extra' / 'IM-0002 copy.dcm')
        self.series('60006/T2 Axial', ROE, generate_uid(), 201, 'T2 Axial 3mm', 2)
        self.assertEqual(self.conflict(), [
            'Patient folder 60005 contains the same image twice.',
            '• 60005/Extra/IM-0002 copy.dcm and 60005/T2 Axial/IM-0002.dcm (MR series 201 "T2 Axial 3mm")',
            'To fix: remove one of the two copies (60005/Extra holds only copies, so it can be deleted), then choose Check Again.'])

    def test_duplicated_folder_of_uid_named_files_is_grouped_and_masked(self):
        study, series = generate_uid(), generate_uid()
        for _ in range(3):
            self.add(f'60005/T2/{generate_uid()}.dcm', QUILL, study, series, 201, 'T2')
        shutil.copytree(self.source / '60005' / 'T2', self.source / '60005' / 'T2 copy')
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folder 60005 contains 3 duplicate images.')
        self.assertEqual(lines[1], '• 3 files in 60005/T2 copy repeat files in 60005/T2 (MR series 201 "T2"), '
                                   'for example 60005/T2/….dcm and 60005/T2 copy/….dcm')
        self.assertEqual(lines[2], 'To fix: remove one of the two copies of each image (60005/T2 copy holds only copies, '
                                   'so it can be deleted), then choose Check Again.')

    def test_a_folder_is_called_spare_only_if_nothing_else_is_in_or_below_it(self):
        def note(folder):
            (folder / 'notes.txt').write_text('Synthetic')
        def hidden(folder):
            shutil.copyfile(folder.parent / 'T2' / 'IM-0001.dcm', folder / '.IM-0009.dcm')
            self.redo(folder / '.IM-0009.dcm')
        def deeper(folder):
            self.series(f'60005/{folder.name}/More', QUILL, generate_uid(), 5, 'Own', 1)
        for extra in (None, note, hidden, deeper):
            with self.subTest(extra=extra and extra.__name__):
                shutil.rmtree(self.source / '60005', ignore_errors=True)
                self.series('60005/T2', QUILL, generate_uid(), 201, 'T2', 3)
                note(self.source / '60005' / 'T2')
                again = self.source / '60005' / 'Again'
                again.mkdir()
                for name in ('IM-0001.dcm', 'IM-0002.dcm'):
                    shutil.copyfile(self.source / '60005' / 'T2' / name, again / name)
                (again / '.DS_Store').write_bytes(b'')
                (again / '._IM-0001.dcm').write_bytes(b'\0\x05\x16\x07\0\x02\0\0' + bytes(74))
                if extra:
                    extra(again)
                self.assertEqual('(60005/Again holds only copies, so it can be deleted)' in self.conflict()[-1], extra is None)

    def test_changed_copies_in_another_patient_folder_are_not_to_be_deleted(self):
        self.series('60005', QUILL, generate_uid(), 201, 'T2', 2)
        shutil.copytree(self.source / '60005', self.source / '60006')
        for path in (self.source / '60006').iterdir():
            self.redo(path, study=generate_uid(), image=False, person=ROE)
        text = '\n'.join(self.conflict())
        self.assertIn('Patient folders 60005 and 60006 contain 2 pairs of files with the same instance UID, all with different content.', text)
        self.assertIn('To fix: compare the files of each pair and remove the wrong one, or export the images again if all are needed.', text)
        self.assertNotIn('delete', text)

    def test_only_identical_files_are_called_copies(self):
        self.series('60005/A', QUILL, generate_uid(), 201, 'T2', 2)
        shutil.copytree(self.source / '60005' / 'A', self.source / '60005' / 'B')
        text = '\n'.join(self.conflict())
        self.assertIn('contains 2 duplicate images', text)
        self.assertIn('60005/B', text)
        self.assertIn('delete', text)
        path = sorted((self.source / '60005' / 'B').iterdir())[0]
        path.write_bytes(path.read_bytes()[:-1] + b'\x55')      # the same size, another pixel
        text = '\n'.join(self.conflict())
        self.assertIn('contains 2 pairs of files with the same instance UID, 1 with different content.', text)
        self.assertNotIn('delete', text)

    def test_copies_among_other_files_are_not_to_be_deleted_with_them(self):
        for own in ('60002/Mixed', '60002/Mixed/More'):
            with self.subTest(own=own):
                for folder in ('60001', '60002'):
                    shutil.rmtree(self.source / folder, ignore_errors=True)
                self.series('60001/T2', QUILL, generate_uid(), 201, 'T2', 3)
                self.series('60002/Own', ROE, generate_uid(), 5, 'Own', 3)
                (self.source / '60002' / 'Mixed').mkdir()
                for path in (self.source / '60001' / 'T2').iterdir():
                    shutil.copyfile(path, self.source / '60002' / 'Mixed' / ('copy ' + path.name))
                self.series(own, ROE, generate_uid(), 6, 'Own', 2)
                self.assertIn('To fix: delete the files of this study in 60002/Mixed; they are copies of files already in 60001. '
                              'Keep all other files there.', self.conflict()[-1])

    def test_files_of_a_study_among_others_are_not_to_be_moved_with_them(self):
        study = generate_uid()
        self.series('60001/T2', QUILL, study, 201, 'T2', 3)
        self.series('60002/Mixed/A', ROE, generate_uid(), 5, 'Own', 3)
        self.series('60002/Mixed', QUILL, study, 202, 'T1', 1)
        self.assertIn('To fix: move the files of this study in 60002/Mixed into 60001.', self.conflict()[-1])

    # Names stored decomposed (HFS+), without accents, or with accents replaced -------------------------------
    def test_decomposed_accent_stripped_and_replaced_names_are_masked(self):
        # macOS HFS+ volumes store file names decomposed; exporters often drop accents or replace them with '_'.
        person = ('12345', 'GARCÍA^JOSÉ')
        decomposed = (person[0], unicodedata.normalize('NFD', person[1]))
        study = generate_uid()
        images = self.series('60001/MR', person, study, 201, 'T2', 6)
        stray = {unicodedata.normalize('NFD', 'GARCÍA^JOSÉ_12345_RTst_T2'): '60002/…_RTst_T2',
                 'GARCIA^JOSE_12345_MR_DWI': '60002/…_MR_DWI',
                 'GARC_A^JOS__12345_MR_ADC': '60002/…_MR_ADC'}
        folders = list(stray)
        self.rtstruct(f'60002/{folders[0]}/RS.dcm', decomposed, study, images[0])
        self.series(f'60002/{folders[1]}', person, study, 301, 'DWI', 1)
        self.series(f'60002/{folders[2]}', person, study, 401, 'ADC', 1)
        self.series('60002/Own', ROE, generate_uid(), 5, 'Own', 2)
        self.assertIn(folders[0], os.listdir(self.source / '60002'))    # still decomposed on disk
        lines = self.conflict()
        message = '\n'.join(lines)
        self.assertEqual(lines[0], 'Patient folders 60001 and 60002 contain images from the same study.')
        for shown in stray.values():
            self.assertTrue(any(line.startswith(f'• {shown} (1 file, ') for line in lines), message)
        for fragment in ('garc', 'jos', '12345'):
            self.assertNotIn(fragment, engine.fold(message))

    def test_decomposed_file_name_in_a_duplicate_pair_is_masked(self):
        person = ('12345', 'GARCÍA^JOSÉ')
        self.series('60005/T2', person, generate_uid(), 201, 'T2', 2)
        name = unicodedata.normalize('NFD', 'GARCÍA^JOSÉ copia.dcm')
        shutil.copyfile(self.source / '60005' / 'T2' / 'IM-0001.dcm', self.source / '60005' / 'T2' / name)
        lines = self.conflict()
        self.assertEqual(lines[1], '• 60005/T2/… copia.dcm and 60005/T2/IM-0001.dcm (MR series 201 "T2")')
        for fragment in ('garc', 'jos'):
            self.assertNotIn(fragment, engine.fold('\n'.join(lines)))

    # Folders that look alike once patient details are masked -----------------------------------------------
    def test_look_alike_folders_are_told_apart_by_their_hidden_name_start(self):
        # Every patient's export has the same protocol suffixes, so a misfiled series looks like the patient's own.
        self.exported_patient('60001', ALDER, generate_uid())
        self.exported_patient('60006', BRAMBLE, generate_uid())
        shutil.move(self.source / '60001' / exported(ALDER, DWI), self.source / '60006')
        lines = self.conflict()
        shown = f'60006/…_MR_…_{DWI}'
        hint = 'of 2 folders that look alike here, the one whose full name starts like the folder names in 60001'
        self.assertIn(f'• {shown} (4 files, MR series 301 "DWI_High"; {hint}), likely misfiled', lines)
        self.assertTrue(lines[-1].startswith(f'To fix: move the files in {shown} ({hint}) into 60001. They most likely belong '
                                             'there, because they carry a different source patient ID'), lines[-1])
        # Following the fix clears the batch and leaves the receiving patient's own look-alike folder in place.
        shutil.move(self.source / '60006' / exported(ALDER, DWI), self.source / '60001')
        self.assertEqual(self.patients(), {'60001': (7, 2), '60006': (7, 2)})

    def test_copied_look_alike_folder_is_named_for_deletion(self):
        self.exported_patient('60001', ALDER, generate_uid())
        self.exported_patient('60006', BRAMBLE, generate_uid())
        shutil.copytree(self.source / '60001' / exported(ALDER, T2), self.source / '60006' / exported(ALDER, T2))
        lines = self.conflict()
        shown = f'60006/…_MR_…_{T2}'
        hint = 'of 2 folders that look alike here, the one whose full name starts like the folder names in 60001'
        self.assertIn(f'• {shown} (3 files, MR series 201 "T2 Axial 3mm"; {hint}), likely misfiled (copies of files in 60001)', lines)
        self.assertTrue(lines[-1].startswith(f'To fix: delete the files in {shown} ({hint}); they are copies of files '
                                             'already in 60001.'), lines[-1])
        shutil.rmtree(self.source / '60006' / exported(ALDER, T2))
        self.assertEqual(self.patients(), {'60001': (7, 2), '60006': (7, 2)})

    def test_copies_that_cannot_be_told_apart_are_never_called_deletable(self):
        # The home folder keeps its files directly inside, so no folder name identifies the copy: only its position does.
        study = generate_uid()
        self.series('60001', ALDER, study, 201, 'T2 Axial 3mm', 3)
        self.series(f'60006/{exported(BRAMBLE, T2)}', BRAMBLE, generate_uid(), 201, 'T2 Axial 3mm', 3)
        copy = self.source / '60006' / exported(ALDER, T2)
        shutil.copytree(self.source / '60001', copy)
        lines = self.conflict()
        shown = f'60006/…_MR_…_{T2}'
        hint = 'the 1st of 2 folders that look alike here, sorted by name'
        self.assertIn(f'• {shown} (3 files, MR series 201 "T2 Axial 3mm"; {hint}), likely misfiled (copies of files in 60001)', lines)
        self.assertTrue(lines[-1].startswith(f'To fix: move the files in {shown} ({hint}) into 60001.'), lines[-1])
        self.assertIn('they are copies of files already in 60001', lines[-1])
        self.assertNotIn('delete', lines[-1].casefold())

    def test_mixed_identity_look_alike_folders_are_given_their_position(self):
        self.exported_patient('60006', BRAMBLE, generate_uid())
        self.series(f'60006/{exported(ALDER, DWI)}', ALDER, generate_uid(), 301, 'DWI_High', 4)
        lines = self.conflict()
        shown = f'60006/…_MR_…_{DWI}'
        self.assertEqual(lines[1], f'• identity 1: {shown} (the 2nd of 2 folders that look alike here, sorted by name) and '
                                   f'60006/…_MR_…_{T2} (7 files, MR series 201 "T2 Axial 3mm", MR series 301 "DWI_High")')
        self.assertEqual(lines[2], f'• identity 2: {shown} (4 files, MR series 301 "DWI_High"; the 1st of 2 folders that look '
                                   'alike here, sorted by name)')
        # Finder lists the identity 2 folder first when sorted by name.
        self.assertEqual(sorted(os.listdir(self.source / '60006'))[0], exported(ALDER, DWI))

    def test_duplicate_with_look_alike_file_names_gives_each_position(self):
        study, series = generate_uid(), generate_uid()
        names = [f'{generate_uid()}.dcm' for _ in range(5)]
        for name in names:
            self.add(f'60005/T2/{name}', QUILL, study, series, 201, 'T2')
        copy = f'{generate_uid()}.dcm'
        shutil.copyfile(self.source / '60005' / 'T2' / names[2], self.source / '60005' / 'T2' / copy)
        lines = self.conflict()
        def natural(name):      # macOS compares runs of digits by value, computed in 64 bits
            return [(0, int(run) % 2 ** 64, '') if run.isdigit() else (1, 0, run) for run in re.findall(r'\d+|\D', name)]
        order = sorted(names + [copy], key=natural)
        first, again = sorted([names[2], copy], key=natural)        # the walk meets them in this order
        self.assertEqual(lines[1], f'• MR series 201 "T2": 60005/T2/….dcm (the {ordinal(order.index(first) + 1)} of 6 files '
                                   f'that look alike here, sorted by name) and 60005/T2/….dcm (the '
                                   f'{ordinal(order.index(again) + 1)} of 6 files that look alike here, sorted by name)')
        self.assertEqual(lines[2], 'To fix: remove one of the two copies, then choose Check Again.')

    # Following the advice word for word, then checking again ------------------------------------------------
    def rewrite(self, path, **values):
        """Change a file as a correction in the source system, or an edit of the image, would."""
        ds = pydicom.dcmread(path)
        for key, value in values.items():
            setattr(ds, key, value)
        ds.save_as(path, enforce_file_format=True)
        self.datasets.append(ds)

    def contents(self):
        return {path.read_bytes() for path in self.source.rglob('*.dcm')}

    def test_only_the_very_file_that_is_identical_is_to_be_deleted(self):
        study = generate_uid()
        self.series('60001', QUILL, study, 201, 'T2', 3)
        (self.source / '60002').mkdir()
        shutil.copyfile(self.source / '60001' / 'IM-0001.dcm', self.source / '60002' / 'same.dcm')
        shutil.copyfile(self.source / '60001' / 'IM-0001.dcm', self.source / '60002' / 'edited.dcm')
        self.rewrite(self.source / '60002' / 'edited.dcm', WindowCenter='9')
        before = self.contents()
        fix = self.conflict()[-1]
        self.assertNotIn('delete the files', fix)
        self.assertIn('Do not move 60002/same.dcm: delete it, because it is a copy of a file already in 60001.', fix)
        self.assertIn('if the Finder finds a file of the same name, keep both.', fix)
        (self.source / '60002' / 'same.dcm').unlink()
        shutil.move(self.source / '60002' / 'edited.dcm', self.source / '60001' / 'edited.dcm')
        (self.source / '60002').rmdir()
        self.assertIn('two files with the same instance UID but different content', self.conflict()[0])
        self.assertEqual(self.contents(), before)

    def test_three_folders_of_which_one_differs_do_not_hold_the_same_images(self):
        study = generate_uid()
        self.series('60001', QUILL, study, 201, 'T2', 1)
        for folder in ('60002', '60003'):
            shutil.copytree(self.source / '60001', self.source / folder)
        self.rewrite(self.source / '60003' / 'IM-0001.dcm', WindowCenter='9')
        self.assertNotIn('delete', self.conflict()[-1])

    def test_a_folder_with_a_file_found_nowhere_else_is_not_said_to_hold_only_copies(self):
        self.series('60005/a', QUILL, generate_uid(), 201, 'T2', 2)          # X and Y
        (self.source / '60005' / 'b').mkdir()
        for name in ('X1.dcm', 'X2.dcm', 'Z.dcm'):
            shutil.copyfile(self.source / '60005' / 'a' / 'IM-0001.dcm', self.source / '60005' / 'b' / name)
        self.redo(self.source / '60005' / 'b' / 'Z.dcm')
        before = self.contents()
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folder 60005 contains the same image 3 times.')
        self.assertEqual(lines[-1], 'To fix: keep one copy of each image, then choose Check Again.')
        for name in ('X1.dcm', 'X2.dcm'):
            (self.source / '60005' / 'b' / name).unlink()
        self.assertEqual(self.patients(), {'60005': (3, 1)})
        self.assertEqual(self.contents(), before)

    def test_only_identities_that_share_a_study_are_taken_for_one_person(self):
        study = generate_uid()
        images = self.series('60001/CT', ('0040417719', QUILL[1]), study, 201, 'T2', 3)
        self.series('60001/Other', ROE, generate_uid(), 5, 'Own', 2)
        self.rtstruct('60001/RT/RS.dcm', QUILL, study, images[0])
        fix = self.conflict()[-1]
        self.assertTrue(fix.startswith('To fix: identity 1 and identity 3 share a study, so they are most likely one person'), fix)
        self.assertIn('Keep identity 1 and identity 3 in 60001 and move the identity 2 files into a new numeric folder.', fix)
        shutil.move(self.source / '60001' / 'Other', self.source / '60007')
        self.rewrite(self.source / '60001' / 'RT' / 'RS.dcm', PatientID='0040417719')
        self.assertEqual(self.patients(), {'60001': (4, 2), '60007': (2, 1)})

    def test_names_that_differ_only_in_empty_components_or_blanks_are_one_name(self):
        study = generate_uid()
        images = self.series('60001/MR', QUILL, study, 201, 'T2', 2)
        self.rtstruct('60001/RT/RS.dcm', (QUILL[0], ' QUILL ^AURELIA^^^='), study, images[0])
        self.assertEqual(self.patients(), {'60001': (3, 2)})

    def test_capitals_under_one_patient_id_are_one_name(self):
        other = (QUILL[0], 'Quill^Aurelia')
        study = generate_uid()
        images = self.series('60001/MR', QUILL, study, 201, 'T2', 2)
        self.rtstruct('60001/RT/RS.dcm', other, study, images[0])
        self.assertEqual(self.patients(), {'60001': (3, 2)})
        self.series('60001/Loose', ('', QUILL[1]), generate_uid(), 5, 'Loose', 1)     # one file without an ID
        self.assertIn('(the names differ only in capitalization or accents)', self.conflict()[-1])
        shutil.rmtree(self.source / '60001' / 'Loose')
        shutil.move(self.source / '60001' / 'RT', self.source / '60002')
        self.redo(self.source / '60002' / 'RS.dcm', study=generate_uid(), image=False, person=other)
        self.assertIn('combine the folders under one number.', self.conflict()[-1])
        shutil.move(self.source / '60002' / 'RS.dcm', self.source / '60001' / 'RS.dcm')
        (self.source / '60002').rmdir()
        self.assertEqual(self.patients(), {'60001': (3, 2)})

    def test_an_identity_is_also_in_a_folder_that_is_grouped_by_name(self):
        a, b = PEOPLE[:2]
        other = (b[0], b[1] + ' JR')
        self.series('60001/A', a, generate_uid(), 1, 'T2', 2)
        self.series('60001/B', b, generate_uid(), 2, 'T2', 1)
        self.series('60002/B', b, generate_uid(), 3, 'T2', 1)
        self.series('60002/C', other, generate_uid(), 4, 'T2', 1)
        lines = self.conflict()
        self.assertTrue(any(line.startswith('• identity 2: 60001/B ') and line.endswith(', also in 60002') for line in lines), lines)
        self.assertIn('dentity 2 is also in 60002, but the recorded patient names or IDs differ', lines[-1])
        for path in (self.source / '60002' / 'C').iterdir():
            self.rewrite(path, PatientName=b[1])
        shutil.move(self.source / '60001' / 'B', self.source / '60002' / 'B1')
        self.assertEqual(self.patients(), {'60001': (2, 1), '60002': (3, 3)})

    def test_several_mixed_folders_say_where_identities_that_share_a_study_go(self):
        a, b, c, d, e = PEOPLE[:5]
        study = generate_uid()
        self.series('60001/A', a, generate_uid(), 1, 'T2', 3)
        self.series('60001/B', b, study, 2, 'T2', 1)
        self.series('60001/C', c, study, 3, 'T2', 1)
        self.series('60002/D', d, generate_uid(), 4, 'T2', 2)
        self.series('60002/E', e, generate_uid(), 5, 'T2', 1)
        fix = self.conflict()[-1]
        self.assertIn('In 60001, move the identity 2 and identity 3 files together into a new numeric folder.', fix)
        (self.source / '60003').mkdir()
        for name in ('B', 'C'):
            shutil.move(self.source / '60001' / name, self.source / '60003' / name)
        shutil.move(self.source / '60002' / 'E', self.source / '60004')
        for path in (self.source / '60003' / 'C').iterdir():    # "correct the patient ID so that they match"
            self.rewrite(path, PatientID=b[0], PatientName=b[1])
        self.assertEqual(self.patients(), {'60001': (3, 1), '60002': (2, 1), '60003': (2, 2), '60004': (1, 1)})

    def test_copies_in_more_than_three_locations_are_announced(self):
        homes = (('60001', '60002', QUILL), ('60003', '60004', ROE))
        for home, stray, person in homes:
            self.series(f'{home}/MR', person, generate_uid(), 201, 'T2', 6)      # more than the copies, so it is home
            for number, name in enumerate('abcd', 1):
                (self.source / stray / name).mkdir(parents=True)
                shutil.copyfile(self.source / home / 'MR' / f'IM-000{number}.dcm', self.source / stray / name / 'copy.dcm')
        before = self.contents()
        fix = self.conflict()[-1]
        self.assertIn('delete them and keep all other files there. Other copies are listed as duplicates at the next check.', fix)
        for home, stray, _ in homes:        # the marked files are deleted, the unlisted one is moved as told
            for name in 'abc':
                shutil.rmtree(self.source / stray / name)
            shutil.move(self.source / stray / 'd' / 'copy.dcm', self.source / home / 'MR' / 'moved.dcm')
            shutil.rmtree(self.source / stray)
        self.assertIn('duplicate images', self.conflict()[0])
        for home, _, _ in homes:
            (self.source / home / 'MR' / 'moved.dcm').unlink()
        self.assertEqual(self.patients(), {'60001': (6, 1), '60003': (6, 1)})
        self.assertEqual(self.contents(), before)

    def test_one_split_study_with_copies_in_many_locations_mentions_them(self):
        self.series('60001/MR', QUILL, generate_uid(), 201, 'T2', 6)
        for number, name in enumerate('abcd', 1):
            (self.source / '60002' / name).mkdir(parents=True)
            shutil.copyfile(self.source / '60001' / 'MR' / f'IM-000{number}.dcm', self.source / '60002' / name / 'copy.dcm')
        self.assertIn('are listed as duplicates at the next check.', self.conflict()[-1])

    def test_folders_whose_names_differ_are_corrected_before_they_are_combined(self):
        other = (QUILL[0], 'QUILL^AURELIE')
        for studies in (1, 2):
            with self.subTest(studies=studies):
                shutil.rmtree(self.source)
                self.source.mkdir()
                study = generate_uid()
                self.series('60001/MR', QUILL, study, 201, 'T2', 3)
                self.series('60002/DWI', other, study if studies == 1 else generate_uid(), 301, 'DWI', 2)
                fix = self.conflict()[-1]
                self.assertIn('correct them in the source system first', fix)
                self.assertNotIn('To fix: move', fix)
                self.assertNotIn(', combine the folders under one number', fix)
                for path in (self.source / '60002' / 'DWI').iterdir():
                    self.rewrite(path, PatientName=QUILL[1])
                shutil.move(self.source / '60002' / 'DWI', self.source / '60001')
                (self.source / '60002').rmdir()
                self.assertEqual(self.patients(), {'60001': (5, 2)})

    def test_several_mixed_folders_give_each_identity_one_folder_of_its_own(self):
        a, b, c, d = PEOPLE[:4]
        self.series('60001/A', a, generate_uid(), 1, 'T2', 3)
        self.series('60001/B', b, generate_uid(), 2, 'T2', 1)
        self.series('60001/C', c, generate_uid(), 3, 'T2', 1)
        self.series('60002/D', d, generate_uid(), 4, 'T2', 2)
        self.series('60002/B', b, generate_uid(), 5, 'T2', 1)
        lines = self.conflict()
        self.assertNotIn('also in 6000', '\n'.join(lines))     # neither folder keeps the identity that both hold
        self.assertIn('into a new numeric folder of its own', lines[-1])
        self.assertIn('An identity listed in several of these folders goes into one folder only.', lines[-1])
        (self.source / '60003').mkdir()
        shutil.move(self.source / '60001' / 'B', self.source / '60003' / 'B1')
        shutil.move(self.source / '60002' / 'B', self.source / '60003' / 'B2')
        shutil.move(self.source / '60001' / 'C', self.source / '60004')
        # The study of this identity differs in both folders, which is no conflict once they are one.
        self.assertEqual(self.patients(), {'60001': (3, 1), '60002': (2, 1), '60003': (2, 2), '60004': (1, 1)})

    def test_linked_files_are_not_to_be_moved_apart(self):
        images = self.series('60001/CT', QUILL, generate_uid(), 2, 'Pelvis', 3, modality='CT')
        self.rtstruct('60001/RT/RS.dcm', ('99887766', QUILL[1]), generate_uid(), images[0])
        fix = self.conflict()[-1]
        self.assertIn('so they cannot be moved apart: correct the patient ID in the source system', fix)
        self.assertNotIn('numeric folder', fix)
        self.rewrite(self.source / '60001' / 'RT' / 'RS.dcm', PatientID=QUILL[0])
        self.assertEqual(self.patients(), {'60001': (4, 2)})

    def test_copies_in_several_split_studies_are_deleted_and_not_moved(self):
        for home, stray, person in (('60001', '60002', QUILL), ('60003', '60004', ROE)):
            self.series(f'{home}/MR', person, generate_uid(), 201, 'T2', 3)
            (self.source / stray).mkdir()
            shutil.copyfile(self.source / home / 'MR' / 'IM-0001.dcm', self.source / stray / 'copy.dcm')
        before = self.contents()
        lines = self.conflict()
        self.assertIn('Study 1 in 60001/MR (3 files, MR series 201 "T2"), also in:', lines)
        self.assertIn('• directly inside 60002 (1 file, MR series 201 "T2"), likely misfiled (a copy of a file in 60001)', lines)
        self.assertIn('Do not move files marked "likely misfiled (copies of files in …)" or "(a copy of a file in …)": delete '
                      'them', lines[-1])
        for stray in ('60002', '60004'):
            shutil.rmtree(self.source / stray)
        self.assertEqual(self.patients(), {'60001': (3, 1), '60003': (3, 1)})
        self.assertEqual(self.contents(), before)

    def test_counts_and_places_are_worded_for_one_and_for_several(self):
        self.series('60005', QUILL, generate_uid(), 201, 'T2', 1)
        for name in ('two.dcm', 'three.dcm'):
            shutil.copyfile(self.source / '60005' / 'IM-0001.dcm', self.source / '60005' / name)
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folder 60005 contains the same image 3 times.')
        self.assertTrue(lines[1].startswith('• 1 image is stored in 3 files directly inside 60005 ('), lines[1])
        self.assertNotIn('in directly', '\n'.join(lines))

    # Reporting behaviour shared by all four ----------------------------------------------------------------
    def test_unrelated_problems_are_named_after_the_main_one(self):
        study = generate_uid()
        images = self.series('60001/MR', QUILL, study, 201, 'T2', 3)
        self.rtstruct('60002/RT/RS.dcm', QUILL, study, images[0])
        self.series('60005/T2', ROE, generate_uid(), 201, 'T2', 2)
        shutil.copyfile(self.source / '60005' / 'T2' / 'IM-0001.dcm', self.source / '60005' / 'T2' / 'IM-0001 copy.dcm')
        self.series('60007/A', PEOPLE[0], generate_uid(), 1, 'T2', 1)
        self.series('60007/B', PEOPLE[1], generate_uid(), 1, 'T2', 1)
        lines = self.conflict()
        self.assertEqual(lines[0], 'Patient folders 60001 and 60002 contain images from the same study.')
        self.assertEqual(lines[-1], 'Also found: 60007 holds more than one source patient identity; duplicate images in 60005. '
                                    'Choose Check Again after the fix above to see the details.')

    def test_other_scan_errors_keep_their_fixed_messages(self):
        study = generate_uid()
        images = self.series('60001/MR', QUILL, study, 201, 'T2', 2)
        self.rtstruct('60002/RT/RS.dcm', QUILL, study, images[0])
        (self.source / '60003').mkdir()
        (self.source / '60003' / 'bad.dcm').write_bytes(b'not dicom')
        (self.source / '60004').mkdir()
        with self.assertRaises(engine.BatchError) as caught:
            engine.scan(self.source)
        self.assertEqual(str(caught.exception).split('\n'), [
            '1 file in patient folder 60003 cannot be processed.',
            '• 1 file could not be read: the 1st of 1 item in 60003, sorted by name',
            '• Patient folder 60004 contains no readable DICOM files.',
            'To fix: copy or export damaged files again, or move them out of the batch. '
            'Add DICOM files to folders that have none, or move those folders out of the batch. Then choose Check Again.',
            'Also found: patient folders 60001 and 60002 contain images from the same study. '
            'Choose Check Again after the fix above to see the details.'])
        (self.source / '60003' / 'bad.dcm').unlink()
        (self.source / '60003').rmdir()
        (self.source / '60004').rmdir()
        self.assertTrue(self.conflict()[0].startswith('Patient folders 60001 and 60002'))

    def test_cli_scan_reports_the_same_message_without_absolute_paths(self):
        study = generate_uid()
        images = self.series('60001/MR', QUILL, study, 201, 'T2', 2)
        self.rtstruct('60002/RT/RS.dcm', QUILL, study, images[0])
        result = subprocess.run([sys.executable, str(ENGINE), '--source', str(self.source), '--scan'],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, '')
        event = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(event['event'], 'error')
        with self.assertRaises(engine.BatchError) as caught:
            engine.scan(self.source)
        self.assertEqual(event['message'], str(caught.exception))
        self.assertNotIn(str(self.root), result.stdout)
        self.assert_no_source_identity(result.stdout)

    def test_redact_masks_names_ids_dates_and_uids(self):
        terms = {'quill', 'aurelia', '40417719', 'no'}
        cases = {
            'QUILL^AURELIA_40417719_RTst_2026-01-02_101010_Pelvis.Plan_Contours.2026-01-02_n1__00000':
                '…_RTst_…_Pelvis.Plan_Contours.…_n1__00000',
            '1.2.826.0.1.3680043.8.498.31415926535897932384.dcm': '….dcm',
            'Scan 03.17.2025': 'Scan …', '17-Mar-2025 CT': '… CT', 'Mar 17, 2025 CT': '… CT', 'MRN12345678': 'MRN…',
            'AureliaQ T2': '… T2', 'No contrast': '… contrast', 'Nordic T2': 'Nordic T2',
            'RT Structures': 'RT Structures', 'DWI_High': 'DWI_High', 'T2 Axial 3mm 24cm': 'T2 Axial 3mm 24cm',
        }
        for text, expected in cases.items():
            self.assertEqual(engine.redact(text, terms), expected, text)
        # Terms are folded; names match composed, decomposed, accent-stripped, transliterated or partly replaced.
        terms = {engine.fold(word) for word in ('GARCÍA', 'JOSÉ', 'ÖBERG', '山田', '12012345')}
        cases = {
            unicodedata.normalize('NFD', 'GARCÍA^JOSÉ_RTst'): '…_RTst', 'GARCIA^JOSE_RTst': '…_RTst',
            'garcía josé RTst': '… RTst', 'GARC_A^JOS__RTst': '…__RTst', 'ØBERG T2': '… T2', 'OEBERG T2': 'OEBERG T2',
            '山田太郎_MR': '…_MR', 'Series 201': 'Series 201', 'T2 Axial': 'T2 Axial',
        }
        for text, expected in cases.items():
            self.assertEqual(engine.redact(text, terms), expected, text)


if __name__ == '__main__':
    unittest.main()
