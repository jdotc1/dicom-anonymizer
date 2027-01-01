"""--keep-intervals: the dates and times that stay, by how much each patient folder is moved, and the check of what was written.

All kept dates of a folder are moved back by one number of days. Kept times count from the first one of their folder and day.
Nothing about the numbers is stored or reported.
"""
from datetime import date, timedelta
import math
import re
import secrets

from pydicom.datadict import dictionary_VR, tag_for_keyword as tag

# The positive list. A date and its time stand at the same level of a file.
PAIRS = {tag(f'{name}Date'): tag(f'{name}Time') for name in ('Study', 'Series', 'Acquisition', 'Content')}
DATE_OF = {time: day_ for day_, time in PAIRS.items()}
DATE_TIMES = frozenset({tag('AcquisitionDateTime'), tag('FrameAcquisitionDateTime'), tag('FrameReferenceDateTime')})
CONTRAST_TIMES = frozenset({tag('ContrastBolusStartTime'), tag('ContrastBolusStopTime')})
LISTED = frozenset({*PAIRS, *DATE_OF, *DATE_TIMES, *CONTRAST_TIMES})
# One contouring, planning or export day is often shared by many patients, so RT files keep the study date and time only.
RT_LISTED = frozenset({tag('StudyDate'), tag('StudyTime')})
RT_MODALITIES = frozenset({'RTSTRUCT', 'RTDOSE', 'RTPLAN', 'REG'})      # what goes with images and is no image itself
ACQUIRED_DATE, ACQUIRED_TIME, ACQUIRED = tag('AcquisitionDate'), tag('AcquisitionTime'), tag('AcquisitionDateTime')
FIRST_DATE = date(1985, 1, 1)
FEWEST_DAYS, MOST_DAYS = 365, 3650
_DATE = re.compile('[0-9]{8}')
_TIME = re.compile(r'([01][0-9]|2[0-3])([0-5][0-9])([0-5][0-9])(\.[0-9]{1,6})?')
_AGE = re.compile(r'([0-9]{1,3})([DWMY])')


def day(text):
    if not _DATE.fullmatch(text):
        return None
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        return None


def clock(text):
    """(seconds since midnight, fraction as written) of a TM value, or None."""
    match = _TIME.fullmatch(text)
    return None if match is None else (int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3]), match[4] or '')


def source_day(text, births):
    """A source date that may be kept, or None. A date that is also a birth date of the folder is not."""
    found = day(text)
    return found if found and FIRST_DATE <= found <= date.today() and text not in births else None


def source_seconds(text):
    """The whole seconds of a source time that may be kept, or None. Midnight stands for "unknown" in many files."""
    found = clock(text)
    return None if found is None or text.startswith('000000') else found[0]


def level(ds):
    """{tag: value} of the listed attributes of one dataset or item that are not empty. A value in another VR than the
    dictionary's, or more than one value, reads as '?', which is never valid."""
    found = {}
    for key in LISTED:
        if key in ds:
            element = ds[key]
            if element.value not in (None, '', b'', []):
                found[key] = element.value if element.VR == dictionary_VR(key) and isinstance(element.value, str) else '?'
    return found


def levels(ds, place=()):
    """(place, level) of a dataset and of every item of its public sequences."""
    yield place, level(ds)
    for element in ds:
        if element.VR == 'SQ' and not element.tag.is_private:
            for index, item in enumerate(element.value):
                yield from levels(item, (*place, element.tag, index))


def moments(found, top, rt):
    """(tag, date, time) of the listed values of one level, as texts; date or time is None where the value has none.

    A contrast time has no date of its own: the acquisition date of its level counts, else that of the file (top).
    """
    for key, value in found.items():
        if rt and key not in RT_LISTED:
            continue
        if key in PAIRS:
            yield key, value, None
        elif key in DATE_OF:
            yield key, found.get(DATE_OF[key], ''), value
        elif key in CONTRAST_TIMES:
            yield key, found.get(ACQUIRED_DATE) or top.get(ACQUIRED_DATE) or top.get(ACQUIRED, '')[:8], value
        else:
            yield key, value[:8], value[8:]


class Shift:
    """How one patient folder is moved. It has no repr that shows by how many days."""
    def __init__(self, days, first_times, dates_only, births):
        self.days, self.first_times, self.dates_only, self.births = days, first_times, dates_only, births

    def written(self, key, day_text, time_text):
        """The value to write for one moment of moments(), '' if it is not kept."""
        found = source_day(day_text, self.births)
        if found is None:
            return ''
        moved = (found - timedelta(self.days)).strftime('%Y%m%d')
        if time_text is None:
            return moved
        seconds = source_seconds(time_text)
        if seconds is None or found in self.dates_only or not 0 <= self.first_times.get(found, -1) <= seconds:
            return ''
        seconds -= self.first_times[found]
        time = f'{seconds // 3600:02d}{seconds // 60 % 60:02d}{seconds % 60:02d}{clock(time_text)[1]}'
        return moved + time if key in DATE_TIMES else time

    def file(self, ds):
        """For one file, before anything in it is changed."""
        return FileShift(self, level(ds), str(ds.get('Modality', '')) in RT_MODALITIES)


class FileShift:
    def __init__(self, shift, top, rt):
        self.shift, self.top, self.rt = shift, top, rt

    def values(self, ds):
        """{tag: value to write} of the listed values of one level of the file."""
        return {key: self.shift.written(key, day_text, time_text) for key, day_text, time_text in moments(level(ds), self.top, self.rt)}


def age_years(text):
    match = _AGE.fullmatch(text)
    if match:
        return int(match[1]) // {'D': 365, 'W': 52, 'M': 12, 'Y': 1}[match[2]]
    return max(map(int, re.findall('[0-9]+', text)), default=0)      # not as DICOM writes an age: any number in it may be one


class Intervals:
    """What --keep-intervals needs of all patient folders: the scan adds every file it reads, then plan() decides."""
    def __init__(self, days=None):
        """days: patient folder -> number of days; a random one if not given."""
        self.days = days or (lambda _folder: FEWEST_DAYS + secrets.randbelow(MOST_DAYS - FEWEST_DAYS + 1))
        self.folders, self.shifts = {}, {}
        self.moved = self.not_moved = self.not_kept = 0

    def add(self, folder, ds, written):
        """written is False for a file that is left out: its ages, birth date and dates still count."""
        entry = self.folders.setdefault(folder, {'files': [], 'births': set(), 'unread': False})
        try:
            rt = str(ds.get('Modality', '')) in RT_MODALITIES
            top, rows, ages = level(ds), [], []
            for _place, found in levels(ds):
                acquired = found.get(ACQUIRED_TIME) or top.get(ACQUIRED_TIME) or top.get(ACQUIRED, '')[8:]
                rows += [(key, day_text, time_text, acquired if key in CONTRAST_TIMES else None)
                         for key, day_text, time_text in moments(found, top, rt)]
            for element in ds.iterall():
                if element.keyword == 'PatientAge' and element.value:
                    ages.append(age_years(str(element.value).strip()))
                elif element.keyword == 'PatientBirthDate' and element.value:
                    entry['births'].add(str(element.value).strip())
        except Exception:
            if written:
                raise
            entry['unread'] = True      # its age could be above the limit
            return
        entry['files'].append((written, rows, ages))

    def plan(self):
        for folder, entry in self.folders.items():
            if not any(written for written, _rows, _ages in entry['files']):
                continue
            shift = self._shift(folder, entry)
            self.shifts[folder] = shift
            if shift is None:
                self.not_moved += 1
                continue
            self.moved += 1
            self.not_kept += sum(shift.written(key, day_text, time_text) == ''
                                 for written, rows, _ages in entry['files'] if written for key, day_text, time_text, _ in rows)

    def _shift(self, folder, entry):
        """None for a folder whose dates are all emptied: it has none that are valid, or an age above 89 could be worked out."""
        births = entry['births']
        if any(day(born) is None for born in births):
            return None      # a birth date in another form cannot be compared, so neither rule below would apply
        dated = [(written, rows, ages, [found for _, text, _, _ in rows if (found := source_day(text, births))])
                 for written, rows, ages in entry['files']]
        if entry['unread'] or not any(written and days for written, _, _, days in dated):
            return None
        every = [found for *_, days in dated for found in days]
        earliest, latest = min(every), max(every)
        for _, _, ages, days in dated:
            since = math.ceil((latest - min(days, default=earliest)).days / 365.25)
            if any(age + since >= 90 for age in ages):
                return None
        for born in map(day, births):
            if latest.year - born.year - ((latest.month, latest.day) < (born.month, born.day)) >= 90:
                return None
        first, last, contrasts = {}, {}, []
        for written, rows, _, _ in dated:
            for key, day_text, time_text, acquired in rows if written else ():
                found = source_day(day_text, births)
                seconds = None if time_text is None else source_seconds(time_text)
                if found is None or seconds is None:
                    continue
                first[found] = min(seconds, first.get(found, seconds))
                last[found] = max(seconds, last.get(found, seconds))
                if key in CONTRAST_TIMES and (other := source_seconds(acquired)) is not None and abs(seconds - other) > 12 * 3600:
                    contrasts.append(found)
        # Around midnight the order of the times cannot be kept without saying when it was, so these days keep dates only.
        dates_only = {found for one in contrasts for found in (one, one - timedelta(1))}
        for found in first:
            after = found + timedelta(1)
            if after in first and first[after] + 86400 - last[found] <= 6 * 3600:
                dates_only |= {found, after}
        return Shift(self.days(folder), first, dates_only, births)

    def fields(self):
        """For the events and the report. A folder without dates and one of a patient near 90 are counted alike."""
        return dict(folders_moved=self.moved, folders_not_moved=self.not_moved, values_not_kept=self.not_kept)


def canonical(key, value):
    """Whether an output value of a listed attribute has a form that this module writes."""
    if not isinstance(value, str):
        return False
    if key in DATE_OF or key in CONTRAST_TIMES:
        return clock(value) is not None
    if key in DATE_TIMES:
        return day(value[:8]) is not None and clock(value[8:]) is not None
    return day(value) is not None


def possible(key, value, rt):
    """For the check without the source: a listed value of a moved folder, in its form and with a date that a move can give."""
    if key not in (RT_LISTED if rt else LISTED) or not canonical(key, value):
        return False
    return key in DATE_OF or key in CONTRAST_TIMES or date(1975, 1, 1) <= day(value[:8]) <= date.today() - timedelta(FEWEST_DAYS)


def agrees(source, ds, folder, seen):
    """The self-audit of one written file of a moved folder against the source values, not against what clean() computed.

    source is dict(levels(input file)), ds the file read back. Every date of a folder must be earlier by one and the same
    number of days, and every time of one folder and source date by one and the same number of seconds. seen keeps these
    numbers from file to file.
    """
    rt, top = str(ds.get('Modality', '')) in RT_MODALITIES, source[()]
    for place, found in levels(ds):
        before = source.get(place, {})
        for key, value in found.items():
            if (rt and key not in RT_LISTED) or key not in before or not canonical(key, value):
                return False
            old = before[key]
            if key in DATE_TIMES:
                old_day, old_time, new_day, new_time = old[:8], old[8:], value[:8], value[8:]
            elif key in PAIRS:
                old_day, old_time, new_day, new_time = old, None, value, None
            else:
                old_day = (before.get(DATE_OF[key], '') if key in DATE_OF else
                           before.get(ACQUIRED_DATE) or top.get(ACQUIRED_DATE) or top.get(ACQUIRED, '')[:8])
                old_time, new_day, new_time = old, None, value
            if day(old_day) is None:
                return False
            if new_day is not None:
                days = (day(old_day) - day(new_day)).days
                if not FEWEST_DAYS <= days <= MOST_DAYS or seen.setdefault(folder, days) != days:
                    return False
            if new_time is not None:
                then, now = clock(old_time), clock(new_time)
                if then is None or then[1] != now[1] or then[0] <= now[0]:
                    return False
                if seen.setdefault((folder, old_day), then[0] - now[0]) != then[0] - now[0]:
                    return False
    return True
