"""Rule-based item-table extraction from positioned cells (PDF words or spreadsheet cells).

Algorithm (no statistics / no AI):
1. Find the header line: the first line where >= ``min_header_hits`` distinct logical columns
   are recognised through the synonym lists in the configuration.
2. Derive column ranges from header positions (midpoints between header centres), unless the
   template fixes them via ``column_boundaries``.
3. Walk the following lines. A line whose ``row_start_columns`` hold numbers starts a new item;
   other lines are continuation text (size, GSM, colour...) or the UoM/currency printed below.
4. The first line starting with a stop keyword ends the table; the lines after it are scanned
   for subtotal / grand total / charges.
"""

import re

from .normalize import extract_spec, find_hs_codes, normalize_hs, parse_number

NUMERIC_COLUMNS = ('qty', 'price_unit', 'amount', 'cartons', 'net_weight', 'gross_weight')


def _norm(text):
    return re.sub(r'\s+', ' ', re.sub(r'[\[\]{}:*]', '', (text or '').lower())).strip()


def _strip_punct(text):
    return re.sub(r'[^a-z0-9 ]+', '', text).strip()


def _synonym_index(config):
    weak = {_norm(w) for w in (config.get('weak_synonyms') or {})}
    index = []
    for column, synonyms in (config.get('columns') or {}).items():
        for synonym in synonyms:
            key = _norm(synonym)
            if key in weak:
                continue
            index.append((key, _strip_punct(key), column))
    # Longest phrases first so 'unit price' wins over 'price', 'total qty' over 'total'.
    index.sort(key=lambda item: -len(item[0]))
    return index


def _weak_index(config):
    return [(_norm(word), _strip_punct(_norm(word)), columns)
            for word, columns in (config.get('weak_synonyms') or {}).items()]


def match_header(line, config, synonym_index=None, max_span=4):
    """Return {column: {'x0','x1'}} for the columns recognised in ``line``.

    PDF headers are made of separate words, so phrases of up to ``max_span`` consecutive
    words are tried; spreadsheet cells are complete headers (``max_span=1``).
    """
    synonym_index = synonym_index or _synonym_index(config)
    cells = line['cells']
    used = set()
    found = {}
    # try phrases of up to max_span consecutive cells, longest first
    spans = []
    for i in range(len(cells)):
        for j in range(min(len(cells), i + max_span), i, -1):
            spans.append((i, j))
    spans.sort(key=lambda s: -(s[1] - s[0]))
    for i, j in spans:
        if any(k in used for k in range(i, j)):
            continue
        phrase = _norm(' '.join(c['text'] for c in cells[i:j]))
        variants = {phrase, _strip_punct(phrase)}
        no_paren = _norm(re.sub(r'\([^)]*\)', ' ', phrase))
        if no_paren:
            variants.update({no_paren, _strip_punct(no_paren)})
        single = j - i == 1
        for key, key_bare, column in synonym_index:
            if column in found:
                continue
            hit = key in variants or (key_bare and key_bare in variants)
            if not hit and single and key_bare:
                # a whole spreadsheet cell such as 'Unit Price (USD)' contains the synonym as words
                hit = any(re.search(r'(?<![a-z0-9])' + re.escape(key_bare) + r'(?![a-z0-9])', v)
                          for v in variants if v)
            if hit:
                found[column] = {'x0': cells[i]['x0'], 'x1': cells[j - 1]['x1']}
                used.update(range(i, j))
                break
    # second pass: ambiguous words go to the first of their columns still free
    for index, cell in enumerate(cells):
        if index in used:
            continue
        phrase = _norm(cell['text'])
        bare = _strip_punct(_norm(re.sub(r'\([^)]*\)', ' ', phrase)))
        for word, word_bare, columns in _weak_index(config):
            if phrase == word or bare == word_bare:
                free = next((c for c in columns if c not in found), None)
                if free:
                    found[free] = {'x0': cell['x0'], 'x1': cell['x1']}
                    used.add(index)
                break
    return found


def _boundaries(header_cols, overrides):
    ordered = sorted(header_cols.items(), key=lambda kv: (kv[1]['x0'] + kv[1]['x1']) / 2)
    centers = [(name, (pos['x0'] + pos['x1']) / 2) for name, pos in ordered]
    ranges = {}
    for idx, (name, center) in enumerate(centers):
        left = float('-inf') if idx == 0 else (centers[idx - 1][1] + center) / 2
        right = float('inf') if idx == len(centers) - 1 else (center + centers[idx + 1][1]) / 2
        ranges[name] = [left, right]
    for name, bounds in (overrides or {}).items():
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            ranges[name] = [float(bounds[0]), float(bounds[1])]
    return ranges


def _assign(line, ranges):
    buckets = {}
    for cell in line['cells']:
        center = (cell['x0'] + cell['x1']) / 2
        target = None
        for name, (left, right) in ranges.items():
            if left <= center < right:
                target = name
                break
        if target:
            buckets.setdefault(target, []).append(cell)
    return buckets


def _bucket_text(buckets, column):
    return ' '.join(c['text'] for c in buckets.get(column, [])).strip()


def _bucket_number(buckets, column, number_format):
    cells = buckets.get(column, [])
    if not cells:
        return None
    raw = [c.get('raw') for c in cells if isinstance(c.get('raw'), (int, float)) and not isinstance(c.get('raw'), bool)]
    if raw:
        return float(raw[0])
    joined = parse_number(' '.join(c['text'] for c in cells).replace(' ', ''), number_format)
    if joined is not None:
        return joined
    for cell in cells:
        value = parse_number(cell['text'], number_format)
        if value is not None:
            return value
    return None


def _matches_any(patterns, text):
    return any(re.search(p, text, re.IGNORECASE) for p in patterns or [])


def _starts_with_keyword(text, keywords):
    lowered = (text or '').strip().lower()
    return any(lowered.startswith(k) for k in keywords or [])


def extract_table(document, config):
    """Return dict(rows=[...], header_found=bool, summary={...}, warnings=[...])."""
    number_format = config.get('number_format') or 'auto'
    synonym_index = _synonym_index(config)
    min_hits = int(config.get('min_header_hits') or 3)
    row_start_cols = config.get('row_start_columns') or ['qty']
    uom_words = {w.lower() for w in config.get('uom_words') or []}
    currency_words = {w.lower() for w in config.get('currency_words') or []}
    lines = document['lines']

    ranges = None
    header_cols = None
    rows, warnings = [], []
    current = None
    table_ended = False
    after_table = []
    header_line_index = None

    for index, line in enumerate(lines):
        if _matches_any(config.get('ignore_patterns'), line['text']):
            continue
        header = match_header(line, config, synonym_index, max_span=1 if document['kind'] == 'sheet' else 4)
        if len(header) >= min_hits and ('qty' in header or 'amount' in header):
            if not table_ended or header_cols is None:
                header_cols = header
                ranges = _boundaries(header, config.get('column_boundaries'))
                header_line_index = header_line_index if header_line_index is not None else index
                current = None
                table_ended = False
                continue
        if ranges is None:
            continue
        if table_ended:
            after_table.append(line)
            continue

        buckets = _assign(line, ranges)
        first_text = line['cells'][0]['text'] if line['cells'] else ''
        numbers_present = all(_bucket_number(buckets, c, number_format) is not None for c in row_start_cols)
        sno_text = _bucket_text(buckets, 'sno')
        is_stop = _starts_with_keyword(line['text'], config.get('stop_keywords')) or (
            first_text and _starts_with_keyword(first_text, config.get('stop_keywords'))
            and not (sno_text and sno_text.isdigit())
        )
        if is_stop and not (sno_text and re.fullmatch(r'\d+', sno_text)):
            table_ended = True
            current = None
            after_table.append(line)
            continue

        has_anchor = (
            _bucket_number(buckets, 'amount', number_format) is not None
            or _bucket_number(buckets, 'price_unit', number_format) is not None
            or bool(re.fullmatch(r'\d{1,4}\.?', sno_text or ''))
            or bool(normalize_hs(_bucket_text(buckets, 'hs_code')))
        )
        if numbers_present and has_anchor:
            current = _new_row(line, buckets, number_format, uom_words, currency_words)
            rows.append(current)
            continue

        if current is None:
            continue
        # continuation line
        for cell in line['cells']:
            word = cell['text'].strip().lower().strip('.')
            if word in uom_words and not current.get('uom'):
                current['uom'] = cell['text'].strip().upper()
                cell['_used'] = True
            elif word in currency_words and not current.get('currency'):
                current['currency'] = cell['text'].strip().upper()
                cell['_used'] = True
        extra = ' '.join(c['text'] for c in line['cells'] if not c.pop('_used', False)).strip()
        if extra:
            current['details'].append(extra)
            current['raw'].append(line['text'])
        if not current.get('hs_code'):
            codes = find_hs_codes(extra)
            if codes:
                current['hs_code'] = codes[0]

    for row in rows:
        detail_text = ' '.join(row['details'])
        row['spec'] = extract_spec(f"{row['description']} {detail_text}")
        row['details'] = detail_text
        row['raw'] = '\n'.join(row['raw'])
        row['parse_ok'] = True
        qty, price, amount = row.get('qty'), row.get('price_unit'), row.get('amount')
        if qty and price is None and amount:
            row['price_unit'] = amount / qty
            row['price_derived'] = True
        elif qty and price is not None and amount is None:
            row['amount'] = qty * price
        elif qty and price is not None and amount is not None:
            tolerance = max(0.011, abs(amount) * 0.005)
            if abs(qty * price - amount) > tolerance:
                row['parse_ok'] = False
                row['warnings'].append(
                    f'Arithmetic check failed: {qty:g} x {price:g} = {qty * price:.2f}, document shows {amount:.2f}'
                )

    summary = _read_summary(after_table, ranges, config, number_format,
                            has_amount='amount' in (header_cols or {})) if ranges else {}
    if header_cols is None:
        warnings.append('No item table header (e.g. Description / Qty / Price / Total) was found.')
    elif not rows:
        warnings.append('Item table header found but no item rows could be read.')
    return {
        'rows': rows,
        'header_found': header_cols is not None,
        'columns': sorted(header_cols) if header_cols else [],
        'summary': summary,
        'warnings': warnings,
    }


def _new_row(line, buckets, number_format, uom_words, currency_words):
    description = _bucket_text(buckets, 'description')
    hs_text = _bucket_text(buckets, 'hs_code')
    hs_code = normalize_hs(hs_text) or (find_hs_codes(hs_text) or [''])[0]
    if not hs_code:
        codes = find_hs_codes(description)
        if codes:
            hs_code = codes[0]
            description = description.replace(codes[0], '').strip()
    uom = _bucket_text(buckets, 'uom')
    qty_text = _bucket_text(buckets, 'qty')
    if not uom:
        for word in re.findall(r'[A-Za-z]+', qty_text):
            if word.lower() in uom_words:
                uom = word
                break
    currency = ''
    for column in ('price_unit', 'amount'):
        for word in re.findall(r'[A-Za-z]+', _bucket_text(buckets, column)):
            if word.lower() in currency_words:
                currency = word
    row = {
        'page': line['page'],
        'top': line['top'],
        'sno': _bucket_text(buckets, 'sno'),
        'description': description or _bucket_text(buckets, 'spec'),
        'hs_code': hs_code,
        'qty': _bucket_number(buckets, 'qty', number_format),
        'uom': (uom or '').upper(),
        'price_unit': _bucket_number(buckets, 'price_unit', number_format),
        'amount': _bucket_number(buckets, 'amount', number_format),
        'cartons': _bucket_number(buckets, 'cartons', number_format),
        'net_weight': _bucket_number(buckets, 'net_weight', number_format),
        'gross_weight': _bucket_number(buckets, 'gross_weight', number_format),
        'currency': currency.upper(),
        'details': [],
        'raw': [line['text']],
        'warnings': [],
    }
    spec_text = _bucket_text(buckets, 'spec')
    if spec_text and spec_text != row['description']:
        row['details'].append(spec_text)
    return row


def _read_summary(lines, ranges, config, number_format, has_amount=True):
    total_keywords = [k.lower() for k in config.get('summary_total_keywords') or []]
    charge_keywords = [k.lower() for k in config.get('charge_keywords') or []]
    totals, charges = [], []
    for line in lines:
        lowered = line['text'].lower()
        buckets = _assign(line, ranges)
        amount = _bucket_number(buckets, 'amount', number_format) if has_amount else None
        qty = _bucket_number(buckets, 'qty', number_format)
        is_total = any(re.search(r'\b' + re.escape(k) + r'\b', lowered) for k in total_keywords)
        if not has_amount:
            if is_total and qty is not None:
                totals.append({'amount': None, 'qty': qty, 'text': line['text'], 'page': line['page']})
            continue
        if amount is None and is_total:
            # fall back to the right-most number on a total line
            for cell in reversed(line['cells']):
                amount = parse_number(cell['text'], number_format)
                if amount is not None:
                    break
        if is_total and amount is not None:
            totals.append({'amount': amount, 'qty': qty, 'text': line['text'], 'page': line['page']})
            continue
        if amount is not None:
            label = next((k for k in charge_keywords if k in lowered), None)
            if label:
                charges.append({'label': label, 'amount': amount, 'text': line['text']})
    summary = {'totals': totals, 'charges': charges}
    if totals:
        summary['goods_total'] = totals[0]['amount']
        summary['goods_total_qty'] = totals[0]['qty']
        summary['grand_total'] = totals[-1]['amount']
    return summary
