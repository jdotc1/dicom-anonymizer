"""Sidecars tell about their patient: for the labels in the images, for messages, and whether they are in the right folder.

All data is synthetic.
"""
import json
import sys
import unittest

import test_label_names

engine = test_label_names.engine
sys.path.insert(0, str(test_label_names.fixtures.ENGINE.parent))        # the engine imports its sidecar module from there


class SidecarOwnerTests(test_label_names.LabelCase):
    def setUp(self):
        super().setUp()
        self.one = self.image(patient='001', PatientID='ID-1111', PatientName='SMITH^JOHN')
        self.two = self.image(patient='002', PatientID='ID-2222', PatientName='ROE^JANE')

    def sidecar(self, name, *raw, **values):
        path = self.source / name
        path.write_text(raw[0] if raw else json.dumps({'EchoTime': 0.01, **values}))
        return path

    def stopped(self):
        with self.assertRaises(engine.BatchError) as caught:
            self.run_batch(clean_json_sidecars=True)
        self.assertFalse(self.output.exists())
        return str(caught.exception)

    def test_a_name_that_only_the_sidecar_has(self):
        self.image(patient='00003', PatientID='00003', PatientName='00003', SeriesDescription='Vexley 7788991 T1')
        self.sidecar('00003/a.json', PatientName='Vexley_Ottoline', AccessionNumber='7788991')
        self.run_batch(clean_json_sidecars=True, accept_record_numbers=['00003'])
        self.assertEqual(self.published('00003')[0].SeriesDescription, 'X T1')

    def test_a_name_that_only_a_left_out_sidecar_has(self):
        self.image(patient='00003', PatientID='00003', PatientName='00003', SeriesDescription='Vexley T1')
        self.sidecar('00003/a.json', Modality='PT', PatientName='Vexley_Ottoline')
        self.run_batch(clean_json_sidecars=True, accept_record_numbers=['00003'])
        self.assertEqual(self.published('00003')[0].SeriesDescription, 'X T1')
        self.assertEqual(list(self.output.rglob('00003/**/*.json')), [])

    def test_a_sidecar_of_another_patient(self):
        for values in ({'SeriesInstanceUID': self.two.SeriesInstanceUID}, {'StudyInstanceUID': self.two.StudyInstanceUID},
                       {'PatientID': 'ID-2222'}, {'PatientID': 'ID_2222'}, {'PatientID': 'ID-9999'}, {'PatientName': 'Roe_Jane'},
                       {'SeriesInstanceUID': self.two.SeriesInstanceUID, 'PatientID': 'ID-1111'}):
            with self.subTest(values):
                self.sidecar('001/a.json', **{key: str(value) for key, value in values.items()})
                message = self.stopped()
                self.assertIn('belongs to another patient', message)
                for secret in ('2222', '9999', 'Roe', 'Jane', str(self.two.SeriesInstanceUID)):
                    self.assertNotIn(secret, message)

    def test_a_name_that_shares_a_word_with_another_patient(self):
        self.image(patient='00003', PatientID='ID-3333', PatientName='SMITH^JANE')
        self.sidecar('001/a.json', PatientName='Smith_Jane')
        self.assertIn('belongs to another patient', self.stopped())
        self.sidecar('001/a.json', PatientName='Smith_John')
        self.run_batch(clean_json_sidecars=True)

    def test_another_patient_in_another_spelling(self):
        for name in ('Roe_Jane_Marie', 'Roe', 'J. Roe', 'RoeJane', 'Row_Jane', 'Roe_Jayne', 'Smith_Jane', 'Smyth_John', 'Vexley_Ottoline', 'sub-02'):
            with self.subTest(name):
                self.sidecar('001/a.json', PatientName=name)
                message = self.stopped()
                self.assertIn('belongs to another patient', message)
                for word in name.replace('.', '').replace('-', '_').replace(' ', '_').split('_'):
                    self.assertNotRegex(message, rf'\b{word}\b')

    def test_images_that_do_not_name_their_patient(self):
        for number, name in (('00003', '00003'), ('00004', 'Anonymous 4'), ('00005', '')):
            self.image(patient=number, PatientID=number, PatientName=name)
            for found in ('Roe_Jane_Marie', 'Row_Jane', 'JaneRoe'):
                with self.subTest(number=number, name=found):
                    path = self.sidecar(number + '/a.json', PatientName=found)
                    self.assertIn('belongs to another patient', self.stopped())
            path.write_text(json.dumps({'EchoTime': 0.01, 'PatientName': 'Vexley_Ottoline'}))
        self.run_batch(clean_json_sidecars=True, accept_record_numbers=['00003', '00004', '00005'])

    def test_a_birth_name_that_the_images_have(self):
        self.image(patient='00003', PatientID='ID-3333', PatientName='DOE^MARY', PatientBirthName='VEXLEY^MARY')
        self.image(patient='00004', PatientID='ID-4444', PatientName='VEXLEY^MARY^ANN')
        wrong = self.image(patient='00005', PatientID='ID-5555', PatientName='')
        self.assertEqual(wrong.PatientName, '')
        path = self.sidecar('00005/a.json', PatientName='Doe_Mary')
        self.assertIn('belongs to another patient', self.stopped())
        self.sidecar('00005/a.json', PatientName=['Vexley_Mary'])
        self.assertIn('belongs to another patient', self.stopped())
        path.unlink()
        self.sidecar('00003/a.json', PatientName='Vexley_Mary')
        self.run_batch(clean_json_sidecars=True)

    def test_the_exact_name_of_another_patient(self):
        for number, (own, other, name) in enumerate((('SMITH^JOHN', 'SMITH^J', 'Smith_J'), (
                'YAMADA^TARO=\u5c71\u7530^\u592a\u90ce', 'YAMADA^TARO=\u5c71\u7530^\u592a\u6717', 'YAMADA^TARO=\u5c71\u7530^\u592a\u6717')), 3):
            folders = f'0000{number}', f'0001{number}'
            for folder, value in zip(folders, (own, other), strict=True):
                self.image(patient=folder, PatientID='ID-' + 'ABCDE'[number] * (1 + (value == other)), PatientName=value, SpecificCharacterSet='ISO_IR 192')
            path = self.sidecar(folders[0] + '/a.json', PatientName=name)
            self.assertIn('belongs to another patient', self.stopped())
            path.unlink()
            self.sidecar(folders[1] + '/a.json', PatientName=name)
        self.run_batch(clean_json_sidecars=True)

    def test_the_better_match_decides(self):
        self.image(patient='00003', PatientID='ID-3333', PatientName='SMITH^JOHN^ALBERT')
        self.sidecar('001/a.json', PatientName='Smith_John_Albert')
        self.assertIn('belongs to another patient', self.stopped())
        self.sidecar('001/a.json', PatientName='Smith_John')
        self.run_batch(clean_json_sidecars=True)

    def test_a_sidecar_in_its_own_folder(self):
        for number, values in enumerate((
                {}, {'PatientID': 'ID1111', 'PatientName': 'Smith John'}, {'PatientName': 'Smith'}, {'PatientName': 'Dr. J. A. Smith'}, {'PatientName': 'SmithJohn'},
                {'PatientName': 'Anonymous'}, {'PatientName': ''}, {'PatientName': 'Patient 1'}, {'PatientName': '001'}, {'PatientID': '1'}, {'SeriesInstanceUID': '2.25.99'},
                {'SeriesInstanceUID': str(self.one.SeriesInstanceUID), 'PatientID': 'sub-01'})):
            with self.subTest(values):
                self.output = self.root / f'output {number}'
                self.sidecar('001/a.json', **values)
                self.run_batch(clean_json_sidecars=True)
                self.assertEqual(self.events[-1][1]['sidecar_files'], 1)

    def test_messages_hide_names_that_only_a_sidecar_or_its_file_name_has(self):
        for name, raw in (('Vexley_T1.json', '{"PatientName": "Vexley^Ottoline", "EchoTime": "long"}'), ('Vexley_T1.json', '{"EchoTime": "long"}'),
                          ('Vexley_T1.json', '{"EchoTime": Vexley}')):
            path = self.sidecar('001/' + name, raw)
            message = self.stopped()
            self.assertNotIn('Vexley', message)
            self.assertIn('001', message)
            path.unlink()
        self.sidecar('001/IM1.json', '{"EchoTime": Vexley}')
        self.assertEqual(self.stopped(), 'Malformed JSON sidecar. Export it again or move it out of the batch. File: 001/IM1.json.')

    def test_a_sidecar_that_is_only_in_icloud(self):
        self.sidecar('001/.a.json.icloud')
        self.run_batch()                    # without sidecars it does not matter
        self.output = self.root / 'other'
        self.assertIn('only in iCloud', self.stopped())

    def test_numbers_as_converters_write_them(self):
        self.sidecar('001/a.json', '{"SliceTiming": [-0.0025, 0.5], "ImageOrientationPatientDICOM": [1.0000001, 0, 0, 0, 1, 0]}')
        self.run_batch(clean_json_sidecars=True)
        [path] = self.output.rglob('Sidecar_*.json')
        self.assertEqual(json.loads(path.read_text()), {'SliceTiming': [-0.0025, 0.5], 'ImageOrientationPatientDICOM': [1.0000001, 0, 0, 0, 1, 0]})

if __name__ == '__main__':
    unittest.main()
