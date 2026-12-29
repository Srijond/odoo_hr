"""Check the rows of an upload against each other and against the employees already in the system."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher, get_close_matches

from dateutil.relativedelta import relativedelta

from odoo.tools import SQL, format_amount

from . import cells
from .cells import CellProblem, cell_text
from .columns import COLUMN_BY_KEY, COLUMNS, match_key

MINIMUM_AGE = 14  # Bangladesh Labour Act: a younger person is a child and cannot be employed
ADULT_AGE = 18
MAX_DAYS_AHEAD = 90
SAME_NAME_RATIO = 0.6
NID_LENGTHS = (10, 13, 17)
CARD_MAX_LENGTH = 18

# Two people cannot share the first group. Sharing the second one is allowed, but often a mistake or a fake worker.
UNIQUE_COLUMNS = ('employee_code', 'barcode')
SUSPICIOUS_COLUMNS = ('identification_id', 'mfs_account_no', 'bank_account')

OTHER_WORDS = {
    'sex': {'m': 'male', 'f': 'female', 'man': 'male', 'woman': 'female', 'পুরুষ': 'male', 'মহিলা': 'female', 'নারী': 'female'},
    'religion': {'muslim': 'islam', 'hindu': 'hinduism', 'christian': 'christianity', 'buddhist': 'buddhism', 'ইসলাম': 'islam', 'হিন্দু': 'hinduism'},
    'marital': {'unmarried': 'single', 'widow': 'widower', 'widowed': 'widower', 'বিবাহিত': 'married', 'অবিবাহিত': 'single'},
    'payment_method': {'bank': 'bank', 'bank account': 'bank', 'hand cash': 'cash', 'mobile banking': 'mfs', 'mfs': 'mfs'},
}


@dataclass
class RowResult:
    state: str = 'ready'
    employee: object = None  # the employee already in the system
    values: dict = field(default_factory=dict)  # {column key: clean value}
    texts: dict = field(default_factory=dict)  # {column key: value as it will be saved, for the preview}
    problems: list = field(default_factory=list)
    notes: list = field(default_factory=list)  # what was corrected or decided without asking


class RowChecker:
    def __init__(self, upload, lines):
        self.env = upload.env
        self.upload = upload
        self.company = upload.company_id
        self.positions = upload._get_positions()
        self.choices = upload._get_choices(self.positions)
        self.rows_by_value = self._find_repeated_values()
        self.by_code, self.by_card, self.by_nid = self._find_employees(lines)
        params = self.env['ir.config_parameter'].sudo()
        self.required = {column.key for column in COLUMNS if column.required}
        if params.get_bool('srijon_hr.birthday_mandatory'):
            self.required.add('birthday')

    # What is known before the rows are checked

    def _find_repeated_values(self):
        """``{(column key, value): [(row number, name)]}`` for the values used by more than one row."""
        name_position = str(self.positions.get('name', ''))
        repeated = {}
        for key in UNIQUE_COLUMNS + SUSPICIOUS_COLUMNS:
            if key not in self.positions:
                continue
            rows = defaultdict(list)
            for row_no, value, name in self.env.execute_query(SQL(
                "SELECT row_no, cells->>%s, cells->>%s FROM srijon_employee_upload_line WHERE upload_id = %s AND state != 'left_out' ORDER BY row_no",
                str(self.positions[key]), name_position, self.upload.id,
            )):
                if value := match_key(value or ''):
                    rows[value].append((row_no, cell_text(name)))
            repeated.update({(key, value): found for value, found in rows.items() if len(found) > 1})
        return repeated

    def _find_employees(self, lines):
        def values_of(key):
            texts = {cell_text(line._get_cell(self.positions, key)).translate(cells.BANGLA_DIGITS) for line in lines} - {''}
            return list(texts | {text.upper() for text in texts})

        # A card number is unique over all companies, and an employee who left still owns the code.
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        in_company = [('company_id', '=', self.company.id)]
        by_code = Employee.search([('employee_code', 'in', values_of('employee_code')), *in_company])
        by_card = Employee.search([('barcode', 'in', values_of('barcode'))])
        by_nid = Employee.search([('identification_id', 'in', values_of('identification_id')), *in_company])
        return (
            {employee.employee_code.casefold(): employee for employee in by_code},
            {employee.barcode.casefold(): employee for employee in by_card},
            {employee.identification_id: employee for employee in by_nid},
        )

    # One row

    def check(self, line):
        result = RowResult()
        for column in COLUMNS:
            self._read_cell(line, column, result)
        self._find_employee(line, result)
        if result.employee and not result.problems and not self.upload.update_existing:
            return RowResult(state='exists', employee=result.employee, texts=result.texts)
        self._check_repeated(line, result)
        self._check_employee(result)
        if result.employee:
            self._keep_changes_only(result)
        else:
            self._check_required(result)
            self._complete_new_employee(result)
        if any(problem['level'] == 'error' for problem in result.problems):
            result.state = 'problem'
        elif result.employee and not result.values:
            result.state = 'exists'
        return result

    def _read_cell(self, line, column, result):
        raw = line._get_cell(self.positions, column.key)
        if not cell_text(raw):
            return
        try:
            value = getattr(self, f'_read_{column.kind}')(column, raw, result)
        except CellProblem as problem:
            self._add_problem(result, column.key, problem.message, problem.fix, value=cell_text(raw),
                              suggestions=problem.suggestions, can_create=getattr(problem, 'can_create', False))
            return
        result.values[column.key] = value
        result.texts[column.key] = self._show(column, value)

    def _show(self, column, value):
        if column.kind == 'record':
            return self.choices[column.key].label_of(value)
        if column.kind == 'selection':
            return self.choices[column.key].label_of(value)
        if column.kind == 'date':
            return value.strftime('%d-%m-%Y')
        if column.kind == 'amount':
            return format_amount(self.env, value, self.company.currency_id)
        if column.kind == 'yesno':
            return self.env._('Yes') if value else self.env._('No')
        return value

    def _read_text(self, _column, raw, _result):
        return cells.read_text(self.env, raw)

    def _read_name(self, _column, raw, _result):
        text = cells.read_text(self.env, raw)
        if not any(char.isalpha() for char in text):
            raise CellProblem(self.env._('This is not a name.'), self.env._('Write the name in letters.'))
        return text

    def _read_code(self, column, raw, _result):
        text = cells.read_code(self.env, raw)
        if column.key == 'barcode' and not (text.isascii() and ' ' not in text and len(text) <= CARD_MAX_LENGTH):
            raise CellProblem(
                self.env._('A card number has only English letters and digits, no space, and at most %s characters.', CARD_MAX_LENGTH),
                self.env._('Type the number exactly as the attendance machine shows it.'))
        return text

    def _read_digits(self, column, raw, _result):
        text = cells.read_digits(self.env, raw)
        if column.key == 'identification_id' and len(text) not in NID_LENGTHS:
            raise CellProblem(
                self.env._('This NID has %s digits.', len(text)), self.env._('An NID has 10, 13 or 17 digits. Check it with the card.'))
        return text

    def _read_phone(self, _column, raw, result):
        phone, corrected = cells.read_phone(self.env, raw)
        if corrected:
            result.notes.append(self.env._('Mobile numbers were written in the same way: 01XXXXXXXXX.'))
        return phone

    def _read_amount(self, _column, raw, _result):
        amount = cells.read_amount(self.env, raw)
        if not amount:
            raise CellProblem(self.env._('The amount cannot be 0.'), self.env._('Write the real amount, for example 13550.'))
        return amount

    def _read_date(self, column, raw, _result):
        value = cells.read_date(self.env, raw, past_only=column.key == 'birthday')
        today = date.today()
        if column.key == 'birthday' and not today - relativedelta(years=100) < value < today:
            raise CellProblem(self.env._('This date of birth cannot be right.'), self.env._('Check the year.'))
        if column.key == 'contract_date_start' and not today - relativedelta(years=70) < value <= today + relativedelta(days=MAX_DAYS_AHEAD):
            raise CellProblem(self.env._('This joining date is too far from today.'), self.env._('Check the year.'))
        return value

    def _read_yesno(self, _column, raw, _result):
        return cells.read_yes_no(self.env, raw)

    def _read_selection(self, column, raw, result):
        text = cells.read_text(self.env, raw)
        choices = self.choices[column.key]
        if column.key == 'blood_group':
            text = text.upper().replace(' ', '').replace('POSITIVE', '+').replace('NEGATIVE', '-').replace('VE', '')
            text = text.replace('(', '').replace(')', '')
            if text in choices.values:
                return text
            raise CellProblem(self.env._('This is not a blood group.'), self.env._('Choose from the list.'))
        key = match_key(text)
        value = OTHER_WORDS.get(column.key, {}).get(key)
        if not value and column.key == 'payment_method' and (provider := self.choices['mfs_provider_id'].find(key)):
            result.values.setdefault('mfs_provider_id', provider[0])  # "bKash" says both
            value = 'mfs'
        if not value:
            value = next(iter(choices.find(key)), None)
        if not value:
            raise self._not_in_list(column, text)
        return value

    def _read_record(self, column, raw, _result):
        text = cells.read_text(self.env, raw)
        choices = self.choices[column.key]
        found = choices.find(match_key(text))
        if len(found) > 1 and column.key == 'department_id':
            raise CellProblem(
                self.env._('%s departments have this name.', len(found)), self.env._('Choose the right one.'),
                [choices.label_of(value) for value in found])
        if not found:
            raise self._not_in_list(column, text)
        return found[0]

    def _not_in_list(self, column, text):
        suggestions = self.choices[column.key].suggest(text)
        fix = self.env._('Choose from the list.')
        if column.can_create:
            fix = self.env._('Choose from the list, or create it if it is really new.')
        problem = CellProblem(self.env._('"%(value)s" is not in the list of %(column)s.', value=text, column=column.label), fix, suggestions)
        problem.can_create = column.can_create
        return problem

    # The row as a whole

    def _find_employee(self, line, result):
        """Is this person already in the system? Never mix up two people who share a code or a card."""
        code, card = result.values.get('employee_code'), result.values.get('barcode')
        by_code = self.by_code.get((code or '').casefold())
        by_card = self.by_card.get((card or '').casefold())
        employee, key = (by_code, 'employee_code') if by_code else (by_card, 'barcode')
        if not employee:
            return
        value = code if by_code else card
        if employee.company_id != self.company:
            self._add_problem(result, key, self.env._('This card is used in another company of the group.'),
                              self.env._('Give another card.'), value=value, per_row=True)
            return
        owner = f'{employee.name} ({employee.employee_code or self.env._("no code")})'
        name = result.values.get('name') or ''
        other_person = name and SequenceMatcher(None, match_key(name), match_key(employee.name)).ratio() < SAME_NAME_RATIO
        if other_person or (not by_code and code and employee.employee_code):
            self._add_problem(result, key, self.env._('This already belongs to %s.', owner),
                              self.env._('Two people cannot share it. Write the right one.'), value=value, per_row=True)
        elif not employee.active:
            self._add_problem(result, key, self.env._('This belongs to %s, who is archived.', owner),
                              self.env._('If the person came back, unarchive the employee. If not, write another one.'), value=value, per_row=True)
        elif by_card and by_card != employee:
            self._add_problem(result, 'barcode', self.env._('This card already belongs to %s.', f'{by_card.name} ({by_card.employee_code or ""})'),
                              self.env._('Two people cannot share it. Write the right one.'), value=card, per_row=True)
        else:
            result.employee = employee

    def _check_repeated(self, line, result):
        for key in UNIQUE_COLUMNS + SUSPICIOUS_COLUMNS:
            value = result.values.get(key)
            raw_key = match_key(cell_text(line._get_cell(self.positions, key)))
            others = [f'{row_no} ({name})' for row_no, name in self.rows_by_value.get((key, raw_key), ()) if row_no != line.row_no]
            if not value or not others:
                continue
            unique = key in UNIQUE_COLUMNS
            self._add_problem(
                result, key, self.env._('The same value is in row %s.', ', '.join(others[:3])),
                self.env._('Correct one of the rows, or leave one out.') if unique
                else self.env._('Is it the same person twice, or a typing mistake?'),
                value=value, level='error' if unique else 'warning', per_row=True)
        owner = self.by_nid.get(result.values.get('identification_id'))
        if owner and owner != result.employee:
            self._add_problem(result, 'identification_id', self.env._('%s already has this NID.', f'{owner.name} ({owner.employee_code or ""})'),
                              self.env._('Is it the same person twice?'), value=owner.identification_id, level='warning', per_row=True)

    def _check_employee(self, result):
        values = result.values
        birthday, joining = values.get('birthday'), values.get('contract_date_start')
        if birthday:
            age = relativedelta(joining or date.today(), birthday).years
            if age < MINIMUM_AGE:
                self._add_problem(result, 'birthday', self.env._('Age on the joining date is %s. A child below 14 cannot be employed.', age),
                                  self.env._('Check the date of birth and the joining date.'), value=result.texts['birthday'], per_row=True)
            elif age < ADULT_AGE:
                self._add_problem(result, 'birthday', self.env._('Age on the joining date is below 18.'),
                                  self.env._('Keep the age and fitness certificate.'), value=result.texts['birthday'], level='warning', per_row=True)
        grade = self.env['srijon.hr.grade'].browse(values.get('grade_id'))
        if grade and grade.min_wage and values.get('gross_wage', grade.min_wage) < grade.min_wage:
            self._add_problem(
                result, 'gross_wage', self.env._('This is below the minimum of %(grade)s: %(minimum)s.', grade=grade.name,
                                                 minimum=format_amount(self.env, grade.min_wage, self.company.currency_id)),
                self.env._('Check the salary and the grade.'), value=result.texts['gross_wage'], level='warning')

    def _check_required(self, result):
        reported = {problem['column'] for problem in result.problems}
        for key in self.required - result.values.keys() - reported:
            column = COLUMN_BY_KEY[key]
            if key in self.positions:
                message, fix = self.env._('This cell is empty.'), self.env._('Every employee needs it.')
            else:
                message, fix = self.env._('The file has no such column.'), self.env._('Choose the column under "Columns of your file".')
            self._add_problem(result, key, message, fix, per_row=column.kind == 'name' and key in self.positions)

    def _complete_new_employee(self, result):
        values = result.values
        if not values.get('employee_code') and not any(p['column'] == 'employee_code' for p in result.problems):
            result.notes.append(self.env._('Employees without a code get the next code of their type.'))
        if values.get('job_id'):
            values['job_id'] = self.choices['job_id'].in_department(values['job_id'], values.get('department_id'))
        reported = {problem['column'] for problem in result.problems}
        if not values.get('payment_method') and 'payment_method' not in reported:
            method = 'mfs' if values.get('mfs_account_no') else 'bank' if values.get('bank_account') else None
            if method:
                values['payment_method'] = method
                result.texts['payment_method'] = self.choices['payment_method'].label_of(method)
                result.notes.append(self.env._('"Pay By" was empty and is set from the wallet or bank account number.'))
        needed = {'mfs': ('mfs_provider_id', 'mfs_account_no'), 'bank': ('bank_account',)}.get(values.get('payment_method'), ())
        for key in needed:
            if not values.get(key) and key not in reported:
                self._add_problem(result, key, self.env._('This is empty, but the salary is paid by %s.', result.texts.get('payment_method')),
                                  self.env._('Fill it before the first salary.'), level='warning')

    def _keep_changes_only(self, result):
        """An upload corrects personal data. Job and salary have a history, so it only fills them when empty."""
        employee, kept = result.employee, set()
        if employee.bank_account_ids:
            result.values.pop('bank_name', None)
            if (result.values.pop('bank_account', None) or '') not in (employee.bank_account_ids.mapped('account_number') + ['']):
                kept.add('bank_account')
        for key, value in list(result.values.items()):
            if key in ('bank_name', 'bank_account'):
                continue
            current = employee[key]
            current = current.id if COLUMN_BY_KEY[key].kind == 'record' else current
            if value == current:
                del result.values[key]
            elif COLUMN_BY_KEY[key].fill_only and (current or COLUMN_BY_KEY[key].kind == 'yesno'):
                del result.values[key]
                kept.add(key)
        for key in sorted(kept):
            result.notes.append(self.env._('%s differs, but was not changed. Change it on the employee form, so the history stays right.', COLUMN_BY_KEY[key].label))

    def _add_problem(self, result, key, message, fix='', value='', level='error', suggestions=(), can_create=False, per_row=False):
        result.problems.append({
            'column': key, 'label': COLUMN_BY_KEY[key].label, 'level': level, 'value': value or '', 'message': message, 'fix': fix,
            'suggestions': list(suggestions), 'can_create': can_create, 'per_row': per_row,
        })


class Choices:
    """The allowed values of one column, found by any of their names."""

    def __init__(self, options):
        """:param options: ``[(value, label, other names)]``"""
        self.labels = {value: label for value, label, _names in options}
        self.by_name = defaultdict(list)
        for value, label, names in options:
            for name in {match_key(label), *(match_key(name) for name in names if name)}:
                self.by_name[name].append(value)

    @property
    def values(self):
        return list(self.labels)

    def find(self, key):
        return self.by_name.get(key, [])

    def label_of(self, value):
        return self.labels.get(value, '')

    def suggest(self, text, limit=3):
        key = match_key(text)
        words = set(key.split())
        names = get_close_matches(key, list(self.by_name), n=limit, cutoff=0.6)
        names += [name for name in self.by_name if words & set(name.split())]
        found = dict.fromkeys(self.label_of(value) for name in names for value in self.by_name[name])
        return list(found)[:limit]


class JobChoices(Choices):
    """The same designation may exist in several departments: take the one of the employee's department."""

    def __init__(self, jobs):
        super().__init__([(job.id, job.name, ()) for job in jobs])
        self.department_of = {job.id: job.department_id.id for job in jobs}

    def in_department(self, job_id, department_id):
        same_name = self.find(match_key(self.label_of(job_id)))
        return min(same_name, key=lambda job: (self.department_of[job] != department_id, bool(self.department_of[job])))
