"""Texts that are not in the character set the file declares: names are still found, and the labels stay readable.

All data is synthetic.
"""
import unittest

import pydicom

import test_label_names

engine = test_label_names.engine

# What the file declares, how the texts are really stored, the patient name, a label, and the label in the output.
CASES = {
    'UTF-8 without a declaration': (None, 'utf-8', 'MÜLLER^JÖRG', 'T2 Müller', 'T2 X'),
    'UTF-8 declared as Latin-1': ('ISO_IR 100', 'utf-8', 'MÜLLER^JÖRG', 'T2 Müller Größe', 'T2 X Größe'),
    'UTF-8 declared as Cyrillic': ('ISO_IR 144', 'utf-8', 'ИВАНОВ^ИВАН', 'T2 ИВАНОВ', 'T2 X'),
    'Latin-1 declared as UTF-8': ('ISO_IR 192', 'latin-1', 'MÜLLER^JÖRG', 'T2 Müller Größe', 'T2 X Größe'),
    'Latin-1 without a declaration': (None, 'latin-1', 'MÜLLER^JÖRG', 'T2 Müller', 'T2 X'),
    'Latin-1 as declared': ('ISO_IR 100', 'latin-1', 'MÜLLER^JÖRG', 'T2 Müller Größe', 'T2 X Größe'),
    'UTF-8 as declared': ('ISO_IR 192', 'utf-8', 'MÜLLER^JÖRG', 'T2 Müller Größe', 'T2 X Größe'),
    'Cyrillic as declared': ('ISO_IR 144', 'iso8859_5', 'ИВАНОВ^ИВАН', 'T2 ИВАНОВ', 'T2 X'),
    'Cyrillic without a declaration': (None, 'cp1251', 'ИВАНОВ^ИВАН', 'T2 ИВАНОВ', 'T2 X'),
    'Chinese as declared': ('GB18030', 'gb18030', '王^小东', 'T2 王小东', 'T2 X'),
    'Chinese without a declaration': (None, 'gb18030', '王^小东', 'T2 王小东', 'T2 X'),
}


class CharacterSetTests(test_label_names.LabelCase):
    def raw_image(self, declared, encoding, person, label, patient='001', name='IM1.dcm', like=None):
        """An image whose name and label are stored in this encoding, whatever the file declares."""
        def change(ds):
            if declared:
                ds.SpecificCharacterSet = declared
        texts = {b'N' * 40: person, b'L' * 40: label}
        ds = self.image(patient, name, like=like, change=change, PatientName='N' * 40, SeriesDescription='L' * 40)
        path = self.source / patient / name
        content = path.read_bytes()
        for place, text in texts.items():
            self.assertEqual(content.count(place), 1)
            content = content.replace(place, (text if isinstance(text, bytes) else text.encode(encoding)).ljust(40))
        path.write_bytes(content)
        return ds

    def test_names_are_found_and_labels_stay_readable(self):
        for number, (title, (declared, encoding, person, label, expected)) in enumerate(CASES.items()):
            with self.subTest(title):
                self.output = self.root / f'output {number}'
                self.raw_image(declared, encoding, person, label)
                self.run_batch()
                [path] = self.output.rglob('*.dcm')
                self.assertEqual(pydicom.dcmread(path).SeriesDescription, expected)
                for part in person.split('^'):
                    for text in (part, part.title()):
                        self.assertNotIn(text.encode(encoding), path.read_bytes())

    def test_a_label_in_another_encoding_than_the_name(self):
        first = self.raw_image('ISO_IR 100', 'latin-1', 'MÜLLER^JÖRG', 'T2')
        self.raw_image(None, 'utf-8', 'MÜLLER^JÖRG', 'T1 Müller', name='IM2.dcm', like=first)
        self.run_batch()
        self.assertEqual({ds.SeriesDescription for ds in self.published()}, {'T2', 'T1 X'})

    def test_a_damaged_text_does_not_hide_the_name(self):
        # Cut within a character, or with one byte of another character set.
        for number, (declared, encoding, person, stored, expected) in enumerate((
                ('ISO_IR 192', 'utf-8', 'MÜLLER^JOSÉ', 'T2 Müller José é'.encode()[:-1], 'T2 X \ufffd'),
                (None, 'utf-8', 'MÜLLER^JOSÉ', 'T2 Müller José é'.encode()[:-1], 'T2 X \ufffd'),
                ('ISO_IR 192', 'utf-8', 'MÜLLER^JOSÉ', 'Müller 90'.encode() + b'\xb0', 'X 90\ufffd'),
                ('ISO_IR 192', 'utf-8', 'MÜLLER^JOSÉ', 'Müller '.encode() + b'\xb0 \xb1 \xb2 \xb3', 'X ° ± ² ³'),
                ('GB18030', 'gb18030', '张伟明', 'T2 张伟明 头'.encode('gb18030')[:-1], 'T2 X \ufffd'),
                ('ISO 2022 IR 149', 'euc_kr', '김철수', 'T2 김철수 뇌'.encode('euc_kr')[:-1], 'T2 X ?'),
                ('GB18030', 'utf-8', '张伟明', 'T2 张伟明', 'T2 X'),
                ('GB18030', 'utf-8', '张伟明', 'MR张伟明 T2', 'MRX T2'),
                ('GB18030', 'utf-8', '张^伟', '脑张伟 T2', 'X T2'),
                ('GB18030', 'utf-8', '张伟', '脑张伟脑', 'X'),              # these bytes are valid in both sets
                ('GB18030', 'utf-8', '张伟', '脑张伟脑头'.encode()[:-1], 'X\ufffd'),
                ('ISO 2022 IR 149', 'utf-8', '김철수', '뇌김철수 T2', 'X T2'),
                ('ISO_IR 192', 'utf-8', 'Müller-Lüdke^Hans', 'Lüdke 90'.encode() + b'\xb0\xb1\xb5', 'X 90°±µ'),
                ('ISO_IR 192', 'utf-8', "D'Éon^Zoë", 'Éon 90'.encode() + b'\xb0\xb1\xb5', 'X 90°±µ'),
                (None, 'shift_jis', '山田^太郎', 'T2 山田'.encode('shift_jis'), 'T2 X'))):
            with self.subTest(declared=declared, stored=stored):
                self.output = self.root / f'output {number}'
                self.raw_image(declared, encoding, person, stored)
                self.run_batch()
                [path] = self.output.rglob('*.dcm')
                self.assertEqual(pydicom.dcmread(path).SeriesDescription, expected)

    def test_a_damaged_name(self):
        self.raw_image('ISO_IR 192', 'utf-8', 'Müller^Jürgé'.encode()[:-1], 'Müller knee')
        self.run_batch()
        self.assertEqual(self.published()[0].SeriesDescription, 'X knee')

    def test_output_declares_the_character_set_it_uses(self):
        self.raw_image(None, 'utf-8', 'ROE', 'Größe')
        self.run_batch()
        [ds] = self.published()
        self.assertEqual((ds.SpecificCharacterSet, ds.SeriesDescription), ('ISO_IR 192', 'Größe'))

    def test_the_choice_of_an_encoding(self):
        for text, stored, declared, expected in (
                ('Größe', 'utf-8', 'iso8859', 'utf-8'), ('Größe', 'latin-1', 'iso8859', 'iso8859'), ('Größe', 'latin-1', 'utf_8', 'iso8859'),
                ('Größe', 'utf-8', 'utf_8', 'utf_8'), ('Иванов', 'utf-8', 'iso8859_5', 'utf-8'), ('Иванов', 'iso8859_5', 'iso8859_5', 'iso8859_5'),
                ('王', 'gb18030', 'GB18030', 'GB18030'), ('小', 'gb18030', 'GB18030', 'GB18030'), ('小', 'utf-8', 'GB18030', 'utf-8')):
            with self.subTest(text=text, stored=stored, declared=declared):
                encoding = engine.text_encoding(text.encode(stored), declared)
                self.assertEqual(encoding, expected)


if __name__ == '__main__':
    unittest.main()
