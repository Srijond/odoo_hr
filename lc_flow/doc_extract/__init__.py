"""LCFlow document extraction engine (pure Python, rule/template based, no AI).

Public API::

    from odoo.addons.lc_flow.doc_extract import extract
    result = extract(file_bytes, 'pi.pdf', template_config_dict)

The package has no Odoo imports so it can be unit-tested and reused stand-alone.
"""

import re

from .config import DEFAULT_CONFIG, build_config, merge_config  # noqa: F401
from .normalize import (  # noqa: F401
    compare_spec, extract_spec, find_hs_codes, format_hs, normalize_hs, parse_date, parse_number, text_key, tokens,
)
from .packing import parse_packing_list
from .readers import ExtractError, read_document  # noqa: F401
from .swift import (  # noqa: F401
    FIELD_LABELS as SWIFT_FIELD_LABELS, parse_swift, split_required_documents,
)
from .table import extract_table

ENGINE_VERSION = '2.0'
SWIFT_TYPES = ('lc', 'lc_amend')


def detect_doc_type(text, config):
    """The document title comes first: the type whose keyword appears earliest wins.

    A Commercial Invoice usually also mentions its Proforma Invoice further down, so counting
    keywords would misclassify it; position does not.
    """
    lowered = (text or '').lower()
    best, best_pos = 'other', None
    for doc_type, keywords in (config.get('doc_type_keywords') or {}).items():
        positions = [lowered.find(k) for k in keywords if lowered.find(k) >= 0]
        if positions and (best_pos is None or min(positions) < best_pos):
            best, best_pos = doc_type, min(positions)
    return best


def extract_header(text, config, scanned=False):
    header = {}
    for field, patterns in (config.get('header_fields') or {}).items():
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
            if match:
                header[field] = match.group(1).strip()
                break
    if header.get('doc_date'):
        parsed = parse_date(header['doc_date'])
        header['doc_date_parsed'] = parsed.isoformat() if parsed else False
    if header.get('bin'):
        cleaned = re.sub(r'\s+', '', header['bin'])
        if scanned:
            cleaned = cleaned.translate(str.maketrans({'O': '0', 'o': '0', 'S': '5', 's': '5'}))
        header['bin'] = cleaned
    if header.get('currency'):
        header['currency'] = header['currency'].upper().replace('RMB', 'CNY')
    anchor = config.get('hs_list_anchor')
    if anchor:
        match = re.search(anchor, text, re.IGNORECASE)
        if match:
            window = text[match.start(): match.start() + int(config.get('hs_list_window') or 600)]
            header['hs_codes'] = find_hs_codes(window)
    return header


def extract(data, filename, template_config=None, doc_type=None):
    """Extract header fields and item lines from a PDF/XLSX/XLS/CSV file.

    Returns::

        {
          'engine': '1.0', 'kind': 'pdf'|'sheet', 'scanned': bool,
          'doc_type': 'pi'|'ci'|'pl'|..., 'header': {...},
          'lines': [{'sno','description','spec','details','hs_code','qty','uom','price_unit',
                     'amount','currency','cartons','net_weight','gross_weight','page','raw',
                     'parse_ok','warnings'}],
          'summary': {'goods_total', 'grand_total', 'goods_total_qty', 'charges': [...]},
          'warnings': [str],
        }
    """
    config = build_config(template_config)
    document = read_document(data, filename, config)
    full_text = '\n'.join(line['text'] for line in document['lines'])
    detected = detect_doc_type(full_text, config)
    effective_type = doc_type or detected
    if effective_type in SWIFT_TYPES or (detected in SWIFT_TYPES and not doc_type):
        return _extract_swift(document, full_text, detected, effective_type)
    header = extract_header(full_text, config, scanned=document['scanned'])
    table = extract_table(document, config) if document['lines'] else {
        'rows': [], 'columns': [], 'summary': {}, 'warnings': [], 'header_found': False}
    warnings = list(document['warnings']) + list(table['warnings'])
    if not header.get('currency'):
        currencies = [r['currency'] for r in table['rows'] if r.get('currency')]
        if currencies:
            header['currency'] = currencies[0]
    summary = table['summary']
    rows = table['rows']
    line_total = round(sum(r['amount'] or 0.0 for r in rows), 2) if rows else 0.0
    summary['lines_total'] = line_total
    summary['lines_qty'] = round(sum(r['qty'] or 0.0 for r in rows), 4) if rows else 0.0
    goods_total = summary.get('goods_total')
    if goods_total is not None and rows and abs(goods_total - line_total) > max(0.02, goods_total * 0.001):
        warnings.append(
            f'Item lines add up to {line_total:,.2f} but the document total shows {goods_total:,.2f}. '
            'Some rows may not have been read.'
        )
    total_qty = summary.get('goods_total_qty')
    if total_qty and rows and abs(total_qty - summary['lines_qty']) > max(0.01, total_qty * 0.0001):
        warnings.append(
            f"Item quantities add up to {summary['lines_qty']:,.2f} but the document total shows {total_qty:,.2f}."
        )
    grand = summary.get('grand_total')
    if grand is not None and goods_total is not None and grand > goods_total:
        summary['charges_total'] = round(grand - goods_total, 2)
    return {
        'engine': ENGINE_VERSION,
        'kind': document['kind'],
        'scanned': document['scanned'],
        'no_text': document.get('no_text', False),
        'fields': {},
        'doc_type': doc_type or detected,
        'detected_doc_type': detected,
        'header': header,
        'lines': rows,
        'columns': table['columns'],
        'summary': summary,
        'warnings': warnings,
    }


def extract_packing_list(data, filename):
    """Read a size-wise garments packing list; see ``packing.parse_packing_list`` for the result."""
    return parse_packing_list(read_document(data, filename, build_config()))


def _extract_swift(document, full_text, detected, doc_type):
    """LC (MT700) / amendment (MT707): document-level fields only, no item table."""
    parsed = parse_swift(full_text) if full_text.strip() else {'message_type': False, 'fields': {}}
    warnings = list(document['warnings'])
    if full_text.strip() and not parsed['fields']:
        warnings.append('No SWIFT fields (F20, F32B, F45A ...) were recognised. Enter the values manually.')
    fields = parsed['fields']
    header = {
        'doc_number': (fields.get('lc_number') or {}).get('value') or False,
        'doc_date_parsed': (fields.get('issue_date') or fields.get('amendment_date') or {}).get('value') or False,
        'lc_number': (fields.get('lc_number') or {}).get('value') or False,
        'currency': (fields.get('currency') or {}).get('value') or False,
        'bin': (fields.get('bin') or {}).get('value') or False,
        'hs_codes': [normalize_hs(c) for c in ((fields.get('hs_codes') or {}).get('value') or '').split(',')
                     if normalize_hs(c)],
    }
    return {
        'engine': ENGINE_VERSION,
        'kind': document['kind'],
        'scanned': document['scanned'],
        'no_text': document.get('no_text', False),
        'doc_type': doc_type if doc_type in SWIFT_TYPES else (detected if detected in SWIFT_TYPES else 'lc'),
        'detected_doc_type': detected,
        'message_type': parsed['message_type'],
        'fields': fields,
        'header': header,
        'lines': [],
        'columns': [],
        'summary': {},
        'warnings': warnings,
    }
