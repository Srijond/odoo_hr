"""Read the employee table of an Excel or CSV file, wherever it starts."""
import csv
import io
import zipfile
from datetime import date, datetime

import openpyxl

from odoo.exceptions import UserError

from .cells import cell_text
from .columns import match_headers
from .excel_writer import EXAMPLE_SHEET, GUIDE_SHEET, LIST_SHEET

MAX_ROWS = 20000
MAX_COLUMNS = 100
MAX_EMPTY_ROWS = 500  # a formatted but empty sheet can be a million rows long
HEADER_SEARCH_ROWS = 20
EXCEL_97_SIGNATURE = b'\xd0\xcf\x11\xe0'


def read_employee_table(env, content, file_name):
    """``(headers, [(row number in the file, cells)])`` of the sheet that looks most like an employee list."""
    if not content:
        raise UserError(env._('This file is empty. Choose another file.'))
    if content.startswith(EXCEL_97_SIGNATURE):
        raise UserError(env._(
            'This is an old Excel file (.xls), or it has a password.\n'
            'Open it in Excel, remove the password, choose File > Save As > Excel Workbook (.xlsx), and upload the new file.'))
    if content.startswith(b'PK'):
        sheets = _read_xlsx(env, content)
    elif file_name.lower().endswith(('.csv', '.txt')):
        sheets = [_read_csv(content)]
    else:
        raise UserError(env._('Only Excel (.xlsx) and CSV files can be read. Save your list as Excel and upload it again.'))

    best = max((_find_table(rows) for rows in sheets), key=lambda table: table[0], default=None)
    if not best or not best[2]:
        raise UserError(env._('No employee was found in this file. The first row must hold the column names, with one employee per row below it.'))
    _score, headers, rows = best
    if len(rows) > MAX_ROWS:
        raise UserError(env._('This file has more than %s rows. Split it into smaller files.', MAX_ROWS))
    return headers, rows


def _find_table(rows):
    """``(number of known columns, headers, rows below them)``."""
    if not rows:
        return -1, [], []
    scores = [len(match_headers([cell_text(cell) for cell in cells])) for _row_no, cells in rows[:HEADER_SEARCH_ROWS]]
    position = scores.index(max(scores))
    return scores[position], [cell_text(cell) for cell in rows[position][1]], rows[position + 1:]


def _read_xlsx(env, content):
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        return [_read_sheet(sheet) for sheet in workbook.worksheets if sheet.title not in (EXAMPLE_SHEET, GUIDE_SHEET, LIST_SHEET)]
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as error:
        raise UserError(env._('This Excel file is damaged. Open it in Excel, save it again and upload the new file.')) from error


def _read_sheet(sheet):
    rows, empty_rows = [], 0
    for row_no, row in enumerate(sheet.iter_rows(max_col=MAX_COLUMNS), 1):
        cells = [_cell_value(cell) for cell in row]
        if any(cell_text(cell) for cell in cells):
            rows.append((row_no, cells))
            empty_rows = 0
        else:
            empty_rows += 1
        if empty_rows > MAX_EMPTY_ROWS or len(rows) > MAX_ROWS + HEADER_SEARCH_ROWS:
            break
    return rows


def _cell_value(cell):
    """A value that can be stored as JSON and still shows what the user saw in Excel."""
    value = cell.value
    if isinstance(value, (date, datetime)):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool):
        number_format = cell.number_format or ''
        # The format 00000 shows 123 as 00123.
        return str(value).zfill(len(number_format)) if number_format and not number_format.strip('0') and len(number_format) > 1 else value
    return value if isinstance(value, float) or value is None else str(value)


def _read_csv(content):
    for encoding in ('utf-16' if content[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    first_line = text.partition('\n')[0]
    delimiter = max(',;\t', key=first_line.count)
    rows = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [(row_no, cells[:MAX_COLUMNS]) for row_no, cells in enumerate(rows, 1) if any(cell_text(cell) for cell in cells)]
