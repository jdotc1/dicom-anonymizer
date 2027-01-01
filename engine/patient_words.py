"""Finds one patient's names, numbers and dates inside the labels of that patient's files.

Labels that people type, such as series descriptions and structure names, are kept. This module replaces the parts
that would identify the patient by X. It knows nothing about DICOM: engine.py tells a PatientWords object which names,
numbers and dates the files of one patient folder hold, and asks it for the clean form of each label.
docs/DATA-HANDLING.md states the rules and their limits for readers.
"""
import difflib
import re
import unicodedata
from collections import Counter
from itertools import permutations

HIDDEN = 'X'
LONGEST = 64                                              # characters of a DICOM long string (LO), such as ROIName

# Words of imaging labels. They never point to a person by themselves, although some are also names (Long, White,
# Dixon): an X where every reader expects a standard word would give the name away. A name that is on this list is
# hidden only beside another part of the same name, so a word belongs here only if labels really use it.
IMAGING_WORDS = frozenset('''
abdomen abdominal abd acetabulum acoustic adrenal airway amygdala anal ankle anus aorta aortic apex apical appendix arch areola arm arms artery
arytenoid atrium axilla axillary azygos back base belly bile bladder blood body bone bones bowel brachial brain brains brainstem breast breasts
bronchus buccal bulb calcaneus callosum canal capsule cardiac carina carotid cartilage cartlg cauda caudate cavernosum cavity cecum celiac
cerebellum cerebral cerebrum cerv cervical cervix chest chiasm clavicle coccyx cochlea colon common condyloid constrictor constrict cord core
cornea coronary coronoid corpus cortex costal cranial cranium cribriform cricoid cricopharyngeus crura dens diaphragm digastric disc dome duct
duodenum ear ears edema elbow equina esophagus ethmoid ext externa external eye eyes face facial fallopian falx feet femoral femur fibula finger
fluid foot foramen fornix fossa frontal gallbladder genitals gland glands glnd glottis great groin hand head heart hemisphere hilum hip hippocampus
humeral humerus hyoid hypothalamus ileum iliac iliacus ilium incus inguinal insula intercostal interna internal ischium jaw jejunum joint
jugular kidney kidneys knee lacrimal lad larynx leg lens lenses lig limb lingual lip lips liver lobar lobe lul lll rul rml rll lumbar lung lungs
lymph malleus mammary mandible manubrium marrow masseter mastoid maxilla maxillary mediastinum medulla mesenteric midline mitral mouth mucosa musc
muscle nasal nasopharynx neck nerve neurovascular nipple node nodes nose nrv obturator occipital optic oral orbit orbits organ oropharynx ovaries
ovary palate palatine pallidum palmar pancreas paraaortic parametrium parasternal parathyroid paratracheal parietal parotid parotids patella
patellar pec pectoral pel pelvic pelvis penile penis pericardium perineum peripheral peritoneum pharynx pineal pituitary planar platysma plex plexus
pons pontine portal prostate psoas pterygoid pubic pubis pulmonary pulmonic putamen radius rectal rectum renal retina retropharyngeal rib ribs root
sac sacral sacrum scalp scapula scrotum sella sellar seminal septum shaft shoulder sigmoid sinus skin skull sphenoid sphincter spinal spine spleen
spongiosum stapes stem sternal sternum stomach subclavian submand submandibular suprasellar supraclav supraclavicular symphysis tail talus temporal
tendon tentorium testes testis thalamus thecal thigh thor thoracic thorax thymus thyroid tibia tissue toe tongue tonsil trachea tricuspid trigone
tumor tumors tumour tumours ulna uncinate ureter urethra uterus vagina vaginal valve vein vena venacava ventricle ventricular vertebra vertebral ves
vessel vessels vocal vomer vulva wall wing wrist xiphoid zygomatic
left right upper lower anterior posterior superior inferior lateral medial median proximal prox distal dist central bilateral ant post sup inf lat
med ascending descending major minor main dominant transition long short small large full half high low top mid middle bottom end inner outer
interior thick thin fast slow quick single dual double triple multi whole mixed total sum tot max min mean avg ave average averaged relative std dev
new old all one two three four five six ten first second third final side front rear area region zone point points line lines level edge surface
surf iii vii viii xii via viia position range
free breath breathing hold dibh gated gating resp navigator nav motion moco corrected static dynamic dyn rest perfusion perf ktrans diffusion diff tensor
contrast native pre early late delayed inhale exhale peak supine prone decub down arterial venous phase phases cine flow flight tof bold swan swi
dwi dti rsi adc flair stir tirm star tse fse frfse gre epi ssfp vibe vibrant dixon haste trufi fiesta ciss dess medic spgr fspgr spair mprage psir
space cube propeller blade radial spiral helical volumetric zoom focus loc seq prep start probe setup water fat sat silicon silicone iron map maps
mapping trace tracew bval field fields sense mrs spectro spectroscopy voxel proton photon electron neutron ffe tfe tfi tfl bffe btfe wats proset grappa
caipi grasp asl pasl pcasl fmri evaseries mrcp angio cbf cbv mtt ttp ven pace mag pha black white gray grey bright dark hot spot matter matrix mosaic image
images imaging series scan scout scouts topogram localizer localiser locator survey view monitoring tracking calibration cal shim
phantom acr trial study protocol test research reference report design subject subj patient volunteer control healthy normal case group visit week
day month year date time baseline screening follow followup treatment therapy preop postop surgical anonymous anonymized anonymised anon unknown
none name dob mrn demo sample training validation verification daily weekly monthly quality service system admin administrator operator user
technologist physics radiology baby infant child adult neonate pediatric paediatric fetal fetus male female boy girl twin
siemens philips general electric toshiba canon hitachi elekta varian fujifilm bravo lava bliss twist disco tricks ideal merge cosmic drive thrive
vista wave flex care resolve warp smart asset promo flash echo spin turbo ultra prost auto limbus
gross clinical planning target volume vol margin boost dose beam arc arcs plan plans replan adapt adaptive online offline composite optimization
opti opt eval match contour structure strct compression ring shell avoid helper limiting cancer lesion mass nodule necrosis hematoma cyst scar
metastasis met mets primary recurrence recurrent residual nodal seroma lumpectomy bed graft flap implant pacemaker lead leads device rod rods screw
screws plate cage prosthesis prosthetic denture fillings hardware expander drain cone coil coils block shield frame grid seed seeds needle
applicator tandem cylinder cuff ostomy gold fiducial fiducials balloon spacer hydrogel foley catheter stool gas stent clip clips port wire wires
marker markers beacon tattoo couch board table headrest cradle sponge vac bolus wax mask bite air gel gap bag wedge step shoot copy temp
origin isocenter shape rigid deformed propagated registered subtracted subtraction curved virtual ctv gtv igtv itv ptv prv oar oars dil iso isodose
seg res ref reg sub tangent rad ray sharp smooth soft hard standard filter filtered kernel window recon reconstruction reformat
reformatted slice slices slab stack mip minip mpr artifact artefact metal mar reduction saline gadolinium iodine barium energy source spectral mono
stage cor sag tra trans axial coronal sagittal transverse oblique axis plane along
mri cta mra mrv pet sim cbct mvct rtss igrt sbrt sabr srs srt hdr imrt vmat mlc fff linac mrl mrlinac mridian unity viewray meridian hnscc nsclc
sclc gbm hcc rcc crc dcis cied rads
van von der den del della dos las los bin ibn ter jnr snr miss prof phd art monaco the and with without for from not non off
'''.split())
# The longest word or setting that is looked for in a word written together. Without a limit, a very long value takes minutes.
_LONGEST_PIECE = 24
_FAR_EASTERN_WORDS = frozenset('增强 增強 平扫 平掃 扫描 掃描 造影 重建 定位 动态 延迟 灌注 弥散 强化 冠状 矢状 強調 撮影 拡散 증강 조영 영상 촬영 확산 관류 강조'.split())
# Department, role and scanner names that stand in the fields for staff. Not imaging words, because a patient can
# have such a name (Vida, Artist): they are ignored only there.
NOT_STAFF = frozenset('''
radiation oncology radiotherapy therapy therapist department clinic hospital center centre university institute health medicine medical
surgery emergency imaging dosimetry dosimetrist physicist physician doctor nurse resident fellow attending consultant technician staff
unassigned locum outpatient inpatient external internal neurology urology cardiology orthopedics gynecology pediatrics
prisma skyra aera avanto verio espree symphony lumina altea amira magnetom somatom biograph definition confidence naeotom vida sola trio
ingenia achieva intera ambition elition brilliance ingenuity iqon signa premier architect artist voyager pioneer discovery optima
revolution lightspeed titan vantage orian galan aquilion truebeam halcyon ethos versa synergy versahd cyberknife tomotherapy radixact
'''.split())
# First words of a family name that is written as two: De Luca, O'Neil, Mc Kay.
_PREFIXES = frozenset('o d de di da du la le mc mac st el al'.split())
# Two-letter words that labels use. Any other two letters are hidden if they are a name of the patient (Li, Wu, Jo).
_ABBREVIATIONS = frozenset('''
ac al am an ap as at ax bb be bh bl bo bp br bs bw bx by ca cc ch cl cm cn co cp cr ct cv cw cx cz da de di do dr ds du dw dx ec ed ee eg el em
en ep er es et eu ex fa fb fh fl fm fn fo fs ft fu fx ga gd ge gi go gr gu gy ha hd he hf hi hn ho hr ht hu hz ia ib ic id ie ii il im in ip ir
is it iv ix jr kv la lc ld le lg ll ln lo lp lr ls lt lv ma mb mc md me mf mi ml mm mo mr ms mt mv my na nc nd ng nm no np nr ns nt oa ob od of ok
ol om on op or os ot pa pb pc pd pe ph pi pl pm po pp pr ps pt pv px pz qa qc ra rc rd re rf rh ri rl rm ro rp rr rt rv rx sa sb sc sd se sf sg
sh si sk sl sm sn so sp sq sr ss st sv sw sx ta tb tc td te tf tg th ti tl tm to tp tr ts tv tx tz ua uk ul um un up us ut uv va vb vc vd ve vi
vs vt wb wi wk wl wm wo ws wt ww xa xi xl xr yr zz
'''.split())
_LONGEST_NAME = 400                                       # characters of a name that are compared; DICOM allows 194
_TITLES = frozenset('dr mr mrs ms miss prof'.split())
# What stands in place of a name.
_NOBODY = frozenset('anonymous anonymized anonymised anonymus anonym anon unknown unnamed none patient name no removed deidentified de identified'.split())
# What may be written together with a name in one word, besides imaging words: a setting, or an ending or title.
_AFFIXES = frozenset({'s', 'ct', 'mr', 'rt', 'lt', 'ax', 'dr', 'ms', 'fx', 'rpt'})
# A number with a letter or two before it or a unit after it, such as T2, b1000, 3D, 120kV, fx3 or v2.
_UNIT = 'mm|cm|ms|sec|min|gy|cgy|kv|kvp|mv|mev|deg|hz|khz|mhz'
_SETTING = re.compile(rf'[^\W\d_]{{0,2}}[0-9]+(?:[^\W\d_]|{_UNIT}|iso|wi|fs)?')
# Those that can be nothing else. MARIA2 is not MAR and IA2.
_SURE_SETTING = re.compile(rf'(?:b|v|p|t|x|fx|te|tr|ti|fa)?[0-9]{{1,5}}(?:d|t|w|x|p|s|{_UNIT}|iso|wi|fs)?')
# The settings that a patient ID could be mistaken for. Other IDs of letters and digits point to one patient.
_USUAL_SETTING = re.compile(r'b[0-9]{1,4}|(?:te|tr|ti|fa)[0-9]{1,5}|t[12][a-z]{0,4}|[234]d[a-z0-9]{0,4}'
                            r'|[0-9]{1,5}(?:mm|cm|ms|s|sec|min|gy|cgy|kv|kvp|mv|mev|deg|hz|khz|mhz|t|d|x|p|iso)')
_WORD = re.compile(r'[^\W_]+')
_PART = re.compile(r'[^\W\d_]+|[0-9]+')
_CAMEL = re.compile(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')
_TWO_LETTERS = frozenset('æÆœŒþÞøØäÄöÖüÜåÅ')
_ORDINALS = ('st', 'nd', 'rd', 'th')
# Words of labels that a given name and one letter spell: Tom and O, Pan and C. Such a join is not looked for.
_SPELT_BY_JOINING = frozenset('''
alif anat bell belt bend bili coron deep done even halo heel land lane leaf leak lean leap link live loud main mand many panc path rami ramp
rein sama same samp show soon tank tome tomo
'''.split())
_SHORT_GAP = re.compile(r'[\W_]{0,3}')
_JOINERS = " ^,_-./'’"

_MONTHS = {name: str(month) for month, names in enumerate((
    'jan january', 'feb february', 'mar march', 'apr april', 'may', 'jun june', 'jul july', 'aug august', 'sep sept september',
    'oct october', 'nov november', 'dec december'), 1) for name in names.split()}
_LONGEST_FIRST = sorted(_MONTHS, key=len, reverse=True)
_DAY, _MONTH, _YEAR = '(?:0?[1-9]|[12][0-9]|3[01])', '(?:0?[1-9]|1[0-2])', '(?:19|20)[0-9]{2}'
_NTH = _DAY + '(?:st|nd|rd|th)?'
_BEFORE_NAME = rf'(?:(?!(?<=t)[12][ _]){_NTH}(?: of)?[-_./ ]{{0,2}})?'             # the 2 of "T2 Jul 2026" is not a day
# A month starts where no letter stands before, or where case or an ordinal sets it off: SimMarch, CTMar, 14thMarch. O-MAR,
# Smart MAR, iMar and MAR in capitals behind small letters name the reduction of metal artifacts, unless a day and a year
# follow: then it is a date.
_NO_DATE_FOLLOWS = rf'(?![a-zA-Z]|[-_./ ]{{0,2}}{_NTH}[-_., ]{{0,2}}{_YEAR})'
_NAMED = (rf'(?!(?:(?<=(?<![a-z])o[-_ ])|(?<=smart)|(?<=smart[-_ ]))mar{_NO_DATE_FOLLOWS})'
          r'(?:(?<![a-z])|(?<=[0-9]st|[0-9]nd|[0-9]rd|[0-9]th)|(?-i:(?<=[A-Z])(?=[A-Z][a-z])'
          rf'|(?<=[a-z])(?=[A-Z])(?!(?:MAR|(?<=i)Mar){_NO_DATE_FOLLOWS})))'
          '(?:' + '|'.join(_LONGEST_FIRST) + ')')
_DD, _MM = '(?:0[1-9]|[12][0-9]|3[01])', '(?:0[1-9]|1[0-2])'
# Any complete date with a four-digit year, a named month with such a year, and any number of seven or more digits.
_FULL_DATE = re.compile(
    rf'[0-9]{{7,}}|(?<![0-9])(?:{_YEAR}(?P<a>[-_./]) ?{_MONTH}(?P=a) ?{_DAY}'
    rf'|{_DAY}(?P<b>[-_./]) ?{_MONTH}(?P=b) ?{_YEAR}|{_MONTH}(?P<c>[-_./]) ?{_DAY}(?P=c) ?{_YEAR}'
    rf'|{_YEAR} {_MM} {_DD}|{_DD} {_MM} {_YEAR}|{_MM} {_DD} {_YEAR}'
    rf'|{_YEAR}[-_./ ]?{_NAMED}[-_./ ]?{_NTH}|{_BEFORE_NAME}{_NAMED}(?: of |[-_., ]{{0,2}}){_YEAR}'
    rf'|(?<![a-z]){_YEAR}[-_./ ]?{_NAMED}(?![a-z])'                                    # not the b2000 of "b2000 MAR"
    rf'|{_NAMED}[-_./ ]{{0,2}}{_NTH}[-_., ]{{0,2}}{_YEAR}'
    rf'|{_YEAR} ?[年년] ?{_MONTH}(?: ?[月월](?: ?{_DAY} ?[日일]?)?)?)(?![0-9])', re.IGNORECASE)
_DATE = re.compile(r'(?<![0-9])([0-9]{4})[-./]?(0[1-9]|1[0-2])[-./]?(0[1-9]|[12][0-9]|3[01])')
# What stands before or after two numbers that are not day and month: fx 3/5, 2/3/5 and 3/5 mm.
_COUNTED = re.compile(r'(?:(?:fx|(?<![a-z])(?:fr|frac|fraction|fractions|part|no|nr)|#)[\W_]*|[0-9][-./])$', re.IGNORECASE)
_MEASURED = re.compile(rf'[-./]?[0-9]|/| ?(?:{_UNIT}|t)(?![a-z0-9])', re.IGNORECASE)
# A letter or two before a range of levels or coil elements: T9-14, SP2-14. Not the MR of MR9-14.
_LEVEL = re.compile(r'(?<![a-z])(?!ct|mr|pt|rt)[a-z]{1,2}$', re.IGNORECASE)
# An age above 89 years. 90Y alone is also the isotope.
_OLD = '0?(?:9[0-9]|1[0-2][0-9])'
_AGE_WITH_UNIT = re.compile(rf'(?<![0-9.])(?P<age>{_OLD}(?=[-_ ]?(?:y[-_ /.]?o|yrs?|years?)(?![a-z]))|(?!0?90){_OLD}(?= ?y(?![a-z0-9])))', re.IGNORECASE)
_AGE_NAMED = re.compile(rf'(?<![a-z])age[d]?[-_ :=]{{0,2}}(?P<age>{_OLD})(?![0-9.])', re.IGNORECASE)
# What pydicom leaves of the codes that announce Chinese text in older files.
_ESCAPE = re.compile(r'\x1b[ -/]*[0-~]')
# Full-width digits and signs, as Japanese and Chinese keyboards type them.
_HALF_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}

# Letters that Unicode does not decompose but exporters commonly transliterate.
_TRANSLITERATE = str.maketrans({'ø': 'o', 'Ø': 'O', 'æ': 'ae', 'Æ': 'AE', 'œ': 'oe', 'Œ': 'OE', 'ł': 'l', 'Ł': 'L',
                                'đ': 'd', 'Đ': 'D', 'ð': 'd', 'Ð': 'D', 'þ': 'th', 'Þ': 'TH', 'ı': 'i'})
# The other usual spelling of accented letters: Müller as Mueller, Håkon as Haakon.
SPELL_OUT = str.maketrans({'ä': 'ae', 'Ä': 'AE', 'ö': 'oe', 'Ö': 'OE', 'ø': 'oe', 'Ø': 'OE', 'ü': 'ue', 'Ü': 'UE',
                           'å': 'aa', 'Å': 'AA'})


def fold(text):
    """Comparable form of a name: composed or decomposed, with or without accents, in any case."""
    text = unicodedata.normalize('NFKD', str(text).translate(_TRANSLITERATE))
    return ''.join(char for char in text if not unicodedata.combining(char)).casefold()


def words(text):
    """The spans of the runs of letters and digits in a composed (NFC) text, with their vowel signs and other marks."""
    if not text.isascii():
        text = ''.join('x' if unicodedata.category(char).startswith('M') else char for char in text)
    return [match.span() for match in _WORD.finditer(text)]


def caseless(word):
    """Whether a word is in a script without upper and lower case, such as Chinese."""
    return not any(char.isdigit() or char.isupper() or char.islower() for char in word)


def _pieces(text):
    """The words of a label. Chinese and similar text is split from the Latin letters and digits written with it."""
    if text.isascii():
        return words(text)
    found = []
    for start, end in words(text):
        same = caseless(text[start])
        for index in range(start + 1, end):
            if not unicodedata.category(text[index]).startswith('M') and caseless(text[index]) != same:
                found.append((start, index))
                start, same = index, not same
        found.append((start, end))
    return found


def _split(text):
    """The folded words of a name or number. Korean syllables stay whole."""
    return list(filter(None, (unicodedata.normalize('NFC', fold(text[start:end])) for start, end in _pieces(text))))


def _plain(word):
    """A folded word without zero padding: 00123 as 123, HN012 as HN12. MET001 stays, because MET1 is a usual label."""
    if word.isdigit():
        return word.lstrip('0') or '0'
    return re.sub(r'(?<![0-9])0+(?=[1-9][0-9])', '', word)


def says_nobody(name):
    """Whether a name stands for no person, such as Anonymous or Patient 3. A number alone may be a person's code."""
    found = _split(name)
    return all(word in _NOBODY or word.isdigit() for word in found) and not all(map(str.isdigit, found)) or not found


def _spellings(name):
    """The ways to read a name, with or without ue for ü: each has its words in Latin and similar letters, in Chinese characters
    and in syllables, by script."""
    name = unicodedata.normalize('NFC', name[:_LONGEST_NAME])
    found = []
    for form in {name, name.translate(SPELL_OUT)}:
        scripts = {}
        for group in form.split('='):
            split = _split(group)
            chinese = any(unicodedata.name(char, '').startswith('CJK') for word in split for char in word)
            for word in split:
                scripts.setdefault('letters' if not caseless(word) else 'characters' if chinese else 'syllables', []).append(word)
        found.append({script: split[:12] for script, split in scripts.items()})
    return found


def _put_together(found, others):
    """The words of a name, joined where the other name writes them as one: Van Dyke as VanDyke, Smith John A as JohnASmith."""
    for size in range(len(found), 1, -1):
        for start in range(len(found) - size + 1):
            run = found[start:start + size]
            for parts in (*(run[index:] + run[:index] for index in range(size)), run[::-1]):
                if (whole := _plain(''.join(parts))) in others:
                    return _put_together(found[:start], others) + [whole] + _put_together(found[start + size:], others)
    return list(map(_plain, found))


def _words_match(one, two):
    """name_match for the words of two names in one script."""
    left, right = Counter(_put_together(one, set(map(_plain, two)))), Counter(_put_together(two, set(map(_plain, one))))
    common = left & right
    left, right = list((left - common).elements()), list((right - common).elements())
    if common and not left and not right:
        return True, sum(common.values()), 0
    left, right = ([word for word in rest if word not in _TITLES] for rest in (left, right))
    def initial(word):
        return len(word) == 1 and word.isalpha() and not caseless(word)
    whole = sum(count for word, count in common.items() if not initial(word))
    if not whole or not (all(map(initial, left)) or all(map(initial, right))):
        return None
    initials = sum(common.values()) - whole
    for short, long in ((left, right), (right, left)):
        for letter in filter(initial, tuple(short)):
            if full := next((word for word in long if word.startswith(letter)), None):
                short.remove(letter)
                long.remove(full)
                initials += 1
    return None if left and right else (False, whole, initials)


def name_match(first, second):
    """How well two names fit one person, as a tuple that is larger for a better fit, or None if they do not.

    The order of the words, signs between them, accents and case do not matter. One name may have words that the other
    lacks, or initials for them. If each has a word that the other lacks, they are two persons. Names in several scripts
    must fit in each script that both have.
    """
    best = None
    for one in _spellings(first):
        for two in _spellings(second):
            matches = [_words_match(one[script], two[script]) for script in one.keys() & two.keys()]
            if matches and all(matches):
                same, whole, initials = zip(*matches)
                best = max(best or (), (all(same), sum(whole), sum(initials)))
    return best


def names_alike(first, second):
    """Whether two names differ only by a few letters, as after a typing error. The order of the words does not matter."""
    def close(one, two):
        return difflib.SequenceMatcher(None, ''.join(one), ''.join(two), autojunk=False).ratio() >= 0.8
    return any(close(one[script], two[script]) or close(one[script], two[script][::-1]) or close(sorted(one[script]), sorted(two[script]))
               for one in _spellings(first) for two in _spellings(second) for script in one.keys() & two.keys())


def _telling(word):
    """Whether a folded word of a name or patient ID points to one person by itself."""
    if word in IMAGING_WORDS or word in _FAR_EASTERN_WORDS:
        return False
    if word.isdigit():
        return len(word) >= 5 and word.strip('0') != ''
    if caseless(word):
        return len(word) >= 2
    if any(char.isdigit() for char in word):
        return len(word) >= 4 and not _USUAL_SETTING.fullmatch(word)
    return len(word) >= 3


def _is_name(word):
    """Whether a given or middle name is more than an initial. One Chinese character is a name."""
    return len(word) > 1 or caseless(word)


def _ordinary(text, setting=_SETTING):
    """Whether folded text is nothing but imaging words, settings and digits, written together."""
    ends = {0}
    for start in range(len(text)):
        if start in ends:
            for stop in range(start + 1, min(start + _LONGEST_PIECE, len(text)) + 1):
                piece = text[start:stop]
                if piece in _AFFIXES or (len(piece) >= 3 and piece in IMAGING_WORDS) or setting.fullmatch(piece):
                    ends.add(stop)
    return len(text) in ends


def _month(part, start, after):
    """The month in a run of letters, alone or together with label words (GTVSep, SEPplan, SepT2), and where it stands."""
    word = part.casefold()
    if len(word) == len(part):
        for name in _LONGEST_FIRST:
            if word.startswith(name) and _ordinary(word[len(name):] + (after if after.isdigit() else '')):
                return 'month ' + _MONTHS[name], start, start + len(name)
            if word.endswith(name) and _ordinary(word[:-len(name)]):
                return 'month ' + _MONTHS[name], start + len(part) - len(name), start + len(part)
    return '', start, start + len(part)


class PatientWords:
    """The names, numbers and dates of one patient, and the labels of that patient without them."""

    def __init__(self, patient):
        self.patient = _plain(fold(patient))    # the folder number, which is published as the patient ID anyway
        self.padded = len(patient) > 4 > len(self.patient) - 1      # a short number that zeros make longer
        self.alone = set()                      # hidden wherever it stands
        self.beside = set()                     # hidden only beside something hidden
        self.full = set()                       # complete names, hidden even if every part is an imaging word
        self.short = set()                      # patient IDs of four digits, as written
        self.staff = set()
        self.equipment = set()
        self.dates = set()                      # year, month and day as text
        self.ages = set()                       # recorded ages above 89 years
        self.repeated = False                   # whether a recorded number is the folder number
        self.written_long = False               # and is written with five or more digits
        self.unread = set()                     # parts of names in an unknown character set, as they appear in the text
        self.structures = set()                 # the structure names of all files
        self.masked = set()                     # (attribute, label) of every label that was changed, for counting
        self._learned = set()                   # (kind, text) of everything taken up
        self._hidden = None                     # label -> clean label; None while words are still being learned
        self._distinct = None                   # structure name -> clean and distinct structure name, once needed

    # Learning ------------------------------------------------------------------------------------------------------

    def learn(self, kind, text):
        """Take up one value from a file: a name, staff, id, numbers, date, equipment or structure.

        Most values are the same in every file of a patient, so each is taken up once.
        """
        if (kind, text) not in self._learned:
            self._learned.add((kind, text))
            self._hidden = None
            getattr(self, '_learn_' + kind)(text if kind == 'structure' else _ESCAPE.sub('', text))

    def learned(self, kind):
        """The values of one kind that were taken up."""
        return [text for known, text in self._learned if known == kind]

    def _learn_staff(self, text):
        self._learn_name(text, staff=True)

    def _learn_name(self, text, staff=False):
        """Note a person name, with or without ^ between its parts. Of staff, only long words are used."""
        text = unicodedata.normalize('NFC', text)
        for form in {text, text.translate(SPELL_OUT)}:
            for group in form.split('='):
                # Family, given and middle name. Titles (the parts after them) say nothing about the person.
                parts = [_split(part) for part in group.split('^')[:3]]
                every = [word for part in parts for word in part]
                # An initial such as Þ or Ø is also written with two letters: TH, OE.
                doubled = {unicodedata.normalize('NFC', fold(group[start:end])): fold(group[start].translate(SPELL_OUT))
                           for start, end in _pieces(group) if group[start] in _TWO_LETTERS}
                if staff:
                    self.staff.update(word for word in every if len(word) >= 5 and _telling(word))
                else:
                    self._note(every)
                    self.alone.update(word for word in every if len(word) == 2 and word.isalpha() and not caseless(word) and
                                      word not in _ABBREVIATIONS)
                    self.beside.update(word[0] for word in every if not word[0].isdigit())
                    self.beside.update(doubled.values())
                    self._whole_names(every, len(parts) > 1)
                known = self.staff if staff else self.alone
                if len(parts) > 1:
                    family, given = parts[0], parts[1:]
                    self._join_names(known, family, [word for part in given for word in part], staff, doubled)
                    if not staff:
                        self._join(known, given[0])         # MARYANN
                        if family and any(map(_is_name, given[0])):
                            for whole in (''.join(family + given[0]), ''.join(given[0] + family)):
                                if _telling(whole) and (len(whole) >= 4 or caseless(whole)):
                                    self.full.add(whole)
                else:                                       # SMITH JOHN or JOHN A SMITH: any word may be the family name
                    for index, word in enumerate(every[:6]):
                        self._join_names(known, [word], every[:index] + every[index + 1:], staff, doubled)
                        if word in _PREFIXES:
                            self._join_names(known, every[index:index + 2], every[:index] + every[index + 2:], staff, doubled)

    def _whole_names(self, every, split):
        """Note a name of two or three words in every order, so that usual and two-letter words cannot keep it: LE VAN AN.

        Without ^, a name of imaging words alone, such as HEAD NECK for a phantom, stays a label. So does a name with QA
        or QC in it, which stands for a test object: Daily QA.
        """
        named = every if split else [word for word in every if word not in _TITLES]
        if not 2 <= len(named) <= 3 or {'qa', 'qc'} & set(named) or not all(_is_name(word) and not any(map(str.isdigit, word)) for word in named):
            return
        if split or not all(word in IMAGING_WORDS for word in named):
            for whole in map(''.join, permutations(named)):
                if _telling(whole) and (len(whole) >= 4 or caseless(whole)):
                    self.full.add(whole)

    def _join_names(self, known, family, others, staff, doubled):
        """Note SMITHJOHN, JSMITH and the like: each telling family name, or all of them, with each other name or the initials."""
        spellings = [[word[0] for word in others], [doubled.get(word, word[0]) for word in others]]
        if not staff:                                       # SOFIAG: a given name and the initial of a family name behind it
            for given in (word for word in others if len(word) >= 3 and word.isalpha() and not caseless(word)
                          and word not in IMAGING_WORDS):                                # Art and P spell Part
                for letter in {letters for word in family if word.isalpha() for letters in (word[0], doubled.get(word, word[0]))}:
                    if given + letter not in _SPELT_BY_JOINING and not _ordinary(given + letter):    # not before it: C and Ava spell Cava
                        self._join(known, [given, letter])
        surnames = [[word] for word in family if _telling(word)] + [family]
        for surname in surnames:
            long = [word for word in surname if len(word) >= 5]
            if len(surname) > 1 and surname[0] in _PREFIXES and surname[-1] not in NOT_STAFF | IMAGING_WORDS and len(''.join(surname)) >= 5:
                long.append(''.join(surname))
            if staff and not any(_telling(word) and word not in NOT_STAFF for word in long):
                continue
            self._join(known, surname)
            for other in [[word] for word in others if _is_name(word)] + [others]:
                if any(map(_is_name, other)):
                    self._join(known, surname + other)
                    self._join(known, other + surname)
            if any(word not in IMAGING_WORDS for word in surname):      # mDIXON and Head_L are usual labels
                for some in {''.join(letters[:size]) for letters in spellings for size in (1, 2, None)} - {''}:
                    self._join(known, surname + [some])
                    self._join(known, [some] + surname)

    @staticmethod
    def _join(known, parts):
        """Note words written together, such as SMITHJ, unless every part is an imaging word."""
        word = ''.join(parts)
        if (len(parts) > 1 and any(part not in IMAGING_WORDS for part in parts) and _telling(word) and
                (len(word) >= 4 or caseless(word))):
            known.add(_plain(word))

    def _learn_unread(self, text):
        """Note a name whose character set is unknown. Its bytes read as Latin letters and signs are looked for as they stand."""
        self.unread.update(re.findall('[\x80-\xff]{2,}', text))

    def _learn_misread(self, text):
        """Note a part of a name as it looks if its bytes are read in a wrong character set. It is looked for as it stands."""
        text = unicodedata.normalize('NFC', text)
        if len(text) >= 2 and not text.isascii():
            self.unread.add(text)

    def _learn_id(self, text):
        """Note a patient ID: its words and long numbers, and the whole ID written together, with and without an issuer."""
        text = unicodedata.normalize('NFC', text)
        for number in {text, text.split('^')[0]}:           # HN-012^^^HOSPITAL
            found = _split(number)
            whole = ''.join(found)
            self._note([*found, *re.findall('[0-9]{5,}', number)])
            if len(found) > 1 and _telling(whole):
                self._note([whole])
            # Four digits are enough if they cannot be a usual setting or dose, such as 1000 or 4550.
            if re.fullmatch('[0-9]{4}', whole) and int(whole) % 50 and _plain(whole) != self.patient:
                self.short.add(whole)

    def _learn_numbers(self, text):
        """Note the long numbers in an accession number or similar text."""
        self._note(re.findall('[0-9]{5,}', text))

    def _learn_date(self, text):
        self.dates.update(_DATE.findall(text))

    def _learn_age(self, text):
        """Note an age that is published as 90 years."""
        if (match := re.fullmatch('0*([0-9]{2,3})Y', text.strip().upper())) and int(match[1]) > 89:
            self.ages.add(match[1])

    def _learn_equipment(self, text):
        """Note words of a maker, model or station, which are not the names of staff."""
        self.equipment.update(_split(unicodedata.normalize('NFC', text)))

    def _learn_structure(self, name):
        self.structures.add(name)

    def _note(self, found):
        for word in found:
            if _plain(word) == self.patient:
                self.repeated = True
                self.written_long |= word.isdigit() and len(word) > 4
            if word and _plain(word) != self.patient:
                (self.alone if _telling(word) else self.beside).add(_plain(word))

    def names_folder(self):
        """Whether the folder number is an ID, a long number or a date that the files record. Shorter numbers can meet by chance."""
        if len(self.patient) < 5:
            return self.padded and self.written_long
        return self.repeated or any(self.patient in {_plain(form) for form in (
            year + month + day, month + day + year, day + month + year,
            year[2:] + month + day, month + day + year[2:], day + month + year[2:])} for year, month, day in self.dates)

    # Hiding --------------------------------------------------------------------------------------------------------

    def hide(self, text):
        """A label with the patient's names, numbers and dates replaced. Hiding the result again changes nothing."""
        if self._hidden is None:
            self._prepare()
        if text not in self._hidden:
            hidden = text
            while (again := self._hide_once(hidden)) != hidden:
                hidden = again
            self._hidden[text] = hidden
        return self._hidden[text]

    def structure(self, name):
        """The clean form of a structure name. Different names of one patient stay different, in every structure set.

        Programs look structures up by name, so two names that differ only in a date must not both become GTV X.
        """
        if self._hidden is None or self._distinct is None:
            self._number_structures()
        return self._distinct.get(name) or self.hide(name)

    def _number_structures(self):
        names = sorted(self.structures)
        taken = {name.strip().casefold() for name in names if self.hide(name) == name}
        self._distinct = {}
        for name in names:
            hidden = distinct = self.hide(name)
            if hidden == name:
                continue
            number, room = 1, LONGEST - 1
            while distinct.strip().casefold() in taken or self.hide(distinct) != distinct:
                number += 1
                kept = max(room - len(str(number)), 0)
                distinct = f'{hidden[:kept]}_{number}'
                if len(hidden) > kept and self.hide(distinct) != distinct:
                    room -= 1                               # the cut left a name: without a shorter one, this would not end
            taken.add(distinct.strip().casefold())
            self._distinct[name] = distinct

    def _prepare(self):
        """Build what the search needs from everything learned."""
        self._known = self.alone | {word for word in self.staff if word not in NOT_STAFF | self.equipment}
        self._terms = [word for word in self._known if not word.isdigit() and (len(word) >= 3 or caseless(word))]
        # The 1 that is left of the ID 00001 is not looked for among other words: PTV 1 is a usual label.
        self._numbers = [word for word in self._known if any(char.isdigit() for char in word) and (len(word) >= 5 or not word.isdigit())]
        # Dates as one number, as two or three parts (a year of two digits as '26), and as day and month.
        self._glued, self._sequences, self._days = set(), set(), set()
        for year, month, day in self.dates:
            m, d, named, short = _plain(month), _plain(day), 'month ' + _plain(month), "'" + year[2:]
            self._glued.update((year + month, month + year))
            if (m, d) != ('1', '1'):                        # 0101 and 1/1 are usual numbers
                self._glued.update((month + day, day + month))
                self._days.update(((m, d), (d, m)))
            for mm, dd in ((month, day), (m, d)):
                self._glued.update(word for word in (year[2:] + mm + dd, dd + mm + year[2:], mm + dd + year[2:]) if len(word) >= 5)
            self._sequences.update(((year, m), (m, year), (named, d), (d, named), (named, _plain(day + year)), (named, _plain(day + year[2:]))))
            for some_year in (year, short):
                self._sequences.update(((named, some_year), (some_year, named)))
                for some_month in (m, named):
                    self._sequences.update(((some_year, some_month, d), (d, some_month, some_year), (some_month, d, some_year)))
        self._unread = re.compile('|'.join(sorted(map(re.escape, self.unread), key=len, reverse=True)), re.IGNORECASE) if self.unread else None
        self._hidden, self._distinct = {}, None

    def _knows(self, word):
        """Whether a folded word is something telling, however it is padded with zeros."""
        if word.isdigit():
            return len(word) >= 5 and _plain(word) in self._known or word in self.short or _plain(word) in self.short
        if len(word) < 4 and any(char.isdigit() for char in word):
            return False
        return _plain(word) in self._known

    def _hits(self, token):
        """Whether a word of a label holds something telling, by itself or together with imaging words, settings or digits."""
        for form in {token, token.translate(SPELL_OUT)}:
            word = unicodedata.normalize('NFC', fold(form))
            if self._knows(word) or word in self.full:
                return True
            if caseless(word):                              # Chinese and similar text has no spaces between words
                if any(term in word for term in self._terms if caseless(term)):
                    return True
                continue
            usual = _ordinary(word, _SURE_SETTING)          # a label word that only happens to contain a name
            if not usual and any(len(piece) >= 3 and self._knows(fold(piece)) for part in _PART.findall(form)
                                 if not part.isdigit() for piece in _CAMEL.split(part)):
                return True
            if self._holds(word, (term for term in self._terms if not (usual and term.isalpha()))):
                return True
        return False

    @staticmethod
    def _holds(word, terms):
        """Whether a folded word is one of these terms with nothing but imaging words, settings and digits around it."""
        word = _plain(word)
        for term in terms:
            at = word.find(term)
            while at >= 0:
                before, after = word[:at], word[at + len(term):]
                # A number must match as a whole: HN12 is not in HN123.
                whole = not (before[-1:].isdigit() and term[0].isdigit() or after[:1].isdigit() and term[-1].isdigit())
                if whole and _ordinary(before) and _ordinary(after):
                    return True
                at = word.find(term, at + 1)
        return False

    def _date_spans(self, text):
        """Where complete dates, long numbers and known dates in other spellings stand."""
        text = text.translate(_HALF_WIDTH)
        spans = [match.span() for match in _FULL_DATE.finditer(text) if _plain(match.group()) != self.patient]
        if not self.dates:
            return spans
        parts = []                                          # normalized part, start, end
        for match in _PART.finditer(text):
            part, (start, end) = match.group(), match.span()
            rest = part[2:].casefold()                      # the March of 14thMarch
            if part[:2].casefold() in _ORDINALS and rest.startswith(tuple(_MONTHS)) and parts and parts[-1][0].isdigit() and parts[-1][2] == start:
                start += 2
                parts[-1], part = (*parts[-1][:2], start), part[2:]
            if part.isdigit():
                if part in self._glued and _plain(part) != self.patient:
                    spans.append((start, end))
                parts.append((part, start, end))
            elif part.casefold() in _ORDINALS and parts and parts[-1][0].isdigit() and parts[-1][2] == start:
                parts[-1] = (*parts[-1][:2], end)           # 14th
            elif not (part.casefold() == 'of' and parts and parts[-1][0].isdigit()):
                parts.append(_month(part, start, text[end:end + 1]))
        for index in range(len(parts) - 1):
            for some in (parts[index:index + 3], parts[index:index + 2]):
                if self._is_date(text, some):
                    start, end = some[0][1], some[-1][2]
                    if re.search(r'[0-9]\.[0-9]+$', text[start:end]) and re.match(r'\.(?![0-9])', text[end:]):
                        end += 1                            # the last dot of "14.9."
                    spans.append((start, end))
                    break
        return spans

    def _age_spans(self, text):
        """Where ages above 89 years stand, which are published as 90 years only."""
        text = text.translate(_HALF_WIDTH)
        spans = [match.span('age') for pattern in (_AGE_WITH_UNIT, _AGE_NAMED) for match in pattern.finditer(text)]
        for age in self.ages:                               # 94F or M94, if that is the age of this patient
            spans += [match.span('age') for pattern in (rf'(?<![0-9.])(?P<age>0*{age})(?=[-_ ]?[mf](?![a-z0-9]))',
                                                        rf'(?<![a-z0-9])[mf][-_ ]?(?P<age>0*{age})(?![0-9.])')
                      for match in re.finditer(pattern, text, re.IGNORECASE)]
        return spans

    def _is_date(self, text, parts):
        """Whether these neighbouring words and numbers of a label spell a known date."""
        gaps = [text[one[2]:other[1]].replace('of', '') for one, other in zip(parts, parts[1:])]
        if not all(_SHORT_GAP.fullmatch(gap) and len(gap.strip()) <= 1 for gap in gaps):
            return False
        written = [part for part, _, _ in parts]
        plain = [_plain(part) for part in written]
        if tuple(plain) not in self._sequences and not any(     # 3-4-05 can be a date of 2005, but 3-4-5 cannot
                len(part) == 2 and (*plain[:index], "'" + part, *plain[index + 1:]) in self._sequences for index, part in enumerate(written)):
            return self._is_day(text, parts, gaps[0])
        if len(parts) == 3 and all(part.isdigit() for part in written):
            return True
        # The 2 of "T2 Jul 2" and the 3 of "Mar 3D" belong to a setting, not to a date.
        (first, start, _), (last, _, end) = parts[0], parts[-1]
        return not (gaps[0] in (' ', '_') and first in ('1', '2') and re.search(r'(?<![a-z])t$', text[:start], re.IGNORECASE) or
                    gaps[-1] in (' ', '_') and re.fullmatch('[1-7]', last) and re.match(r'[dt](?![a-z])', text[end:], re.IGNORECASE))

    def _is_day(self, text, parts, gap):
        """Whether two numbers are day and month of a known date, and not a range, a measure or a count: 9/14, 14.9. or 9-14."""
        (one, start, _), (two, _, end) = parts[0], parts[-1]
        before, after = text[:start], text[end:]
        if len(parts) != 2 or (_plain(one), _plain(two)) not in self._days or _COUNTED.search(before) or _MEASURED.match(after):
            return False
        if gap == '.':
            return after.startswith('.')
        return gap == '/' or gap in ('-', '_') and max(int(one), int(two)) > 12 and not _LEVEL.search(before)

    def _groups(self, folded, done):
        """Neighbouring words that together spell a name or number: 123-456, HN-012T2, HEAD NECK."""
        usual = [word in _ABBREVIATIONS or _ordinary(word) for word in folded]
        groups = []
        for size in range(2, 7):
            for first in range(len(folded) - size + 1):
                stop = first + size
                word = ''.join(folded[first:stop])
                # Letters alone can meet by chance: MAR in phase, for a patient called Marin. So can four digits: PTV_50_25.
                if word in self.full or (self._knows(word) and not (word.isalpha() and all(usual[first:stop])) and
                                         not (word.isdigit() and len(word) < 5)):
                    groups.append((first, stop))
                elif not done & {(first, stop - 1), (first + 1, stop)}:         # the T2 of "T2 HN-012" stays
                    if not self._holds(word, self._numbers):
                        continue
                    groups.append((first, stop))
                done.add((first, stop))
        return groups

    def _hide_once(self, original):
        text = unicodedata.normalize('NFC', original)
        if '\x1b' in text:                                  # keep these codes: without them the text is written wrongly
            plain = _ESCAPE.sub(lambda match: '|' * len(match.group()), text)
        else:
            plain = text
        spans = self._date_spans(plain) + self._age_spans(plain)
        if self._unread:
            spans += [match.span() for match in self._unread.finditer(plain)]
        found = _pieces(plain)
        tokens = [text[start:end] for start, end in found]
        folded = [unicodedata.normalize('NFC', fold(token)) for token in tokens]
        hit = [self._hits(token) for token in tokens]
        inside = set()                                      # words with a known number in them: only the number goes
        for index, (start, end) in enumerate(found):
            for match in re.finditer('[0-9]{4,}', text[start:end]):
                if not hit[index] and self._knows(match.group()):
                    spans.append((start + match.start(), start + match.end()))
                    inside.add(index)
        for first, stop in self._groups(folded, {(index, index + 1) for index, flag in enumerate(hit) if flag or index in inside}):
            hit[first:stop] = [True] * (stop - first)
            spans.append((found[first][0], found[stop - 1][1]))
        for step in (1, -1):                                # what stands beside a hidden word, in both directions
            order = range(len(tokens)) if step == 1 else range(len(tokens) - 1, -1, -1)
            for index in order:
                before = index - step
                if not hit[index] and 0 <= before < len(tokens) and hit[before] and _plain(folded[index]) in self.beside:
                    hit[index] = True
        spans += [span for span, flag in zip(found, hit) if flag]
        if not spans:
            return original
        merged = []
        for start, end in sorted(spans):
            if merged and (start <= merged[-1][1] or not text[merged[-1][1]:start].strip(_JOINERS)):
                merged[-1][1] = max(end, merged[-1][1])
            else:
                merged.append([start, end])
        out, at = [], 0
        for start, end in merged:
            out += [text[at:start], HIDDEN]
            at = end
        return ''.join(out + [text[at:]])
