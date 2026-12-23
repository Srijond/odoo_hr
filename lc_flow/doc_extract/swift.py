"""SWIFT MT700 / MT707 reader (rule based).

Works on clean SWIFT text (``:20:2971...``), on bank "Message Details" print-outs
(``F20: Documentary Credit Number``) and on the OCR text layer that office scanners put
inside scanned PDFs. Scanner OCR misreads digits (``001926s99``, ``O5/O9``, ``270't20``), so
numeric values are cleaned with a fixed character map and flagged ``ocr_fixed`` so a person
confirms them. No guessing beyond that map: a value that still does not parse is left empty.
"""

import re

from .normalize import find_hs_codes, parse_date

# OCR confusions allowed inside a token that is otherwise numeric.
_DIGIT_MAP = {'O': '0', 'o': '0', 'Q': '0', 'D': '0', 'S': '5', 's': '5', 'l': '1', 'I': '1', 'i': '1',
              '|': '1', '!': '1', 't': '1', 'B': '8', 'Z': '2', 'z': '2'}

# 'F31 C:', 'F44Ei', 'F71 D;' (OCR) or ':31C:' (raw SWIFT)
_TAG_PRINT = re.compile(r'^\s*F\s?(\d{2})\s?([A-Z])?\s*[:;i]\s?(.*)$')
_TAG_RAW = re.compile(r'^\s*:(\d{2})([A-Z])?:(.*)$')
# The text block of a message ends here; the print-out continues with trailers and the next message.
_MESSAGE_END = re.compile(r'^\s*(?:-\}|\{CHK:|Block\s*5\b|Message Details\b)', re.I)
_PAGE_FOOTER = re.compile(r'^\s*page\s+\d+\s+of\s+\d+', re.I)
# Long narratives continue in the MT701 messages that follow an MT700.
_CONTINUED_TAGS = {'45A', '46A', '47A', '45B', '46B', '47B'}

_INCOTERMS = ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')

FIELD_LABELS = {
    'lc_number': 'LC Number (F20)',
    'issue_date': 'Date of Issue (F31C)',
    'expiry_date': 'Expiry Date (F31D)',
    'expiry_place': 'Expiry Place (F31D)',
    'currency': 'Currency (F32B)',
    'amount': 'LC Amount (F32B)',
    'tolerance': 'Tolerance +/- % (F39A)',
    'partial_shipment': 'Partial Shipments (F43P)',
    'transhipment': 'Transhipment (F43T)',
    'latest_shipment_date': 'Latest Shipment Date (F44C)',
    'hs_codes': 'HS Codes (F45A)',
    'pi_refs': 'Proforma Invoices (F45A)',
    'goods_total': 'Total Value in F45A',
    'bin': 'Supplier BIN (F47A)',
    'export_lc': 'Export LC / SC (F47A)',
    'beneficiary': 'Beneficiary (F59)',
    'applicant': 'Applicant (F50)',
    'drafts': 'Drafts at (F42C)',
    'port_of_loading': 'Port of Loading (F44E)',
    'port_of_discharge': 'Port of Discharge (F44F)',
    'incoterm': 'Incoterm (F45A)',
    'goods_description': 'Goods (F45A)',
    'required_documents': 'Documents Required (F46A)',
    'conditions': 'Additional Conditions (F47A)',
    'charges': 'Charges (F71D)',
    'presentation_days': 'Presentation Period in Days (F48)',
    'amendment_number': 'Amendment No. (F26E)',
    'amendment_date': 'Amendment Date (F30)',
}


def _clean_numeric_token(token):
    """Map OCR letters to digits only when the token is mostly digits already."""
    token = token.replace("'", '').replace('`', '').replace('"', '')
    digits = sum(ch.isdigit() for ch in token)
    if digits < max(2, len(token) * 0.6):
        return token, False
    fixed = ''.join(_DIGIT_MAP.get(ch, ch) for ch in token)
    return fixed, fixed != token


def ocr_digits(text):
    """Return (cleaned_text, changed) where numeric-looking tokens are de-OCR'd."""
    changed = False
    out = []
    for token in re.split(r'(\s+)', text or ''):
        if token.strip():
            fixed, was = _clean_numeric_token(token)
            changed = changed or was
            out.append(fixed)
        else:
            out.append(token)
    return ''.join(out), changed


def split_tags(text):
    """{'20': 'value text', '31C': ..., ...}; the first occurrence wins, continued narratives are joined."""
    tags = {}
    current = None
    buffer = []

    def store():
        value = '\n'.join(buffer).strip()
        if not current:
            return
        if current not in tags:
            tags[current] = value
        elif current in _CONTINUED_TAGS and value:
            tags[current] = f'{tags[current]}\n{value}'

    for line in (text or '').splitlines():
        if _MESSAGE_END.match(line):
            store()
            current, buffer = None, []
            continue
        match = _TAG_RAW.match(line) or _TAG_PRINT.match(line)
        if match:
            store()
            current = match.group(1) + (match.group(2) or '')
            buffer = []
            rest = match.group(3).strip()
            if _TAG_RAW.match(line) and rest:
                buffer.append(rest)
            elif rest and re.search(r'\d', rest) and not re.search(r'[a-z]{4,}', rest):
                # printed form usually has the label on the tag line; keep it only if it holds data
                buffer.append(rest)
            continue
        if current and not _PAGE_FOOTER.match(line):
            buffer.append(line)
    store()
    return tags


def _party_name(block):
    """First line of a party field, without the 'Name and Address:' label of bank print-outs."""
    for line in (block or '').splitlines():
        name = re.sub(r'^name\s+and\s+address\s*:?\s*', '', line.strip(), flags=re.I)
        if name:
            return name
    return ''


def _narrative(block):
    """Free text without the lone dots that banks use as blank lines."""
    return '\n'.join(line.strip() for line in (block or '').splitlines() if line.strip(' .'))


def _first_swift_date(text):
    """First YYMMDD in the text (OCR cleaned) -> (date, ocr_fixed)."""
    for token in re.findall(r"[0-9OoSsIl|!'t]{6,8}", text or ''):
        fixed, changed = _clean_numeric_token(token)
        fixed = re.sub(r'\D', '', fixed)
        if len(fixed) == 6:
            parsed = parse_date(fixed)
            if parsed:
                return parsed, changed
    parsed = parse_date(text or '')
    return parsed, False


def _amount(text):
    """SWIFT amounts use a decimal comma: '1169,44' -> 1169.44."""
    match = re.search(r'(?:amount\s*:?\s*)?([0-9OoSsIl][0-9OoSsIl.,]*[,.]\d{1,2})\b', text or '', re.I)
    if not match:
        match = re.search(r'([0-9OoSsIl]{1,12}),', text or '')
    if not match:
        return None, False
    raw = match.group(1)
    fixed, changed = _clean_numeric_token(raw)
    fixed = fixed.replace('.', '').replace(',', '.') if ',' in fixed else fixed
    try:
        return float(fixed.rstrip('.')), changed
    except ValueError:
        return None, changed


def _pi_refs(text):
    """Proforma invoice numbers and dates listed in F45A, OCR tolerant."""
    compact = re.sub(r'\s+', '', text or '')
    refs = []
    pattern = re.compile(
        r'([A-Z]{2,8})/[Pp][IiLl1|]/(\d{2}-\d{2})/([0-9OoSsIl]{3,8})'
        r'(?:D[A-Za-z]{2,3}D:?([0-9OoSsIl|]{1,2}[/.\-][0-9OoSsIl|]{1,2}[/.\-][0-9OoSsIl|t]{2,4}))?'
    )
    for match in pattern.finditer(compact):
        number_part, _c1 = _clean_numeric_token(match.group(3))
        ref = f'{match.group(1)}/PI/{match.group(2)}/{number_part}'
        date_value = None
        if match.group(4):
            fixed_date = ''.join(_DIGIT_MAP.get(ch, ch) for ch in match.group(4))
            date_value = parse_date(fixed_date)
        refs.append({'number': ref, 'date': date_value.isoformat() if date_value else False})
    return refs


def parse_swift(text):
    """Return {'message_type': '700'|'707'|False, 'fields': {key: {'value', 'raw', 'ocr_fixed'}}}."""
    tags = split_tags(text)
    message_type = False
    head = (text or '')[:2000]
    if re.search(r'\b(?:MT|fin\.?)\s?707\b', head, re.I):
        message_type = '707'
    elif re.search(r'\b(?:MT|fin\.?)\s?700\b', head, re.I) or '20' in tags and '32B' in tags:
        message_type = '700'
    fields = {}

    def put(key, value, raw, ocr_fixed=False):
        if value in (None, '', [], False):
            return
        fields[key] = {'value': value, 'raw': (raw or '').strip()[:600], 'ocr_fixed': bool(ocr_fixed)}

    if '20' in tags:
        first = (tags['20'].split() or [''])[0]
        if re.fullmatch(r'[A-Z0-9/\-]{4,35}', first) and (
            re.search(r'[A-Z]{2}', first) or re.fullmatch(r'\d{6,}(?:[/\-][A-Z0-9]{1,6})+', first)
        ):
            put('lc_number', first, tags['20'])          # alphanumeric bank reference
        else:
            cleaned, changed = ocr_digits(tags['20'])
            match = re.search(r'\d{6,20}', cleaned)
            put('lc_number', match.group(0) if match else '', tags['20'], changed)
    if '31C' in tags:
        value, changed = _first_swift_date(tags['31C'])
        put('issue_date', value.isoformat() if value else '', tags['31C'], changed)
    if '31D' in tags:
        date_text = tags['31D']
        date_match = re.search(r'date\s*:?\s*(\S+)', date_text, re.I)
        value, changed = _first_swift_date(date_match.group(1) if date_match else date_text)
        put('expiry_date', value.isoformat() if value else '', tags['31D'], changed)
        place = re.search(r'place\s*:?\s*([A-Za-z][A-Za-z ,.]+)', date_text, re.I)
        if place:
            put('expiry_place', place.group(1).strip(), tags['31D'])
    if '32B' in tags:
        block = tags['32B']
        currency = re.search(r'(?<![A-Z])(USD|EUR|GBP|CNY|JPY|INR|HKD|SGD|AED|CHF|BDT)', block.upper())
        put('currency', currency.group(1) if currency else '', block)
        amount_block = block.split('Amount', 1)[-1] if 'Amount' in block else block
        value, changed = _amount(re.sub(r'^\s*[A-Z]{3}(?=\d)', '', amount_block.strip()))
        put('amount', value, block, changed)
    if '39A' in tags:
        cleaned, changed = ocr_digits(tags['39A'])
        match = re.search(r'(\d{1,2})\s*/\s*(\d{1,2})', cleaned)
        put('tolerance', f'{int(match.group(1))}/{int(match.group(2))}' if match else '', tags['39A'], changed)
    for tag, key in (('43P', 'partial_shipment'), ('43T', 'transhipment')):
        if tag in tags:
            upper = tags[tag].upper()
            value = 'not_allowed' if 'NOT' in upper else ('allowed' if 'ALLOW' in upper else
                                                         ('conditional' if 'COND' in upper else ''))
            put(key, value, tags[tag])
    if '44C' in tags:
        value, changed = _first_swift_date(tags['44C'])
        put('latest_shipment_date', value.isoformat() if value else '', tags['44C'], changed)
    goods = tags.get('45A') or tags.get('45B') or ''
    if goods:
        cleaned, changed = ocr_digits(goods)
        anchor = re.search(r'h\.?\s*s\.?\s*code', cleaned, re.I)
        if anchor:
            window = cleaned[anchor.end():anchor.end() + 300]
            stop = re.search(r'[A-Z]{4,}', window)
            hs_text = window[:stop.start()] if stop else window
        else:
            hs_text = cleaned
        hs_codes = [c for c in find_hs_codes(hs_text) if len(c) >= 8]
        put('hs_codes', ', '.join(f'{c[:4]}.{c[4:6]}.{c[6:8]}' for c in hs_codes), goods, changed)
        refs = _pi_refs(goods)
        put('pi_refs', '; '.join(f"{r['number']}@{r['date'] or ''}" for r in refs), goods, True)
        total = re.search(r'TOTAL\s*VALUE\s*:?\s*([A-Z]{3})?\s*([0-9OoSsIl][0-9OoSsIl.,]*)', goods, re.I)
        if total:
            fixed, chg = _clean_numeric_token(total.group(2))
            fixed = fixed.replace(',', '')
            try:
                put('goods_total', float(fixed.rstrip('.')), total.group(0), chg)
            except ValueError:
                pass
    conditions = '\n'.join(tags.get(t, '') for t in ('47A', '47B', '46A'))
    if conditions:
        match = re.search(r'BIN\s*(?:NO\.?|NUMBER)?\s*:?\s*([0-9OoSsIl][0-9OoSsIl\- ]{8,20}[0-9OoSsIl])', conditions, re.I)
        if match:
            raw = re.sub(r'\s+', '', match.group(1))
            fixed, changed = _clean_numeric_token(raw)
            put('bin', fixed, match.group(0), changed)
        match = re.search(r'EXPORT\s*(?:SC\s*/\s*LC|L\s*/?\s*C|SC|CONTRACT)\s*NO\.?\s*:?\s*([A-Z0-9][A-Z0-9\-/ ]{4,30}?)\s*(?:DATE|DT|,|$)',
                          conditions, re.I | re.M)
        if match:
            put('export_lc', re.sub(r'\s+', ' ', match.group(1)).strip(), match.group(0))
    for tag, key in (('59', 'beneficiary'), ('50', 'applicant')):
        put(key, _party_name(tags.get(tag)), tags.get(tag))
    for tag, key in (
        ('42C', 'drafts'), ('44E', 'port_of_loading'), ('44F', 'port_of_discharge'), ('45A', 'goods_description'),
        ('46A', 'required_documents'), ('47A', 'conditions'), ('71D', 'charges'),
    ):
        put(key, _narrative(tags.get(tag)), tags.get(tag))
    match = re.search(r'\b(%s)\b' % '|'.join(_INCOTERMS), goods.upper())
    if match:
        put('incoterm', match.group(1), match.group(0))
    match = re.search(r'\d{1,3}', tags.get('48', ''))
    if match:
        put('presentation_days', int(match.group(0)), tags['48'])
    if '26E' in tags:
        cleaned, changed = ocr_digits(tags['26E'])
        match = re.search(r'\d+', cleaned)
        put('amendment_number', match.group(0) if match else '', tags['26E'], changed)
    if '30' in tags:
        value, changed = _first_swift_date(tags['30'])
        put('amendment_date', value.isoformat() if value else '', tags['30'], changed)
    return {'message_type': message_type, 'fields': fields, 'tags': sorted(tags)}


_DOCUMENT_NAMES = (
    ('COMMERCIAL INVOICE', 'Commercial Invoice'),
    ('CERTIFICATE OF INSPECTION', 'Inspection Certificate'),
    ('INSPECTION CERTIFICATE', 'Inspection Certificate'),
    ('CERTIFICATE OF ORIGIN', 'Certificate of Origin'),
    ('INSURANCE', 'Insurance Certificate'),
    ('BENEFICIARY', 'Beneficiary Certificate'),
    ('PACKING', 'Packing List'),
    ('AIRWAYBILL', 'Air Waybill'),
    ('AIR WAYBILL', 'Air Waybill'),
    ('AIRWAY BILL', 'Air Waybill'),
    ('BILL OF LADING', 'Bill of Lading'),
    ('BILLS OF LADING', 'Bill of Lading'),
    ('CARGO RECEIPT', 'Cargo Receipt'),
    ('TRUCK RECEIPT', 'Truck Receipt'),
    ('DELIVERY CHALLAN', 'Delivery Challan'),
)
_COPY_WORDS = {'DUPLICATE': 2, 'TRIPLICATE': 3, 'QUADRUPLICATE': 4, 'FULL SET': 3}


def _document_counts(clause):
    """(originals, copies) asked by a clause; one original when the clause gives no number."""
    match = re.search(r'\b(\d{1,2})\s*-?\s*FOLD\b|\bIN\s+(\d{1,2})\s+(?:ORIGINALS?|COPIES)\b', clause)
    originals = int(match.group(1) or match.group(2)) if match else next(
        (count for word, count in _COPY_WORDS.items() if word in clause), 1)
    if re.match(r'(?:\d+\s*[.)]\s*)?COPY OF\b', clause):
        return 0, 1
    return originals, 0


def split_required_documents(text):
    """Split F46A into its documents: [{'name', 'original_count', 'copy_count', 'clause'}]."""
    clauses, current = [], []
    for line in (text or '').splitlines():
        # A numbered or '+' line starts a new document; 'P.O. BOX 1230' or '12, STREET' does not.
        if current and re.match(r'^\s*(?:\d{1,2}\s*[.)]\s*[A-Z+]|\+)', line):
            clauses.append(current)
            current = []
        if line.strip(' .'):
            current.append(line.strip())
    if current:
        clauses.append(current)
    documents = []
    for lines in clauses:
        clause = '\n'.join(lines)
        flat = ' '.join(lines).upper()
        found = [(flat.find(keyword), name) for keyword, name in _DOCUMENT_NAMES if keyword in flat]
        title = re.sub(r'^(?:\d{1,2}\s*[.)]|\+)\s*', '', lines[0])[:60]
        originals, copies = _document_counts(flat)
        documents.append({
            'name': min(found)[1] if found else title,
            'original_count': originals,
            'copy_count': copies,
            'clause': clause,
        })
    return documents
