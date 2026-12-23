"""Garments packing list reader (rule based): cartons in rows, sizes in columns.

Works on the common line-and-cell structure of ``readers``, so PDF, XLSX, XLS and CSV share one
parser. Every row is checked against its own Total column; a row that does not add up is reported,
never corrected silently.
"""

import re

from .normalize import parse_number

# Column key -> accepted header labels (lower case, without dots).
_COLUMNS = {
    'carton': ('carton', 'cartons', 'carton no', 'carton nos', 'ctn no', 'ctn nos', 'ctn', 'ctn #', 'carton #', 'box no'),
    'carton_count': ('no of ctn', 'no of ctns', 'no of cartons', 'total ctn', 'total ctns', 'total cartons', 'ctn qty'),
    'country_group': ('country group', 'country', 'countries', 'destination', 'dest'),
    'color': ('color', 'colour', 'color code', 'colour code', 'color name', 'colour name'),
    'gsp': ('gsp',),
    'sub_order': ('sub-order', 'sub order', 'sub po', 'po', 'po no', 'po number', 'po #', 'order no'),
    'per_carton': ('pcs/ctn', 'pcs per ctn', 'pcs per carton', 'qty/ctn', 'qty per ctn', 'qty per carton'),
    'total': ('total', 'total qty', 'total pcs', 'total quantity', 'qty', 'quantity', 'pcs'),
    # Recognised so that they are never mistaken for a size.
    'ignored': ('length', 'style', 'style no', 'article', 'article no', 'description', 'item', 'sl', 'sl no', 'net wt',
                'gross wt', 'net weight', 'gross weight', 'n/w', 'g/w', 'nw', 'gw', 'cbm', 'measurement', 'remarks'),
}
_LABELS = {label: key for key, labels in _COLUMNS.items() for label in labels}
_SIZE = re.compile(
    r'(?:\d?X{0,4}[SL]|\d?XS|M|S/M|M/L|L/XL|\d{1,3}(?:[/\-]\d{1,3})?[A-Z]?|ONE\s?SIZE|FREE(?:\s?SIZE)?|O/?S)', re.I)
_CARTON_RANGE = re.compile(r'(\d{1,5})(?:\s*(?:-|–|to|~)\s*(\d{1,5}))?', re.I)
_PAGE_NUMBER = re.compile(r'\s*(?:page\s*)?\d+\s*(?:/|of)\s*\d+\s*', re.I)
_WORD_GAP = 5.0  # points between the words of one PDF header label


def _phrases(line, is_pdf):
    """Join the words of a header label; a spreadsheet cell already holds the whole label."""
    phrases = []
    for cell in line['cells']:
        if is_pdf and phrases and cell['x0'] - phrases[-1]['x1'] < _WORD_GAP:
            phrases[-1] = {**phrases[-1], 'x1': cell['x1'], 'text': f"{phrases[-1]['text']} {cell['text']}"}
        else:
            phrases.append({'x0': cell['x0'], 'x1': cell['x1'], 'text': cell['text']})
    return phrases


def _match_columns(line, is_pdf):
    """Columns of a table header, or None when the line is not one."""
    columns = []
    for phrase in _phrases(line, is_pdf):
        label = re.sub(r'\s+', ' ', phrase['text'].replace('.', '').strip().lower())
        key = _LABELS.get(label)
        if not key and _SIZE.fullmatch(phrase['text'].strip()):
            key = 'size'
        if key:
            columns.append({**phrase, 'key': key, 'text': phrase['text'].strip()})
    keys = [column['key'] for column in columns]
    # "Total 45 85 45" looks like numeric sizes: a real header also names another column.
    if {'size', 'total'} < set(keys):
        return columns
    return None


def _assign(cell, columns):
    """Column of a cell: the one it overlaps, otherwise the nearest one."""
    overlapping = [c for c in columns if cell['x0'] <= c['x1'] and cell['x1'] >= c['x0']]
    center = (cell['x0'] + cell['x1']) / 2
    return min(overlapping or columns, key=lambda c: abs((c['x0'] + c['x1']) / 2 - center))


def _read_row(line, columns):
    row = {'sizes': {}, 'text': line['text']}
    for cell in line['cells']:
        column = _assign(cell, columns)
        if column['key'] == 'size':
            quantity = parse_number(cell['text'])
            if quantity:
                row['sizes'][column['text']] = row['sizes'].get(column['text'], 0.0) + quantity
        elif column['key'] != 'ignored':
            row[column['key']] = f"{row[column['key']]} {cell['text']}" if column['key'] in row else cell['text']
    return row


def _finish_row(row, previous, warnings):
    """Add the carton range and turn the quantities into quantities per carton."""
    match = _CARTON_RANGE.fullmatch((row.get('carton') or '').strip())
    if match:
        carton_from = int(match.group(1))
        carton_to = int(match.group(2) or carton_from)
    elif previous and not row.get('carton'):
        # Merged carton cell of a mixed carton: the number is written on its first row only.
        carton_from, carton_to = previous['carton_from'], previous['carton_to']
    else:
        return None
    carton_count = carton_to - carton_from + 1
    if carton_count < 1:
        warnings.append(f'Carton range not understood: {row["text"]}')
        return None
    packed = sum(row['sizes'].values())
    total = parse_number(row.get('total') or '')
    is_ambiguous = False
    if total is not None and abs(packed * carton_count - total) > 0.001:
        if abs(packed - total) > 0.001:
            warnings.append(f'Carton {carton_from}: sizes add up to {packed:g}, but the row shows {total:g}.')
        else:
            # "1-3 ... 40": 40 pcs in each carton, or in the three cartons together.
            is_ambiguous = parse_number(row.get('per_carton') or '') != packed
    return {
        'carton_from': carton_from,
        'carton_to': carton_to,
        'country_group': row.get('country_group') or '',
        'color': row.get('color') or '',
        'gsp': row.get('gsp') or '',
        'sub_order': row.get('sub_order') or '',
        'sizes': row['sizes'],
        'is_ambiguous': is_ambiguous,
    }


def _get_total(rows):
    return sum(sum(row['sizes'].values()) * (row['carton_to'] - row['carton_from'] + 1) for row in rows)


def _resolve_ambiguous_rows(rows, printed_total, warnings):
    """Let the printed grand total decide whether carton ranges show quantities per carton or per range."""
    ambiguous = [row for row in rows if row.pop('is_ambiguous')]
    if not ambiguous or (printed_total and abs(_get_total(rows) - printed_total) < 0.001):
        return
    divided = [
        {size: quantity / (row['carton_to'] - row['carton_from'] + 1) for size, quantity in row['sizes'].items()}
        for row in ambiguous]
    range_total = _get_total(rows) - _get_total(ambiguous) + sum(sum(row['sizes'].values()) for row in ambiguous)
    is_whole = all(quantity % 1 == 0 for sizes in divided for quantity in sizes.values())
    if is_whole and printed_total and abs(range_total - printed_total) < 0.001:
        for row, sizes in zip(ambiguous, divided):
            row['sizes'] = sizes
    else:
        warnings.append('Carton ranges were read as quantities per carton. Check the packed quantity.')


def _find_number(pattern, text):
    match = re.search(pattern, text, re.I)
    return (parse_number(match.group(1)) or 0.0) if match else 0.0


def parse_packing_list(document):
    """Return {'rows', 'sizes', 'total_qty', 'net_weight', 'gross_weight', 'cbm', 'dimensions', 'text', 'warnings'}.

    ``total_qty`` is the total printed on the document (0 when there is none). Quantities of the rows
    are per carton.
    """
    is_pdf = document['kind'] == 'pdf'
    warnings, rows, sizes = list(document['warnings']), [], []
    columns, printed_total = None, 0.0
    for line in document['lines']:
        header = _match_columns(line, is_pdf)
        if header:
            # A later table without a carton column is the summary: its quantities are already counted.
            columns = header if any(column['key'] == 'carton' for column in header) else None
            sizes += [c['text'] for c in columns or () if c['key'] == 'size' and c['text'] not in sizes]
            continue
        if not columns or _PAGE_NUMBER.fullmatch(line['text']):
            continue
        row = _read_row(line, columns)
        is_total_row = bool(re.match(r'\s*(?:grand\s+)?total\b', line['text'], re.I))
        if is_total_row or (not row.get('carton') and not row['sizes']):
            if set(row) <= {'sizes', 'text', 'total', 'carton'} and row.get('total'):
                printed_total = parse_number(row['total']) or printed_total
            if is_total_row:
                columns = None
            continue
        if row['sizes']:
            finished = _finish_row(row, rows[-1] if rows else None, warnings)
            if finished:
                rows.append(finished)
    text = '\n'.join(line['text'] for line in document['lines'])
    _resolve_ambiguous_rows(rows, printed_total, warnings)
    read_total = _get_total(rows)
    if rows and printed_total and abs(printed_total - read_total) > 0.001:
        warnings.append(f'{read_total:g} pcs were read, but the packing list shows {printed_total:g} in total.')
    dimensions = re.search(r'(\d{1,3}(?:\.\d+)?)\s*[x*×]\s*(\d{1,3}(?:\.\d+)?)\s*[x*×]\s*(\d{1,3}(?:\.\d+)?)', text, re.I)
    return {
        'rows': rows,
        'sizes': sizes,
        'total_qty': printed_total,
        'net_weight': _find_number(r'\bnet\b[^\d\n]{0,25}([\d.,]*\d)\s*kg', text),
        'gross_weight': _find_number(r'\bgross\b[^\d\n]{0,25}([\d.,]*\d)\s*kg', text),
        'cbm': _find_number(r'\bcbm\b[^\d\n]{0,15}([\d.,]*\d)', text),
        'dimensions': tuple(float(value) for value in dimensions.groups()) if dimensions else (),
        'text': text,
        'warnings': warnings,
    }
