"""Default, rule-based extraction configuration.

Everything the extractor "knows" lives here as plain data: column synonyms,
document-type keywords, header-field regexes and stop/ignore patterns.
A supplier-specific template (``lc.doc.template.config``) is a JSON object with
the same keys; it is deep-merged over these defaults, so supporting a new file
layout normally means adding a template, not writing code.
"""

import copy

DEFAULT_CONFIG = {
    # Logical column -> header synonyms (lower-case, matched as whole phrases).
    'columns': {
        'sno': ['s.no', 's.no.', 'sl', 'sl.', 'sl no', 'sl. no', 'sl.no', 's/n', 'sn', 'no.', 'item no', 'serial'],
        'description': [
            'description', 'product name', 'product', 'item', 'item description',
            'description of goods', 'goods description', 'particulars', 'commodity', 'article',
        ],
        'spec': ['size', 'specification', 'spec', 'dimension'],
        'hs_code': ['hs code', 'hsn code', 'h.s code', 'h.s. code', 'hs', 'hsn', 'h.s.code', 'tariff code'],
        'qty': ['qty', 'quantity', 'total qty', 'qty (pcs)', 'quantity (pcs)', 'qnty', "q'ty", 'pcs'],
        'uom': ['unit', 'uom', 'u/m', 'unit of measure'],
        'price_unit': ['price', 'unit price', 'rate', 'u/price', 'unit rate', 'price/unit', 'unit cost', 'fob price', 'unit value'],
        'amount': ['total', 'amount', 'total amount', 'value', 'total value', 'line total', 'total price', 'amount (usd)', 'total (usd)'],
        'cartons': ['ctn', 'ctns', 'carton', 'cartons', 'no of ctn', 'no. of cartons', 'packages', 'pkgs'],
        'net_weight': ['n.w', 'n.w.', 'net weight', 'net wt', 'nw', 'n.wt'],
        'gross_weight': ['g.w', 'g.w.', 'gross weight', 'gross wt', 'gw', 'g.wt'],
    },
    # Ambiguous header words: only used after the specific synonyms, for the first listed
    # column that is still free (e.g. 'Item' + 'Description' -> Item is the serial number).
    'weak_synonyms': {
        'item': ['description', 'sno'],
        'product': ['description'],
        'article': ['description'],
        'no.': ['sno'],
        'sn': ['sno'],
        'value': ['amount'],
        'pcs': ['qty', 'uom'],
        'unit': ['uom'],
    },
    # Columns that must hold a number for a line to start a new table row.
    'row_start_columns': ['qty'],
    'min_header_hits': 3,
    # A row whose first text matches one of these ends the item table.
    'stop_keywords': ['total', 'grand total', 'sub total', 'subtotal', 'weight', 'amount in words',
                      'in words', 'say ', 'discount', 'remarks'],
    # Lines matching these regexes are ignored (page headers/footers).
    'ignore_patterns': [
        r'page\s+\d+\s+of\s+\d+', r'system-?\s*generated', r'^works\b',
        r'^\(?[A-Z]{2,8}/(?:PI|CI|INV|PL|DC)/[\w\-]+/\d+\s+DT\b',
    ],
    'uom_words': ['pcs', 'pc', 'nos', 'no', 'set', 'sets', 'kg', 'kgs', 'yds', 'yd', 'yard', 'yards', 'mtr', 'mtrs',
                  'meter', 'meters', 'roll', 'rolls', 'dzn', 'dozen', 'gross', 'ltr', 'cone', 'cones', 'pair', 'pairs',
                  'box', 'ctn', 'lbs', 'lb', 'sqm', 'sqft'],
    'currency_words': ['usd', 'eur', 'gbp', 'cny', 'rmb', 'inr', 'bdt', 'jpy', 'hkd'],
    'number_format': 'auto',
    # Header (document-level) fields: list of regexes, first capture group wins.
    'header_fields': {
        'doc_number': [
            r'\(?\b([A-Z]{2,8}/(?:PI|CI|INV|PL|DC)/[\w\-]+/\d{3,})\b',
            r'(?:proforma\s+invoice|commercial\s+invoice|invoice|packing\s+list|challan|p\.?i\.?)\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-\.]{3,})',
        ],
        'doc_date': [
            r'\bDT\s*[:\-]*\s*(\d{1,2}[\s\-/\.][A-Za-z]{3,9}[\s\-/\.]\d{2,4})',
            r'\bDT\s*[:\-]*\s*(\d{1,2}[\-/\.]\d{1,2}[\-/\.]\d{2,4})',
            r'(?:invoice|pi|document)?\s*date\s*[:\-]\s*(\d{1,2}[\s\-/\.](?:[A-Za-z]{3,9}|\d{1,2})[\s\-/\.]\d{2,4})',
        ],
        'bin': [
            r'\bBIN[^:\n]{0,30}:[ \t]*([0-9][0-9\-]{8,18}[0-9])',
            r'\bBIN[^:\n]{0,30}[:.]?[ \t]*([0-9OoSs][0-9OoSs\- \t]{8,18}[0-9OoSs])',
        ],
        'lc_number': [
            r'\bF?20\s*:\s*(?:Documentary\s+Credit\s+Number\s*)?([0-9]{6,20}(?:-[A-Z0-9]{1,4}\b)?)',
            r'(?:B\.?T\.?B\.?\s*)?L/?C\s*(?:No\.?|Number|#)\s*[:\-.]?\s*([0-9]{6,20}(?:-[A-Z0-9]{1,4}\b)?)',
        ],
        'currency': [r'\b(USD|EUR|GBP|CNY|RMB|INR|BDT|JPY|HKD)\b'],
    },
    # Free-standing HS codes anywhere in a "H.S" paragraph of the document header.
    'hs_list_anchor': r'h\.?\s*s\.?\s*code',
    'hs_list_window': 600,
    # Document type detection keywords (score = number of hits, first match tie-break).
    'doc_type_keywords': {
        'pi': ['proforma invoice', 'pro-forma invoice', 'pro forma invoice'],
        'ci': ['commercial invoice'],
        'pl': ['packing list', 'packing-list', 'weight list'],
        'challan': ['delivery challan', 'challan no'],
        'be': ['bill of entry', 'asycuda', 'b/e no'],
        'bl_awb': ['bill of lading', 'air waybill', 'airway bill', 'house bill'],
        'lc': ['issue of a documentary credit', 'mt700', 'fin.700', 'fin 700', 'f20:', 'f45a:', ':45a:', ':32b:'],
        'lc_amend': ['amendment to a documentary credit', 'mt707', 'fin.707', 'fin 707', 'f26e:', ':26e:'],
        'ud': ['utilization declaration', 'utilisation declaration', 'u.d. no', 'ud no'],
    },
    # Summary rows below the table, used to read goods subtotal / grand total / charges.
    'summary_total_keywords': ['total', 'grand total', 'net total', 'total amount', 'invoice total'],
    'charge_keywords': ['freight', 'documentation charge', 'documentation charges', 'btb l/c charges',
                        'bank charge', 'insurance', 'handling charge', 'packing charge', 'courier'],
    # PDF geometry
    'line_tolerance': 3.0,
    'column_boundaries': {},  # optional {"qty": [x0, x1], ...} in PDF points
}

DOC_TYPES_WITH_PRICE = ('pi', 'ci')


def merge_config(base, override):
    """Deep-merge ``override`` into a copy of ``base`` (dicts merged, everything else replaced)."""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_config(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def build_config(override=None):
    return merge_config(DEFAULT_CONFIG, override or {})
