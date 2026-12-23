"""Deterministic value normalisation helpers (numbers, HS codes, sizes, dates, text keys)."""

import datetime
import re

_NUM_CLEAN = re.compile(r'[^\d,.\-()]')
_HS_DIGITS = re.compile(r'\D')
_DIM_RE = re.compile(
    r'(\d+(?:\.\d+)?)\s*(mm|cm|m|in|inch|")?\s*[x×*]\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|in|inch|")?',
    re.IGNORECASE,
)
_GSM_RE = re.compile(r'gsm\s*[:\-]?\s*(\d+(?:\.\d+)?)', re.IGNORECASE)
_MONTHS = {m: i for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], start=1)}
# Common OCR confusions inside numeric tokens.
_OCR_DIGIT_MAP = str.maketrans({'O': '0', 'o': '0', 'S': '5', 's': '5', 'l': '1', 'I': '1', 'B': '8'})


def parse_number(token, number_format='auto'):
    """Parse '2,000.00', '.01920', '1.234,56', '(12.50)' -> float. Returns None when not numeric."""
    if token is None:
        return None
    if isinstance(token, (int, float)):
        return float(token)
    text = str(token).strip()
    if not text:
        return None
    negative = text.startswith('(') and text.endswith(')') or text.startswith('-')
    text = _NUM_CLEAN.sub('', text).strip('()-')
    if not text or not re.search(r'\d', text):
        return None
    if not re.fullmatch(r'[\d,.]+', text):
        return None
    if number_format == 'eu':
        text = text.replace('.', '').replace(',', '.')
    elif number_format == 'en':
        text = text.replace(',', '')
    else:
        has_comma, has_dot = ',' in text, '.' in text
        if has_comma and has_dot:
            if text.rfind(',') > text.rfind('.'):
                text = text.replace('.', '').replace(',', '.')
            else:
                text = text.replace(',', '')
        elif has_comma:
            tail = text.rsplit(',', 1)[1]
            if text.count(',') == 1 and len(tail) != 3:
                text = text.replace(',', '.')
            else:
                text = text.replace(',', '')
    if text.count('.') > 1:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return -value if negative else value


def is_number(token, number_format='auto'):
    return parse_number(token, number_format) is not None


def normalize_hs(value, ocr=False):
    """'5807.10.00' / '58071000' -> '58071000'. Returns '' when it is not a 6-10 digit code."""
    if not value:
        return ''
    text = str(value)
    if ocr:
        text = text.translate(_OCR_DIGIT_MAP)
    digits = _HS_DIGITS.sub('', text)
    if len(digits) in (6, 8, 10):
        return digits
    return ''


def format_hs(code):
    code = normalize_hs(code)
    if len(code) >= 8:
        return f'{code[:4]}.{code[4:6]}.{code[6:8]}' + (f'.{code[8:]}' if len(code) > 8 else '')
    if len(code) == 6:
        return f'{code[:4]}.{code[4:6]}'
    return code


def find_hs_codes(text):
    """All plausible HS codes in free text, normalised, in order of appearance, unique."""
    found = []
    for match in re.finditer(r'(?<![\d.])(\d{4}\.\d{2}\.\d{2}|\d{4}\.\d{2}|\d{8})(?![\d])', text or ''):
        code = normalize_hs(match.group(1))
        if code and code not in found:
            found.append(code)
    return found


def _fmt_dim(value):
    number = float(value)
    return f'{number:g}'


def extract_spec(text):
    """Return a canonical size/spec key such as '124.2x46mm|gsm600' from free text ('' if none)."""
    if not text:
        return ''
    parts = []
    dim = _DIM_RE.search(text)
    if dim:
        unit = (dim.group(2) or dim.group(4) or 'mm').lower().replace('inch', 'in').replace('"', 'in')
        parts.append(f'{_fmt_dim(dim.group(1))}x{_fmt_dim(dim.group(3))}{unit}')
    gsm = _GSM_RE.search(text)
    if gsm:
        parts.append(f'gsm{_fmt_dim(gsm.group(1))}')
    return '|'.join(parts)


def text_key(text):
    """Upper-case alphanumeric key used for alias lookups (size/spec text removed)."""
    if not text:
        return ''
    cleaned = _DIM_RE.sub(' ', text)
    cleaned = _GSM_RE.sub(' ', cleaned)
    cleaned = re.sub(r'[^A-Za-z0-9]+', ' ', cleaned).upper()
    return ' '.join(cleaned.split())


def tokens(text):
    return [t for t in re.split(r'[^A-Za-z0-9]+', (text or '').lower()) if len(t) > 1]


def parse_date(text):
    """Parse '24 Nov 2026', '12-Nov-2026', '05/09/2026' (d/m/y), '2026-11-24'. Returns date or None."""
    if not text:
        return None
    if isinstance(text, (datetime.date, datetime.datetime)):
        return text if isinstance(text, datetime.date) and not isinstance(text, datetime.datetime) else text.date()
    value = str(text).strip()
    match = re.search(r'(\d{4})[\-/\.](\d{1,2})[\-/\.](\d{1,2})', value)
    if match:
        y, m, d = (int(g) for g in match.groups())
        return _safe_date(y, m, d)
    match = re.search(r'(\d{1,2})[\s\-/\.]+([A-Za-z]{3,9})[\s\-/\.,]+(\d{2,4})', value)
    if match:
        month = _MONTHS.get(match.group(2)[:3].lower())
        if month:
            return _safe_date(_year(match.group(3)), month, int(match.group(1)))
    match = re.search(r'(\d{1,2})[\-/\.](\d{1,2})[\-/\.](\d{2,4})', value)
    if match:
        d, m, y = match.groups()
        return _safe_date(_year(y), int(m), int(d))
    match = re.fullmatch(r'(\d{2})(\d{2})(\d{2})', value)  # SWIFT YYMMDD
    if match:
        y, m, d = match.groups()
        return _safe_date(2000 + int(y), int(m), int(d))
    return None


def _year(text):
    year = int(text)
    return year + 2000 if year < 100 else year


def _safe_date(y, m, d):
    try:
        return datetime.date(y, m, d)
    except ValueError:
        return None


def compare_spec(a, b):
    """Compare two spec keys part by part: 'equal', 'conflict' or 'unknown'.

    '95.45x34.5mm|gsm300' vs '95.45x34.5mm' -> 'equal' (GSM only on one side is ignored).
    """
    if not a or not b:
        return 'unknown'
    def parts(key):
        out = {}
        for part in key.split('|'):
            out['gsm' if part.startswith('gsm') else 'dim'] = part
        return out
    pa, pb = parts(a), parts(b)
    shared = set(pa) & set(pb)
    if not shared:
        return 'unknown'
    if any(pa[k] != pb[k] for k in shared):
        return 'conflict'
    return 'equal' if 'dim' in shared else 'unknown'
