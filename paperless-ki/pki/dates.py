"""Datumsangaben aus deutschem OCR-Text lesen und Modellantworten dagegen pruefen."""
import datetime as dt
import re

from . import names

MONTHS = {
    'januar': 1, 'jan': 1, 'jaenner': 1, 'january': 1,
    'februar': 2, 'feb': 2, 'february': 2,
    'maerz': 3, 'marz': 3, 'mrz': 3, 'mar': 3, 'march': 3,
    'april': 4, 'apr': 4,
    'mai': 5, 'may': 5,
    'juni': 6, 'jun': 6, 'june': 6,
    'juli': 7, 'jul': 7, 'july': 7,
    'august': 8, 'aug': 8,
    'september': 9, 'sep': 9, 'sept': 9,
    'oktober': 10, 'okt': 10, 'october': 10, 'oct': 10,
    'november': 11, 'nov': 11,
    'dezember': 12, 'dez': 12, 'december': 12, 'dec': 12,
}
_MONTH_RE = '|'.join(sorted(MONTHS, key=len, reverse=True))
NUMERIC = re.compile(r'(?<![\d.])(\d{1,2})\s?([./-])\s?(\d{1,2})\s?\2\s?(\d{4}|\d{2})(?![\d])')
ISO = re.compile(r'(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)')
WORDED = re.compile(r'(?<!\d)(\d{1,2})\.?\s{0,2}(' + _MONTH_RE + r')\.?\s{0,2}(\d{4})(?!\d)')


def _year(value, today):
    year = int(value)
    if len(value) == 2:
        year += 2000 if year <= (today.year % 100) + 1 else 1900
    return year


def _make(year, month, day):
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def find_dates(text, today=None):
    """Alle eindeutig lesbaren Tagesdaten im Text, in Reihenfolge des Auftretens."""
    today = today or dt.date.today()
    found = []
    folded = names.fold(text)
    for match in NUMERIC.finditer(text):
        day, _, month, year = match.groups()
        value = _make(_year(year, today), int(month), int(day))
        if value:
            found.append((match.start(), value))
    for match in ISO.finditer(text):
        value = _make(int(match[1]), int(match[2]), int(match[3]))
        if value:
            found.append((match.start(), value))
    # Monatsnamen werden im gefalteten Text gesucht (Maerz/März/MÄRZ).
    for match in WORDED.finditer(folded):
        value = _make(int(match[3]), MONTHS[match[2]], int(match[1]))
        if value:
            found.append((match.start(), value))
    found.sort(key=lambda item: item[0])
    seen, result = set(), []
    for _, value in found:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def parse(value, today=None):
    """Ein einzelnes Datum aus ISO- oder deutscher Schreibweise."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError:
        pass
    dates = find_dates(value, today)
    return dates[0] if len(dates) == 1 else None


def plausible(value, today=None):
    today = today or dt.date.today()
    return dt.date(1950, 1, 1) <= value <= today + dt.timedelta(days=3)
