"""Names, numbers and dates inside labels: the rules of engine/patient_words.py, one table row per example.

Every name, number and date is invented.
"""
import random
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engine'))
import patient_words  # noqa: E402
from patient_words import PatientWords  # noqa: E402
from timeouts import scaled  # noqa: E402

FOLDER = '4711001'
SAME = None                         # the label must stay as it is


def known(name='', number='', staff='HARTWELL^JUNE', dates=('20250914', '19500312')):
    """What the engine learns from the files of one patient folder."""
    found = PatientWords(FOLDER)
    found.learn('name', name)
    found.learn('staff', staff)
    found.learn('id', number)
    for date in dates:
        found.learn('date', date)
    return found


# Patient name, label, expected label.
NAMES = [
    # A name as a word of the label, in any case, with or without accents, in either usual spelling
    ('SMITH^JOHN', 'SMITH JOHN T2 AX', 'X T2 AX'), ('SMITH^JOHN', 'Smiths brain', 'X brain'), ('SMITH^JOHN', 'john T2', 'X T2'),
    ('SMITH^JOHN', 'Smith, John', 'X'), ('SMITH^JOHN', 'JOHN^SMITH', 'X'), ('SMITH^JOHN', 'Smithson T1', SAME),
    ('LEE^AN', 'LEE T2', 'X T2'), ('LEE^AN', 'sleep study', SAME), ('KIM^SOO', 'KIM GTV', 'X GTV'),
    ('MUELLER^JOSE', 'Müller José', 'X'), ('MÜLLER^JOSÉ', 'MULLER JOSE T1', 'X T1'), ('MÜLLER^JOSÉ', 'Mueller T1', 'X T1'),
    ('SØRENSEN^BJØRN', 'Soerensen Bjorn T1', 'X T1'), ('GROẞ^JÜRGEN', 'Juergen T1', 'X T1'), ('ŁUKASZ^ANNA', 'Lukasz T1', 'X T1'),
    ("O'BRIEN^PAT", "O'Brien T1", 'X T1'), ("O'BRIEN^PAT", 'OBRIEN T1', 'X T1'), ("D'ANGELO^ROSA", 'DAngelo T1', 'X T1'),
    ('VAN DER BERG^JAN', 'van der Berg T1', 'X T1'), ('VAN DER BERG^JAN', 'VANDERBERG T1', 'X T1'),
    ('GARCIA LOPEZ^MARIA', 'GTVp Garcia', 'GTVp X'), ('LEE-KIM^SU', 'LeeKim T1', 'X T1'),
    ('SMITH^JANE^^MRS', 'MRS voxel', SAME), ('SMITH^JANE^^MRS', 'Mrs Smith T2', 'Mrs X T2'), ('SMITH JANE MRS', 'MRS voxel', SAME),
    ('SMITH III^JOHN', 'Level III', SAME), ('BABY GIRL^SMITH', 'Baby brain', SAME), ('BABY GIRL^SMITH', 'Baby Smith brain', 'X brain'),
    # Other scripts
    ('ИВАНОВ^ИВАН', 'Иванов Т2', 'X Т2'), ('ИВАНОВ^ИВАН', 'ИвановТ2', 'X'), ('Παπαδόπουλος^Γιώργος', 'ΠΑΠΑΔΟΠΟΥΛΟΣ T1', 'X T1'),
    ('王^伟', '王伟T2', 'XT2'), ('王^伟', '伟 王', 'X'), ('山田^太郎', '山田太郎 T2', 'X T2'), ('YAMADA^TARO=山田^太郎', 'T2 山田', 'T2 X'), ('李^娜', '李娜T2', 'XT2'),
    ('山田^太郎', '前列腺山田T2', 'XT2'), ('SMITH^JOHN', '前列腺SMITH', '前列腺X'), ('박^지훈', '지훈님 T2', 'X T2'),
    ('김^조영', '조영증강 T1', SAME), ('김^조영', '김조영 T1', 'X T1'), ('김^조영', '김 조영 T1', 'X T1'), ('김^영상', '확산영상', SAME),
    ('李^增强', 'T1增强扫描', SAME), ('李^增强', '李增强 T1', 'X T1'), ('이^수민', '이미지 T1', SAME),
    # Chinese text in older files keeps the code that announces it. Without this code it would be written wrongly.
    ('\x1b$)A王^\x1b$)A伟', '\x1b$)A王伟 T2', '\x1b$)AX T2'), ('WANG^A=\x1b$)A王^\x1b$)A伟', '\x1b$)A王伟 T2', '\x1b$)AX T2'),
    ('\x1b$)A王^\x1b$)A伟', '\x1b$)A前列腺 王伟', '\x1b$)A前列腺 X'), ('\x1b$)A王^\x1b$)A伟', '\x1b$)A前列腺 T2', SAME),
    # Initials and other parts of the name, only beside something hidden
    ('SMITH^JOHN', 't2_tse_tra_SMITH_J', 't2_tse_tra_X'), ('SMITH^J', 'SMITH^J T2', 'X T2'), ('SMITH^JOHN', 'J SMITH T2', 'X T2'),
    ('SMITH^JOHN', 'GTV J', SAME), ('LONG^ANNABEL', 'ANNABEL LONG T1 long axis', 'X T1 long axis'), ('LUNG^PETER', 'GTV Lung Peter', 'GTV X'),
    # Written together: with the given name, with initials, in either order, from names of several words
    ('SMITH^JOHN', 'SMITHJOHN T2', 'X T2'), ('SMITH^JOHN', 'JOHNSMITH', 'X'), ('SMITH^JOHN', 'SMITHJ', 'X'), ('SMITH^JOHN', 'JSMITH T1', 'X T1'),
    ('SMITH^JOHN^A', 'JASMITH T1', 'X T1'), ('SMITH JOHN', 'SMITHJOHN T2', 'X T2'), ('LEE^AN', 'LEEA T2', 'X T2'),
    ('SMITH^JOHN PAUL', 'SMITHJOHN', 'X'), ('SMITH^JOHN PAUL', 'SMITHJP', 'X'), ('SMITH^JOHN PAUL', 'JPSMITH', 'X'),
    ('SMITH^JOHN PAUL', 'JohnPaul T1', 'X T1'), ('SMITH^MARY ANN', 'MARYSMITH', 'X'), ('SMITH^MARY ANN', 'MaryAnn', 'X'),
    ('GARCIA LOPEZ^MARIA', 'MGARCIA', 'X'), ('GARCIA LOPEZ^MARIA', 'GARCIAM T1', 'X T1'), ('GARCIA LOPEZ^MARIA', 'MARIALOPEZ', 'X'),
    ('GARCIA LOPEZ^MARIA', 'MGARCIALOPEZ', 'X'), ('DE LA CRUZ^JUAN', 'JCRUZ', 'X'), ('DE LA CRUZ^JUAN', 'JUANCRUZ', 'X'),
    ('DE LA CRUZ^JUAN', 'JDELACRUZ', 'X'), ('RODRIGUEZ PEREZ^JOSE LUIS', 'JOSERODRIGUEZ', 'X'), ('NGUYEN^THI MINH', 'NGUYENMINH', 'X'),
    ('JOHN SMITH', 'JSMITH', 'X'), ('JOHN SMITH', 'SMITHJ', 'X'), ('JOHN A SMITH', 'JASMITH', 'X'), ('JOHN A SMITH', 'SMITHJ T1', 'X T1'),
    # Short family names: whole words only, and not where the letters are a usual abbreviation
    ('LI^NA', 'LINA T2', 'X T2'), ('LI^NA', 'Li Na T2', 'X T2'), ('LI^NA', 'thin T2', SAME), ('LI^NA', 'Li T2', 'X T2'), ('LI^NA', 'GTV_LI', 'GTV_X'),
    ('NG^BO', 'NG T2', SAME), ('NG^BO', 'NG BO T2', 'X T2'), ('HU^MEI', 'HU map', SAME), ('HU^MEI', 'HU MEI map', 'X map'),
    ('WU', 'Wu T2', 'X T2'), ('WU XIA', 'WU boost', 'X boost'), ('SMITH^JO', 'Jo T2', 'X T2'), ('JO SMITH', 'boost Jo', 'boost X'),
    ('ZHANG^YU', 'GTV_Yu', 'GTV_X'), ('ЛИ^ОЛЬГА', 'Ли T2', 'X T2'), ('SMITH^ED', 'Ed boost', SAME), ('DE VRIES^JAN', 'de novo', SAME),
    ('MC KAY^ANN', 'MC dose', SAME),
    # Together with imaging words, settings and digits in one word
    ('Smith^John', 'smithT2 tra', 'X tra'), ('SMITH^JOHN', 'GTVSMITH_1', 'X_1'), ('SMITH^JOHN', 'ctsmithbrain T1', 'X T1'),
    ('SMITH^JOHN', 'SMITHT2', 'X'), ('SMITH^JOHN', 'SMITHT1 tra', 'X tra'), ('SMITH^JOHN', 'GTVSMITHT2', 'X'), ('SMITH^JOHN', 'JSMITHT2', 'X'),
    ('SMITH^JOHN', 'SMITHB1000', 'X'), ('SMITH^JOHN', 'SMITHt2w', 'X'), ('SMITH^JOHN', 'SMITH3D', 'X'), ('SMITH^JOHN', '3DSMITH', 'X'),
    ('SMITH^JOHN', 'SMITHfx1', 'X'), ('SMITH^JOHN', 'SMITHfx', 'X'), ('SMITH^JOHN', 'SMITHv2', 'X'), ('SMITH^JOHN', 'SMITHreplan', 'X'),
    ('SMITH^JOHN', 'SMITHadapt', 'X'), ('SMITH^JOHN', 'SMITHrpt', 'X'), ('SMITH^JOHN', 'SMITH2ABC', 'X'), ('SMITH^JOHN', 'SmithLesion', 'X'),
    ('LEE^AN', 'LeeGTV', 'X'), ('LEE^AN', 'LEET2', 'X'), ('LEE^AN', 'T2LEE', 'X'), ('KIM^SOO', 'KIMT1 tra', 'X tra'), ('LEE^AN', 'GTVLEE', 'X'),
    ('PATEL^ASHA', 'PATELPROSTATE', 'X'),
    ('LOPEZ^MARIA', 'MARIA2', 'X'), ('LOPEZ^MARIA', 'maria2 T2', 'X T2'), ('NGUYEN^MINH', 'MINHT2', 'X'), ('MARTINEZ^EVA', 'MARTINEZ2', 'X'),
    # A label word that only contains the letters of a name
    ('PATEL^ASHA', 'Patella L', SAME), ('CORONA^MARIA', 'T2 coronal', SAME), ('CORONA^MARIA', 'T2 Corona', 'T2 X'), ('STERN^ULF', 'Sternum', SAME),
    ('COSTA^LUIS', 'costal', SAME), ('SPIRA^ANN', 'spiral', SAME), ('PROST^KARL', 'Prosthesis', SAME), ('TRAN^LAN', 'transT2', SAME),
    ('ANA^LUCIA', 'Anal canal', SAME), ('MARKS^LEO', 'Remarks', SAME), ('MARKS^LEO', 'Marksv2', 'X'), ('COVER^JOAN', 'Recover', SAME),
    ('MARIN^EVA', 'MAR in phase', SAME), ('ROSS^AMY', 'cross section', SAME), ('LONG^ANN', 'T1 along axis', SAME),
    # A name that is also an imaging word: only beside another part of the name
    ('DIXON^MARY', 't1_vibe_dixon_tra', SAME), ('DIXON^MARY', 'DIXON MARY T2', 'X T2'), ('LONG^ANN', 'T1 long axis', SAME),
    ('LUNG^PETER', 'Lung_L', SAME), ('HEAD^TOM', 'Head T1', SAME), ('BOLD^KIM', 'ep2d_bold', SAME), ('COLON^ANA', 'CT colon', SAME),
    ('COLON^ANA', 'COLON ANA', 'X'), ('WHITE^BETTY', 'White matter', SAME), ('WHITE^BETTY', 'WHITE BETTY brain', 'X brain'),
    ('TSE^MAN', 't2_tse_tra', SAME), ('TSE^WAI', 'TSE WAI t2_tse_tra', 'X t2_tse_tra'), ('BRAVO^EVA', 'BRAVO EVA T1 BRAVO', 'X T1 BRAVO'),
    ('FOLEY^OSCAR', 'Foley', SAME), ('FOLEY^OSCAR', 'GTV Oscar Foley', 'GTV X'), ('PONS^NURIA', 'Pons', SAME),
    ('MAJOR^ANN', 'Musc Pec Major L', SAME), ('WING^AMY', 'Sphenoid Wing', SAME), ('CISS^ADA', 't2_ciss_3d', SAME), ('PEAK^A', 'Peak Inhale', SAME),
    ('DIXON^M', 't1_mDIXON_tra', SAME), ('HEAD^L', 'Femur_Head_L', SAME), ('HEAD^AMY', 'Head Amy', 'X'), ('EVA^ANN', 'EvaSeries', SAME),
    ('BOARD^A', 'Wing Board', SAME), ('STEP^A', 'Step Shoot', SAME), ('HOT^A', 'Hot spot', SAME), ('DOWN^A', 'Arms Down', SAME),
    # A complete name whose parts are both imaging words
    ('LONG^RAY', 'LONG RAY T2', 'X T2'), ('LONG^RAY', 'RAY LONG T2', 'X T2'), ('LONG^RAY', 'long axis', SAME), ('LONG^RAY', 'LONGRAY', 'X'),
    ('HEAD^NECK', 'Head Neck T1', 'X T1'), ('HEAD NECK', 'Head Neck T1', SAME),
    # A given name and the initial of a family name, also an initial that is written as two letters
    ('GARCIA^SOFIA', 'SOFIAG', 'X'), ('GARCIA^SOFIA', 'sofiag T2', 'X T2'), ('GARCIA^SOFIA', 'GTV_SOFIAG', 'GTV_X'), ('GARCIA^SOFIA', 'GSOFIA', SAME),
    ('DAVIES^DAVID', 'DAVIDD', 'X'), ('WEBER^JOHN', 'JOHNW', 'X'), ('GARCIA LOPEZ^MARIA', 'MARIAL', 'X'), ('STERN^SCAR', 'Scars', SAME),
    ('HÅKONSEN^ÞÓR', 'ÞHåkonsen', 'X'), ('HÅKONSEN^ÞÓR', 'HåkonsenÞ T1', 'X T1'), ('LARSEN^ÆGIR', 'ÆLarsen', 'X'), ('ØSTBY^KARI', 'OEKari', 'X'),
    ('ÞÓRSDÓTTIR^ANNA', 'AnnaÞ', 'X'), ('ÞÓRSDÓTTIR^ANNA', 'AnnaTH T1', 'X T1'),
    # A complete name of usual or two-letter words, in every order, with or without ^
    ('LE^AN^VAN', 'Le Van An', 'X'), ('LE VAN AN', 'Le Van An', 'X'), ('LE VAN AN', 'LEVANAN T2', 'X T2'), ('LE^AN^VAN', 'an_van-le', 'X'),
    ('LE^AN^VAN', 'Le T2', SAME), ('NG^BO', 'BONG', 'X'), ('HEAD NECK', 'NECK HEAD', SAME), ('HEAD^L', 'Femur Head L', SAME),
    # A given name that is a label word, or that spells one with the initial, is not joined to it
    ('PATEL^ART', 'Part 1', SAME), ('PATEL^ART', 'CTV part', SAME), ('TURNER^RAY', 'Couch Tray', SAME), ('OKAFOR^COR', 'T2 Coro', SAME),
    ('OKAFOR^TOM', 'Tomo Plan', SAME), ('TURNER^ANA', 'T1 anat', SAME), ('FISCHER^LEA', 'MLC Leaf', SAME), ('PATEL^DEE', 'Deep Inspiration', SAME),
    ('PATEL^RAM', 'Ramp up', SAME), ('HADDAD^PAT', 'Flight Path', SAME), ('EVANS^SAM', 'Same Day', SAME), ('EVANS^DON', 'Done', SAME),
    ('CHEN^PAN', 'Panc Head', SAME), ('DAVIS^BEN', 'Bend', SAME), ('IBSEN^RAM', 'Pubic Rami', SAME), ('KANG^LIN', 'Link', SAME),
    ('OKAFOR^HAL', 'Halo', SAME), ('TRAN^BEL', 'Belt', SAME), ('DO^MAN', 'Mand', SAME), ('LOPEZ^AVA', 'Vena Cava', SAME), ('OKAFOR^VAL', 'Oval', SAME),
    # A two-letter initial goes only beside something hidden
    ('HÅKONSEN^ÞÓR', 'Håkonsen TH T1', 'X T1'), ('HÅKONSEN^ÞÓR', 'TH T1', SAME),
    # A test object is not a person
    ('DAILY QA', 'Daily QA', SAME), ('MRL QA PHANTOM', 'MRL QA Phantom', SAME), ('MR^LINAC^QA', 'MR Linac QA', SAME),
    # Research names
    ('PROSTATE_MRL^012', 'MRL T2 3D', SAME), ('ACR^PHANTOM', 'ACR T1', SAME), ('TEST^PATIENT', 'test scan', SAME),
]
# Patient ID, label, expected label.
NUMBERS = [
    ('1234567', 'MRN 1234567 T2', 'MRN X T2'), ('1234567', 'MRN1234567 T2', 'MRNX T2'), ('01234567', 'T2 1234567', 'T2 X'),
    ('1234567', 'T2 0001234567', 'T2 X'), ('123456789', 'T2 123-45-6789', 'T2 X'), ('123-45-6789', 'T2 123456789', 'T2 X'),
    ('12345', '12345 T2', 'X T2'), ('12345', 'PT12345', 'PTX'), ('12345', '012345', 'X'), ('MRN 0012345', '12345', 'X'), ('AB123456', '123456', 'X'),
    ('HN-012', 'HN-012 T1', 'X T1'), ('HN-012', 'HN012 T1', 'X T1'), ('HN-012', 'HN12 T1', 'X T1'), ('HN-012', 'HN 12 T1', 'X T1'),
    ('HN-012', 'HN0012', 'X'), ('HN012', 'hn-12', 'X'), ('HN-012', 'HN012T2', 'X'), ('HN-012', 'HN123', SAME), ('HN-012', 'H&N 12', 'X'),
    ('P001', 'P001 T1', 'X T1'), ('P001', 'P1 T1', SAME), ('T001', 'T1 tra', SAME), ('SMITHJ-042', 'SMITHJ T2', 'X T2'),
    ('SMITH_JONES_01', 'Smith T1', 'X T1'),
    ('HN-012', 'PTVHN-012', 'X'), ('HN-012', 'HN-012T2 tra', 'X tra'), ('HN-012', 'T2 HN-012 ax', 'T2 X ax'), ('HN-012', 'T2 HN-012T2', 'T2 X'),
    ('HN-012', 'HN-012_1', 'X_1'), ('HN-012', 'HN 0123', SAME), ('1234567', 'PTV123-4567', 'X'), ('1234567', '123 4567T2 ax', 'X ax'),
    ('1234567', 'T2 123 4567', 'T2 X'),
    # Four digits, and an ID with its issuer
    ('1042', 'Subj 1042 T1', 'Subj X T1'), ('1042', 'ID1042 T2', 'IDX T2'), ('1042', 'T2 01042', 'T2 X'), ('1042', 'TR 1043', SAME),
    ('5025', 'PTV_50_25', SAME), ('5025', 'PTV_50/25', SAME), ('5025', 'PTV 5025', 'PTV X'),
    ('0042', 'Subj 0042', 'Subj X'), ('0042', 'b 42', SAME), ('00123', '00123 T2', 'X T2'), ('A-001', 'A-001 T2', 'X T2'),
    ('HN-012^^^HOSP', 'HN-012 T2', 'X T2'), ('HN-012^^^HOSP', 'HN012', 'X'), ('123-456^^^HOSP', '123-456 T2', 'X T2'),
    # Too short or too usual to point to anyone
    ('1000', 'ep2d b 1000', SAME), ('2000', 'TI 2000', SAME), ('5050', 'PTV_5050', SAME), ('B1000', 'ep2d_b1000', SAME), ('T2W', 'T2W', SAME),
    ('042', 'Subj 042', SAME), ('A12', 'ID A12', SAME), ('00123', 'ID 123', SAME), ('A-001', 'A 1', SAME), ('AB', 'AB T2', SAME),
    # What is left of a number without its zeros is not looked for among other words
    ('00001', 'PTV 1', SAME), ('00001', 'CTV_1', SAME), ('0000001', 'L5-S1', SAME), ('0000001', 'Head 1.0 H31s', SAME), ('SUBJ-00001', 'PTV 1', SAME),
    ('MET-00001', 'Met 1', SAME), ('005040', 'PTV 5040', SAME), ('00001', 'T2 00001', 'T2 X'), ('00001', 'PTV 000001', 'PTV X'),
    ('MET-001', 'Met 1', SAME), ('MET-001', 'Met1', SAME), ('GTV-01', 'GTV1', SAME), ('00000', 'b 00000', SAME),
    # Words of a study group stay
    ('LUNG_SABR_001', 'Lung SABR 50Gy', SAME), ('HNSCC-01-0001', 'HNSCC boost', SAME), ('GBM_004', 'GBM PTV', SAME), ('CIED_007', 'CIED avoid', SAME),
    ('Pelvis_Adapt_02', 'Adapt plan', SAME), ('BRAIN1', 'Brain T1 MPRAGE', SAME), ('DWI_ADC_001', 'ep2d_DWI_ADC_b1000', SAME),
    ('DWI_ADC_001', 'DWI_ADC_001 b1000', 'X b1000'), ('TEST', 'test scan', SAME),
    # The number of the patient folder is published as the patient ID
    (FOLDER, f'Pat {FOLDER}', SAME), (FOLDER, f'Pat{FOLDER}', SAME), (FOLDER, '7654321', 'X'),
]
# Label, expected label. The files hold the dates 14 September 2025 and 12 March 1950.
DATES = [
    # Any complete date with a four-digit year, a named month with such a year, any long number
    ('MR 20250110 T2', 'MR X T2'), ('CT 2025-01-10', 'CT X'), ('10.01.2025 sim', 'X sim'), ('01/10/2025 plan', 'X plan'), ('10-Jan-2025', 'X'),
    ('Jan 10, 2025 CT', 'X CT'), ('January 10th, 2025', 'X'), ('10th January 2025', 'X'), ('10th of January 2025', 'X'), ('Jan 10th 2025', 'X'),
    ('T2 2025-Jan-10', 'T2 X'), ('10JAN2025', 'X'), ('JAN102025', 'X'), ('GTV Jan 2025', 'GTV X'), ('MR20250110', 'MRX'), ('acq 20250110103000', 'acq X'),
    ('14. September 2025', 'X'), ('2025年9月14日 T2', 'X T2'), ('2025年1月', 'X'), ('２０２５／０１／１０ T2', 'X T2'), ('2025년 1월 10일', 'X'),
    ('SCAN 7654321', 'SCAN X'), ('V1.2.10 2.3.1998x', 'V1.2.10 Xx'),
    ('31 12 1998', 'X'), ('1998 12 31 T2', 'X T2'), ('CT 12 31 1998', 'CT X'), ('10. 1. 2025', 'X'), ('2025. 1. 10', 'X'),
    ('1999 December', 'X'), ('1999-Dec', 'X'), ('CT 1999Dec', 'CT X'), ('2025 Jan 10', 'X'), ('Dec of 1999', 'X'),
    # Dates of these files, also with a two-digit year or without one beside a named month
    ('GTV 9/14/25', 'GTV X'), ('PTV_250914', 'PTV_X'), ('MR091425 T2', 'MRX T2'), ('DOB 12.3.50', 'DOB X'), ('GTV 14/09/25', 'GTV X'),
    ('2025 09 14', 'X'), ('14 09 2025', 'X'), ('9 14 2025', 'X'), ('25 09 14', 'X'), ('PTV_91425', 'PTV_X'),
    ('14SEP25', 'X'), ('GTV_14SEP25', 'GTV_X'), ('PTV 14-Sep-25', 'PTV X'), ('14 Sep 25', 'X'), ('14.Sep.25', 'X'), ('Sep 14 25', 'X'), ('SEP1425', 'X'),
    ('Sep 14th', 'X'), ('GTV_Sep14', 'GTV_X'), ('14Sep', 'X'), ('SEP25', 'X'), ('GTV 2025-09', 'GTV X'), ('GTV 09/2025', 'GTV X'), ('PTV_202509', 'PTV_X'),
    ('GTV9/14/25', 'GTVX'), ('GTV9_14_25', 'GTVX'), ('GTV14Sep25', 'GTVX'), ('T2 Sep 14', 'T2 X'), ('GTV14 Sep 25', 'GTVX'), ('MR14 SEP', 'MRX'),
    ('PTV14 SEP 2025', 'PTVX'), ('14 Sep 25a', 'Xa'),
    ('GTVSep14', 'GTVX'), ('PTVSEP-14-25', 'PTVX'), ('14SepPlan', 'XPlan'), ('14_SEPGTV', 'XGTV'), ('SEPGTV 14', SAME), ('14 GTVSep', SAME),
    ('GTV2025Sep', 'GTVX'), ('GTV2025 Sep', 'GTVX'), ('14 SeptT2', 'XT2'), ('2025 SeptemberT2 ax', 'XT2 ax'), ('PTVSEP142025', 'PTVX'), ('ax 9/14 fs', 'ax X fs'),
    # Their day and month as numbers, unless they could be a range, a measure or a count
    ('CT 9/14', 'CT X'), ('CT 14/9 T2', 'CT X T2'), ('Scan 14.9.', 'Scan X'), ('CBCT 9-14', 'CBCT X'), ('GTV_9_14', 'GTV_X'), ('GTV9/14', 'GTVX'),
    ('PTV_0914', 'PTV_X'), ('CT0914', 'CTX'), ('PTV_1409', 'PTV_X'), ('3/12 T2', 'X T2'), ('T2_9/14', 'T2_X'), ('GTV_9/14_1', 'GTV_X_1'),
    ('T2_9_14_1', 'T2_X_1'), ('PTV9-14', 'PTVX'), ('MR09-14', 'MRX'), ('T2_14.9.', 'T2_X'),
    ('fx 9/14', SAME), ('Fx9/14', SAME), ('part 9/14', SAME), ('9/14 mm', SAME), ('9-14mm', SAME), ('14.9 mm', SAME), ('v14.9', SAME), ('9 14', SAME),
    ('9/14/3', SAME), ('5/9/14', SAME), ('T9-14', SAME), ('BO1;SP9-14', SAME), ('levels 3-12', SAME), ('9/14.5', SAME), ('9/15', SAME),
    ('PTV_0915', SAME),
    # Not dates, or not of these files
    ('b 9 14 27', SAME), ('Sep 15', SAME), ('TE 10 20 300', SAME), ('ep2d_diff_b50_400_800', SAME), ('T2 2025', SAME), ('3.5.2100 vol', SAME),
    ('5 1 1990 ms', SAME), ('31 2 1998', SAME), ('b2000 MAR', SAME), ('marker 12 2010', SAME), ('PTV_7000_6300', SAME), ('IEC 60601-2-33:2010', SAME), ('*ep_b1000#12', SAME),
    ('tfl3d1_16ns', SAME), ('MAR off', SAME), ('may contrast', SAME),
    # A month joined to a word, where case or an ordinal shows where it starts
    ('SimMarch2019', 'SimX'), ('CTMar2019', 'CTX'), ('PlanMarch14,2019', 'PlanX'), ('14thMarch2019', 'X'), ('1stmay2019', 'X'), ('14thMarch2025', 'X'),
    ('14thSep', 'X'), ('CTMAR2025', 'CTMAR2025'), ('CTSEP2025', 'CTX'), ('CTMAR2019', SAME), ('simmarch2019', SAME),
    # Metal artifact reduction and words that only contain a month
    ('Summary 2000', SAME), ('T2 Smart2019', SAME), ('iMAR 2019', SAME), ('T2iMAR2019', SAME), ('O-MAR 2019', SAME), ('O-MAR2019', SAME),
    ('Smart MAR 2019', SAME), ('SmartMAR2019', SAME), ('SEMAR 2019', SAME), ('DoseJunction 2019', SAME),
    # A day and a year after it make a date of it again
    ('Smart Mar 14, 2019', 'Smart X'), ('O Mar 14 2019', 'O X'), ('O-Mar14,2019', 'O-X'), ('o mar 3, 2019', 'o X'), ('Smart Mar 14th 2019', 'Smart X'),
    ('O-MAR 14 2019', 'O-X'), ('SimMAR 14, 2019', 'SimX'),
    ('SimMARCH2019', 'SimX'),
]
# Name of a physician or operator, label, expected label.
STAFF = [
    ('HARTWELL^JUNE', 'GTV_Hartwell', 'GTV_X'), ('HARTWELL^JUNE', 'GTV_JHartwell', 'GTV_X'), ('HARTWELL^JUNE', 'GTV_JHARTWELL', 'GTV_X'),
    ('HARTWELL^JUNE', 'GTVHARTWELL', 'X'), ('HARTWELL^JUNE', 'GTV_JH', SAME), ('HARTWELL^JUNE', 'June T1', SAME), ('LEE^AN', 'LEE T1', SAME),
    ('MINOR^TED', 'PecMinor_R', SAME), ('MARTIN^RAY', 'X-ray', SAME),
    # A family name written as two words
    ("O'NEIL^PAT", "O'Neil QA", 'X QA'), ("O'NEIL^PAT", 'ONEIL', 'X'), ("O'NEIL PAT", 'ONeil QA', 'X QA'), ('DE LUCA^PAT', 'De Luca QA', 'X QA'),
    ('DE LUCA^PAT', 'DELUCA', 'X'), ('DE LUCA', 'De Luca', 'X'), ('MC KAY^ANN', 'MCKAY', 'X'), ('DE LUCA^PAT', 'Luca', SAME), ('LE AN^PAT', 'LEAN', SAME),
    ('RAD ONC^', 'RADONC', SAME), ('CT SIM^', 'CTSIM', SAME), ('PET CT^', 'PETCT', SAME), ('GE MEDICAL^', 'GE Medical', SAME),
    # Departments and scanners stand in these fields too
    ('THERAPY^RADIATION', 'Radiation Therapy CT', SAME), ('RADIATION^ONCOLOGY', 'Radiation Oncology Pelvis', SAME), ('PRISMA', 'Prisma brain', SAME),
    ('RADIOTHERAPY^DEPARTMENT', 'Radiotherapy planning', SAME),
]


class PatientWordsTests(unittest.TestCase):
    def check(self, found, label, expected, *context):
        hidden = found.hide(label)
        with self.subTest(label=label, context=context):
            self.assertEqual(hidden, label if expected is SAME else expected)
            self.assertEqual(found.hide(hidden), hidden, 'hiding the result again must change nothing')

    def test_names(self):
        for name, label, expected in NAMES:
            self.check(known(name), label, expected, name)

    def test_numbers(self):
        for number, label, expected in NUMBERS:
            self.check(known(number=number), label, expected, number)

    def test_number_beside_a_name(self):
        self.check(known('SMITH^JOHN', '1042'), 'Smith 1042 T1', 'X T1')
        self.check(known('SMITH^JOHN', '0042'), 'Smith 42 T1', 'X T1')
        self.check(known('DWI_ADC^001', 'DWI_ADC_001'), 'ep2d_DWI_ADC_b1000', SAME)

    def test_numbers_of_orders_and_visits(self):
        found = known()
        found.learn('numbers', 'A-0055512')
        self.check(found, 'Acc 55512', 'Acc X')
        self.check(found, 'Acc 5512', SAME)

    def test_dates(self):
        for label, expected in DATES:
            self.check(known(), label, expected)

    def test_a_setting_beside_a_date_stays(self):
        found = known(dates=('20250702', '20250303'))
        for label, expected in [('T2 Jul 2', 'T2 X'), ('T2 Jul 25', 'T2 X'), ('T2_JUL_2025', 'T2_X'), ('T2 2 Jul 25', 'T2 X'), ('MAR 3D', SAME),
                                ('MAR 3', 'X'), ('MAR 3T', SAME), ('T3 3/3/25', 'T3 X')]:
            self.check(found, label, expected)

    def test_unusual_dates(self):
        found = known(dates=('2025.09.14', ' 2025-09-14', '20250914103000.000+0100', '', 'unknown', '20251399', '20270102-20270103'))
        self.assertEqual(found.dates, {('2025', '09', '14'), ('2027', '01', '02'), ('2027', '01', '03')})

    def test_dates_that_look_like_other_numbers(self):
        found = known(dates=('19000101', '19700101', '20050403'))
        for label, expected in [('seg 0 1 1', SAME), ('Recon 1.1.0', SAME), ('fx 1/1', SAME), ('Plan 1/1', SAME), ('MR0101', SAME), ('DOB 01.01.00', 'DOB X'),
                                ('DOB 1.1.70', 'DOB X'), ('700101', 'X'), ('DOB 1.1.1970', 'DOB X'), ('C3-4-5', SAME), ('Ribs 3,4,5', SAME),
                                ('v3.4.5', SAME), ('L3-4-05', 'LX'), ('CT 4/3/05', 'CT X'), ('Apr 05', 'X'), ('Apr 5', SAME)]:
            self.check(found, label, expected)

    def test_staff(self):
        for name, label, expected in STAFF:
            self.check(known(staff=name), label, expected, name)

    def test_scanner_names_in_the_fields_for_staff(self):
        found = known(staff='ROOMSEVEN')
        self.check(found, 'RoomSeven brain', 'X brain')
        found.learn('equipment', 'RoomSeven')
        self.check(found, 'RoomSeven brain', SAME)

    def test_words_learned_later_count(self):
        found = known()
        self.check(found, 'Smith T1', SAME)
        found.learn('name', 'SMITH^JOHN')
        self.check(found, 'Smith T1', 'X T1')

    def test_imaging_words_alone_are_never_hidden(self):
        found = known('SMITH^JOHN', 'HN-012')
        for word in patient_words.IMAGING_WORDS:
            self.assertEqual(found.hide(word), word)

    def test_structure_names_stay_different(self):
        found = known()
        names = ['GTV 2025-09-21', 'GTV 2025-09-14', 'gtv x', 'GTV X_3', 'PTV 2025-09-14', 'Bladder']
        for name in names:
            found.learn('structure', name)
        self.assertEqual({name: found.structure(name) for name in names},
                         {'GTV 2025-09-14': 'GTV X_2', 'GTV 2025-09-21': 'GTV X_4', 'gtv x': 'gtv x', 'GTV X_3': 'GTV X_3',
                          'PTV 2025-09-14': 'PTV X', 'Bladder': 'Bladder'})
        for name in names:
            self.assertEqual(found.hide(found.structure(name)), found.structure(name))
        self.assertEqual(found.structure('CTV 2025-09-14'), 'CTV X')            # not announced: the clean form

    def test_structure_names_with_the_code_for_chinese_text_stay_different(self):
        found = known(dates=('20250914',))
        names = ['\x1b$)A靶区 14.9.25', '\x1b$)A靶区 2025-09-14']
        for name in names:
            found.learn('structure', name)
        self.assertEqual([found.structure(name) for name in names], ['\x1b$)A靶区 X', '\x1b$)A靶区 X_2'])

    def test_a_long_structure_name_stays_within_its_limit(self):
        found = known('LI^AN')
        names = ['Li ' + 'a' * 61, 'LI ' + 'a' * 61]
        for name in names:
            found.learn('structure', name)
        clean = [found.structure(name) for name in names]
        self.assertEqual(len(set(clean)), 2)
        self.assertLessEqual(max(map(len, clean)), 64)

    def test_shortened_structure_names_come_to_an_end(self):
        found = known('SMITH^JOHN')                             # every cut of the long word leaves the name and usual endings
        names = [word + ' smith' + 's' * 55 + 'q' for word in ('Smith', 'SMITH')]
        for name in names:
            found.learn('structure', name)
        clean = []
        run = threading.Thread(target=lambda: clean.extend(found.structure(name) for name in names), daemon=True)
        run.start()
        run.join(scaled(5))                                     # a loop without an end fails here and does not hang
        self.assertFalse(run.is_alive())
        self.assertEqual(len(set(clean)), 2)
        for name in clean:
            self.assertLessEqual(len(name), 64)
            self.assertEqual(found.hide(name), name)

    def test_a_value_that_is_far_too_long_does_not_stall_a_run(self):
        found = known('SMITH^JOHN', '1042')
        for label in ('9' * 20000, '1 ' * 5000, 'ct' * 5000, 'SMITH' * 2000, 'T2_SMITH_' * 1000, 'Sep 14 ' * 1000):
            start = time.monotonic()
            found.hide(label)
            self.assertLess(time.monotonic() - start, scaled(5), label[:20])

    def test_random_labels_never_grow_and_are_clean_after_one_pass(self):
        dice = random.Random(20261230)
        found = known('GARCIA LOPEZ^MARIA=山田^太郎', 'HN-0123456')
        parts = ['Garcia', 'LOPEZ', 'M', 'maria', '山田', '太郎', 'HN', '0123456', '123', '14', 'Sep', '9', '25', '2025', '20250914', '0914', 'T2', 'GTV', 'v2',
                 'X', 'th', 'of', 'é', 'e\u0301', '_', ' ', '-', '^', '/', '.', ',', '', '']
        for _ in range(3000):
            label = ''.join(dice.choice(parts) for _ in range(dice.randrange(1, 9)))
            hidden = found.hide(label)
            self.assertLessEqual(len(hidden), len(label), label)
            self.assertEqual(found.hide(hidden), hidden, label)


class NameMatchTests(unittest.TestCase):
    def test_spellings_of_one_name(self):
        for first, second in (('SMITH^JOHN', 'john smith'), ('SMITH^JOHN', 'Smith_J'), ('SMITH^JOHN^A', 'Smith, John'), ('SMITH^JOHN', 'JohnSmith'),
                              ('VAN DER BERG^JAN', 'Vanderberg_Jan'), ("O'NEIL^SEAN", 'ONeil_Sean'), ('M\u00dcLLER^EVA', 'Mueller Eva'),
                              ('MU\u0308LLER^EVA', 'Muller Eva'), ('YAMADA^TARO=\u5c71\u7530^\u592a\u90ce', '\u5c71\u7530\u592a\u90ce'), ('HN012', 'hn12'),
                              ('J^S', 'J.S.'), ('X', 'x'), ('SMITH^JOHN^ALBERT', 'JohnAlbertSmith'), ('VAN DER BERG^JAN', 'JanVanDerBerg'),
                              ('SUB-01', 'sub01'), ('HN-007', 'HN007'), ('HN-012', 'HN12'), ('SMITH^JOHN', 'Smith_John_Albert_B'),
                              ('YAMADA^HANA=\u5c71\u7530^\u306f\u306a', '\u5c71\u7530\u306f\u306a')):
            with self.subTest(second):
                self.assertIsNotNone(patient_words.name_match(first, second))
                self.assertEqual(patient_words.name_match(first, second), patient_words.name_match(second, first))

    def test_two_persons(self):
        for first, second in (('SMITH^JOHN', 'Smith_Jane'), ('SMITH^JOHN^A', 'Smith_John_B'), ('SMITH^JOHN', 'J S'), ('SMITH^JOHN^^^JR', 'Smith_John_Sr'),
                              ('SMITH^JOHN', 'Smyth_John'), ('', 'Smith'), ('HN012', 'HN013'),
                              ('SMITH^JOHN^R', 'Roe_John'), ('SMITH^JOHN', 'Roe_John_S'), ('SMITH^JOHN^M', 'Smith_Mary'), ('SMITH^JOHN^R', 'Roe_John_S'),
                              ('YAMADA^TARO=\u5c71\u7530^\u592a\u90ce', 'YAMADA^TARO=\u5c71\u7530^\u592a\u6717')):
            with self.subTest(second):
                self.assertIsNone(patient_words.name_match(first, second))

    def test_a_name_of_nothing_but_marks(self):
        self.assertEqual(known('Doe \u0301').hide('T1 DOE'), 'T1 X')
        self.assertTrue(patient_words.says_nobody('\u0301'))

    def test_long_names_take_no_time(self):
        start = time.monotonic()
        patient_words.name_match('A B ' * 5000, 'AB ' * 5000)
        patient_words.names_alike('A B ' * 5000, 'AB ' * 5000)
        patient_words.name_match('A^B=' * 500000, 'SMITH^JOHN')
        self.assertLess(time.monotonic() - start, scaled(2))


if __name__ == '__main__':
    unittest.main()
