"""File readers: turn PDF / XLSX / XLS / CSV bytes into a common line-and-cell structure.

Every reader returns a ``Document`` dict::

    {
        'kind': 'pdf' | 'sheet',
        'scanned': bool,             # PDF made from a scanner image (text comes from OCR)
        'warnings': [str],
        'meta': {...},
        'lines': [                   # reading order, all pages
            {'page': 1, 'top': 526.3, 'text': '1 ADDITIONAL TAG 48211000 ...',
             'cells': [{'x0': 44.3, 'x1': 48.1, 'text': '1'}, ...]},
        ],
    }

For spreadsheets each cell becomes one ``cell`` with ``x0 = column index`` so the same
column-geometry table parser works for both PDFs and sheets.
"""

import csv
import io
import os
import re

SCANNER_HINTS = re.compile(r'scan|canon|epson|fujitsu|brother|kyocera|ricoh|xerox|naps2|camscanner|ij scan', re.I)


class ExtractError(Exception):
    """Raised for unreadable / unsupported files (message is shown to the user)."""


def read_document(data, filename, config):
    ext = os.path.splitext(filename or '')[1].lower()
    if ext == '.pdf' or data[:5] == b'%PDF-':
        return _read_pdf(data, config)
    if ext in ('.xlsx', '.xlsm'):
        return _read_xlsx(data)
    if ext == '.xls':
        return _read_xls(data)
    if ext in ('.csv', '.txt'):
        return _read_csv(data)
    raise ExtractError(f'Unsupported file type "{ext or "?"}". Upload PDF, XLSX, XLS or CSV.')


# --------------------------------------------------------------------------- PDF
def _read_pdf(data, config):
    try:
        import pdfplumber  # noqa: PLC0415 - optional dependency
    except ImportError as exc:
        raise ExtractError(
            'Python package "pdfplumber" is required to read PDF files. '
            'Install it in the Odoo environment: pip install pdfplumber'
        ) from exc

    tolerance = float(config.get('line_tolerance') or 3.0)
    lines, warnings = [], []
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - any parser failure is a user-facing error
        raise ExtractError(f'Could not open PDF: {exc}') from exc
    with pdf:
        meta = {k: str(v) for k, v in (pdf.metadata or {}).items() if isinstance(v, (str, int, float))}
        producer = f"{meta.get('Creator', '')} {meta.get('Producer', '')}"
        scanned = bool(SCANNER_HINTS.search(producer))
        text_pages = 0
        for page_no, page in enumerate(pdf.pages, start=1):
            words = [
                w for w in page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
                if w.get('upright', True) and w['text'].strip()
            ]
            if words:
                text_pages += 1
            elif page.images:
                scanned = True
            for line in _cluster_lines(words, tolerance):
                line['page'] = page_no
                lines.append(line)
    no_text = not text_pages
    if no_text:
        scanned = True
        warnings.append('Image-only scan without a text layer: nothing can be read automatically. '
                        'Enter the key values in "Values to Confirm", or turn on "Searchable PDF / OCR" on the scanner.')
    elif scanned:
        warnings.append('Scanned PDF: text comes from the scanner OCR layer and may contain misread characters. '
                        'Verify highlighted values against the original page.')
    return {'kind': 'pdf', 'scanned': scanned, 'no_text': no_text, 'warnings': warnings, 'meta': meta, 'lines': lines}


def _cluster_lines(words, tolerance):
    """Group words into visual lines by their vertical position."""
    rows = []
    for word in sorted(words, key=lambda w: (round(w['top'], 1), w['x0'])):
        cell = {'x0': float(word['x0']), 'x1': float(word['x1']), 'text': word['text'].strip()}
        top = float(word['top'])
        if rows and abs(rows[-1]['top'] - top) <= tolerance:
            row = rows[-1]
            row['cells'].append(cell)
            row['_tops'].append(top)
            row['top'] = sum(row['_tops']) / len(row['_tops'])
        else:
            rows.append({'top': top, 'cells': [cell], '_tops': [top]})
    for row in rows:
        row.pop('_tops')
        row['cells'].sort(key=lambda c: c['x0'])
        row['text'] = ' '.join(c['text'] for c in row['cells'])
    return rows


# ------------------------------------------------------------------------ Sheets
def _sheet_line(page_no, row_index, values):
    cells = []
    for col, value in enumerate(values):
        if value is None:
            continue
        if isinstance(value, float) and value.is_integer():
            text = str(int(value))
        else:
            text = str(value).strip()
        if not text:
            continue
        cells.append({'x0': float(col), 'x1': float(col) + 0.98, 'text': text, 'raw': value})
    if not cells:
        return None
    return {'page': page_no, 'top': float(row_index), 'cells': cells,
            'text': ' '.join(c['text'] for c in cells)}


def _read_xlsx(data):
    try:
        import openpyxl  # noqa: PLC0415
    except ImportError as exc:
        raise ExtractError('Python package "openpyxl" is required to read XLSX files.') from exc
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ExtractError(f'Could not open Excel file: {exc}') from exc
    lines = []
    for sheet_no, sheet in enumerate(workbook.worksheets, start=1):
        for row_index, values in enumerate(sheet.iter_rows(values_only=True), start=1):
            line = _sheet_line(sheet_no, row_index, values)
            if line:
                lines.append(line)
    workbook.close()
    return {'kind': 'sheet', 'scanned': False, 'warnings': [], 'meta': {}, 'lines': lines}


def _read_xls(data):
    try:
        import xlrd  # noqa: PLC0415
    except ImportError as exc:
        raise ExtractError('Python package "xlrd" is required to read XLS files.') from exc
    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception as exc:  # noqa: BLE001
        raise ExtractError(f'Could not open XLS file: {exc}') from exc
    lines = []
    for sheet_no in range(book.nsheets):
        sheet = book.sheet_by_index(sheet_no)
        for row_index in range(sheet.nrows):
            values = []
            for col in range(sheet.ncols):
                cell = sheet.cell(row_index, col)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        values.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode).date().isoformat())
                    except Exception:  # noqa: BLE001
                        values.append(cell.value)
                else:
                    values.append(cell.value if cell.value != '' else None)
            line = _sheet_line(sheet_no + 1, row_index + 1, values)
            if line:
                lines.append(line)
    return {'kind': 'sheet', 'scanned': False, 'warnings': [], 'meta': {}, 'lines': lines}


def _read_csv(data):
    for encoding in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|')
    except csv.Error:
        dialect = csv.excel
    lines = []
    for row_index, values in enumerate(csv.reader(io.StringIO(text), dialect), start=1):
        line = _sheet_line(1, row_index, [v if v != '' else None for v in values])
        if line:
            lines.append(line)
    return {'kind': 'sheet', 'scanned': False, 'warnings': [], 'meta': {}, 'lines': lines}
