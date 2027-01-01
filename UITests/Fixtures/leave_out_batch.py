"""Write an invented batch that needs choices: an unsupported file in 00001, a cut-off file in 00002, a name typed into a label in 00003."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'examples'))
import generate_batch as example
from pydicom.uid import PositronEmissionTomographyImageStorage

batch = Path(sys.argv[1])
for patient, name in (('00001', 'Invented^Ada'), ('00002', 'Invented^Ben'), ('00003', 'Placeholder^Cleo')):
    folder = batch / patient
    folder.mkdir(parents=True)
    ct = example.image(patient, name, 'CT')
    objects = {'ct': ct, 'mr': example.image(patient, name, 'MR'), 'rtstruct': example.structure(patient, name, ct)}
    if patient == '00001':
        pet = example.image(patient, name, 'CT')
        pet.Modality = 'PT'
        pet.SOPClassUID = pet.file_meta.MediaStorageSOPClassUID = PositronEmissionTomographyImageStorage
        pet.SOPInstanceUID = pet.file_meta.MediaStorageSOPInstanceUID = example.uid(patient + '/PT/instance')
        pet.SeriesInstanceUID = example.uid(patient + '/PT/series')
        objects['pet'] = pet
    if patient == '00003':
        ct.SeriesDescription = 'Planning CT Placeholder'
    for label, ds in objects.items():
        ds.PatientID = '7' + patient
        ds.save_as(folder / (label + '.dcm'), enforce_file_format=True)
    if patient == '00002':
        path = folder / 'mr.dcm'
        path.write_bytes(path.read_bytes()[:-4])
