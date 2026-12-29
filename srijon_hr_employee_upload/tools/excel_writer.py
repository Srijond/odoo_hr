"""Write the employee sheet: empty as a template, or with the rows that still have a problem."""
import io

import xlsxwriter

EMPLOYEE_SHEET, EXAMPLE_SHEET, GUIDE_SHEET, LIST_SHEET = 'Employees', 'Example', 'How to fill', 'Lists'
LIST_KINDS = ('record', 'selection', 'yesno')
VALIDATED_ROWS = 5000


def write_employee_sheet(columns, choices, rows=(), examples=()):
    """
    :param columns: the ``Column`` objects to write
    :param choices: ``{column key: [allowed values]}``, shown as dropdown lists in Excel
    :param rows: ``[{'row_no': int, 'cells': {column key: text}, 'problems': [dict]}]``
    :param examples: ``[{column key: text}]`` for a separate sheet that is never uploaded
    """
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
    base = {'num_format': '@', 'valign': 'top'}
    formats = {
        'required': workbook.add_format({'bold': True, 'bg_color': '#1F4E79', 'font_color': '#FFFFFF', 'border': 1}),
        'optional': workbook.add_format({'bold': True, 'bg_color': '#DDE5EE', 'border': 1}),
        'plain': workbook.add_format(base),
        'error': workbook.add_format({**base, 'bg_color': '#F8CBAD', 'border': 1}),
        'warning': workbook.add_format({**base, 'bg_color': '#FFE699', 'border': 1}),
        'note': workbook.add_format({**base, 'text_wrap': True}),
    }
    sheet = workbook.add_worksheet(EMPLOYEE_SHEET)
    if examples:
        _write_examples(workbook.add_worksheet(EXAMPLE_SHEET), columns, examples, formats)
    _write_guide(workbook.add_worksheet(GUIDE_SHEET), columns, formats)
    list_sheet = workbook.add_worksheet(LIST_SHEET)
    list_sheet.hide()

    first = 2 if rows else 0  # "Row" and "What to fix" come first
    if rows:
        sheet.write_row(0, 0, ['Row', 'What to fix'], formats['optional'])
        sheet.set_column(0, 0, 6)
        sheet.set_column(1, 1, 60, formats['note'])
    for position, column in enumerate(columns, first):
        _write_header(sheet, 0, position, column, formats)
        if column.kind in LIST_KINDS and choices.get(column.key):
            _add_dropdown(sheet, list_sheet, position, column, choices[column.key])
    sheet.freeze_panes(1, first)

    for line, row in enumerate(rows, 1):
        sheet.write_number(line, 0, row['row_no'])
        sheet.write_string(line, 1, '\n'.join(problem_text(problem) for problem in row['problems']), formats['note'])
        problems = {problem['column']: problem for problem in reversed(row['problems'])}
        for position, column in enumerate(columns, first):
            problem = problems.get(column.key)
            sheet.write_string(line, position, row['cells'].get(column.key, ''), formats[problem['level'] if problem else 'plain'])
            if problem:
                sheet.write_comment(line, position, problem_text(problem))
    workbook.close()
    return output.getvalue()


def problem_text(problem):
    parts = [f"{problem['label']}: {problem['message']}", problem['fix']]
    if problem['suggestions']:
        parts.append(' / '.join(problem['suggestions']) + '?')
    return ' '.join(filter(None, parts))


def _write_header(sheet, line, position, column, formats):
    sheet.write_string(line, position, column.label + (' *' if column.required else ''), formats['required' if column.required else 'optional'])
    # Text cells: Excel keeps leading zeros and long numbers as they are typed.
    sheet.set_column(position, position, max(len(column.label) + 4, len(column.example) + 2, 16), formats['plain'])


def _write_examples(sheet, columns, examples, formats):
    sheet.write_string(0, 0, f'This is only an example. Write your own employees in the sheet "{EMPLOYEE_SHEET}". Columns with * must be filled.')
    for position, column in enumerate(columns):
        _write_header(sheet, 2, position, column, formats)
        for line, example in enumerate(examples, 3):
            sheet.write_string(line, position, example.get(column.key, ''), formats['plain'])
    sheet.freeze_panes(3, 0)


def _add_dropdown(sheet, list_sheet, position, column, values):
    list_sheet.write_column(0, position, values)
    letter = xlsxwriter.utility.xl_col_to_name(position)
    sheet.data_validation(1, position, VALIDATED_ROWS, position, {
        'validate': 'list',
        'source': f'={LIST_SHEET}!${letter}$1:${letter}${len(values)}',
        'error_type': 'warning',
        'error_title': column.label,
        'error_message': 'This value is not in the list. Keep it only if it is really new.',
    })


def _write_guide(sheet, columns, formats):
    sheet.write_row(0, 0, ['Column', 'Must fill?', 'What to write', 'Example'], formats['required'])
    sheet.set_column(0, 0, 26)
    sheet.set_column(1, 1, 12)
    sheet.set_column(2, 2, 70)
    sheet.set_column(3, 3, 28)
    for line, column in enumerate(columns, 1):
        sheet.write_row(line, 0, [column.label, 'Yes' if column.required else '', column.help, column.example], formats['plain'])
