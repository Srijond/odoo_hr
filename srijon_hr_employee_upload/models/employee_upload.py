import base64
import logging
import re
from collections import Counter

from dateutil.relativedelta import relativedelta
from psycopg2 import Error as DatabaseError
from psycopg2 import OperationalError

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..tools.cells import cell_text
from ..tools.columns import COLUMN_BY_KEY, COLUMNS, EXAMPLE_ROWS, match_headers
from ..tools.excel_reader import read_employee_table
from ..tools.excel_writer import write_employee_sheet
from ..tools.row_checker import UNIQUE_COLUMNS, Choices, JobChoices, RowChecker

_logger = logging.getLogger(__name__)

CHECK_BATCH = 250
SAVE_BATCH = 20
MAX_FILE_SIZE = 15 * 1024 * 1024
MAX_GROUPS = 40
PREVIEW_ROWS = 5
KEEP_DAYS = 30
BANK_COLUMNS = ('bank_name', 'bank_account')


class EmployeeUpload(models.Model):
    """One uploaded employee list.

    The browser calls ``check_next_rows`` and ``save_next_rows`` until nothing is left. Every call is one
    transaction, so the progress shown is real and an interrupted upload continues where it stopped.
    """
    _name = 'srijon.employee.upload'
    _description = 'Employee Upload'
    _order = 'id desc'
    _rec_name = 'file_name'

    file_name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    columns = fields.Json(help='[{"header": text in the file, "key": column key or false}], in the order of the file')
    update_existing = fields.Boolean(help='Also correct the personal data of employees who are already in the system.')
    line_ids = fields.One2many('srijon.employee.upload.line', 'upload_id')

    # Called by the upload page

    @api.model
    def upload_file(self, file_name, content):
        """:param content: the file, base64 encoded"""
        self.browse().check_access('create')
        content = base64.b64decode(content or '')
        if len(content) > MAX_FILE_SIZE:
            raise UserError(self.env._('This file is larger than 15 MB. Remove pictures from it, or split it.'))
        headers, rows = read_employee_table(self.env, content, file_name)
        keys = {position: key for key, position in match_headers(headers).items()}
        upload = self.create({
            'file_name': file_name,
            'columns': [{'header': header, 'key': keys.get(position, False)} for position, header in enumerate(headers)],
        })
        self.env['srijon.employee.upload.line'].create([{
            'upload_id': upload.id,
            'row_no': row_no,
            'cells': {str(position): value for position, value in enumerate(cells) if cell_text(value)},
        } for row_no, cells in rows])
        return upload.id

    @api.model
    def get_unfinished(self):
        """Uploads that still have rows to save or to fix."""
        uploads = self.search([('company_id', '=', self.env.company.id), ('line_ids.state', 'in', ('waiting', 'ready', 'problem'))], limit=5)
        return [{
            'id': upload.id, 'file_name': upload.file_name, 'counts': upload._get_counts(),
            'date': fields.Datetime.context_timestamp(upload, upload.create_date).strftime('%d-%m-%Y %H:%M'),
        } for upload in uploads]

    def check_next_rows(self):
        self._lock()
        lines = self._get_lines('waiting', CHECK_BATCH)
        if lines:
            checker = RowChecker(self, lines)
            for line in lines:
                self._store_result(line, checker.check(line))
        return self._get_counts()

    def save_next_rows(self):
        self._lock()
        lines = self._get_lines('ready', SAVE_BATCH)
        if lines:
            is_first_batch = not self._get_counts()['saved']
            self._reserve_codes(self._get_lines('ready') if is_first_batch else lines)
            # Things may have changed since the first check, so check again just before saving.
            checker = RowChecker(self, lines)
            to_save = []
            for line in lines:
                result = checker.check(line)
                self._store_result(line, result)
                if result.state == 'ready':
                    to_save.append((line, result))
            self._save_rows(to_save)
        return self._get_counts()

    def get_result(self):
        """Everything the page shows after a check."""
        self.ensure_one()
        groups, hidden_groups = self._get_problem_groups()
        shown_columns = {group['column'] for group in groups if group['column']}
        choices = self._get_choices(shown_columns)
        return {
            'id': self.id,
            'file_name': self.file_name,
            'update_existing': self.update_existing,
            'counts': self._get_counts(),
            'groups': groups,
            'hidden_groups': hidden_groups,
            'notes': self._get_notes(),
            'columns': [dict(column, position=position) for position, column in enumerate(self.columns)],
            'known_columns': [{'key': column.key, 'label': column.label, 'required': column.required} for column in COLUMNS],
            'choices': {key: list(choices[key].labels.values()) for key in shown_columns if key in choices},
            'preview': self._get_preview(),
        }

    def set_cells(self, line_ids, key, value):
        """Write ``value`` in one column of the given rows and check them again."""
        lines = self._get_open_lines(line_ids)
        position = str(self._get_or_add_position(key))
        text = cell_text(value)
        for line in lines:
            line.cells = {**{k: v for k, v in line.cells.items() if k != position}, **({position: text} if text else {})}
        self._check_again(lines, key)

    def create_choice(self, line_ids, key, name):
        """Create the missing department or designation, then check the rows again."""
        lines = self._get_open_lines(line_ids)
        name = cell_text(name)
        if not COLUMN_BY_KEY[key].can_create or not name:
            raise UserError(self.env._('This cannot be created here.'))
        if name not in self._get_choices([key])[key].labels.values():
            model = self.env['hr.employee']._fields[key].comodel_name
            self.env[model].create({'name': name, 'company_id': self.company_id.id})
        self._check_again(lines, key)

    def leave_out(self, line_ids):
        lines = self._get_open_lines(line_ids)
        lines.write({'state': 'left_out', 'problems': [], 'notes': []})
        self._check_again(self.line_ids.browse(), *UNIQUE_COLUMNS)

    def check_again(self, line_ids):
        self._check_again(self._get_open_lines(line_ids))

    def set_column(self, position, key):
        """Tell which employee column a column of the file is."""
        self._lock()
        if key and key not in COLUMN_BY_KEY:
            raise UserError(self.env._('Unknown column: %s', key))
        columns = [dict(column, key=False if key and column['key'] == key else column['key']) for column in self.columns]
        columns[position]['key'] = key or False
        self.columns = columns
        self._check_all_again()

    def set_update_existing(self, update_existing):
        self._lock()
        self.update_existing = update_existing
        self._check_all_again()

    # Files

    @api.model
    def _get_template_file(self):
        self.browse().check_access('create')
        return write_employee_sheet(COLUMNS, self._get_choice_labels(COLUMNS), examples=EXAMPLE_ROWS)

    def _get_problem_file(self):
        """The rows that still have a problem, with the reason beside each of them."""
        self.ensure_one()
        positions = self._get_positions()
        columns = [column for column in COLUMNS if column.key in positions or column.required]
        rows = [{
            'row_no': line.row_no,
            'cells': {column.key: cell_text(line._get_cell(positions, column.key)) for column in columns},
            'problems': [problem for problem in line._get_problems() if problem['column'] in COLUMN_BY_KEY] or [
                dict(problem, label=self.env._('Row')) for problem in line._get_problems()],
        } for line in self._get_lines('problem')]
        return write_employee_sheet(columns, self._get_choice_labels(columns), rows)

    def _get_choice_labels(self, columns):
        labels = {key: list(choices.labels.values()) for key, choices in self._get_choices([column.key for column in columns]).items()}
        return {**labels, **{column.key: ['Yes', 'No'] for column in columns if column.kind == 'yesno'}}

    # Rows

    def _lock(self):
        """Two windows must not save the same rows twice."""
        self.ensure_one()
        self.check_access('write')
        if not self.try_lock_for_update():
            raise UserError(self.env._('This upload is already running in another window.'))

    def _get_lines(self, state, limit=None):
        return self.env['srijon.employee.upload.line'].search([('upload_id', '=', self.id), ('state', '=', state)], limit=limit)

    def _get_open_lines(self, line_ids):
        self._lock()
        return self.env['srijon.employee.upload.line'].search([
            ('upload_id', '=', self.id), ('id', 'in', line_ids), ('state', '!=', 'saved')])

    def _check_again(self, lines, *keys):
        """Check ``lines`` again, and the rows with a problem in ``keys``: correcting one of two equal codes corrects both."""
        others = self._get_lines('problem') | self._get_lines('ready')
        lines |= others.filtered(lambda line: any(problem['column'] in keys and problem['per_row'] for problem in line._get_problems()))
        lines.write({'state': 'waiting'})

    def _check_all_again(self):
        self.env['srijon.employee.upload.line'].search([
            ('upload_id', '=', self.id), ('state', 'not in', ('saved', 'left_out'))]).write({'state': 'waiting'})

    def _store_result(self, line, result):
        line.write({
            'state': result.state, 'problems': result.problems, 'notes': result.notes,
            'employee_id': result.employee.id if result.employee else False,
        })

    def _get_counts(self):
        counts = {state: 0 for state, _label in self.env['srijon.employee.upload.line']._fields['state'].selection}
        counts.update(self.env['srijon.employee.upload.line']._read_group([('upload_id', '=', self.id)], ['state'], ['__count']))
        return {**counts, 'total': sum(counts.values())}

    def _get_notes(self):
        lines = self._get_lines('ready') | self._get_lines('problem')
        counts = Counter(note for line in lines for note in set(line.notes or []))
        return [{'text': text, 'count': count} for text, count in counts.most_common()]

    def _get_problem_groups(self):
        """The same problem in 40 rows is shown, and fixed, once. Errors first, then the most frequent."""
        positions = self._get_positions()
        groups = {}
        for line in self._get_lines('problem') | self._get_lines('ready'):
            for problem in line._get_problems():
                key = (problem['column'], problem['level'], problem['value'], problem['message'], problem['per_row'] and line.id)
                group = groups.setdefault(key, {
                    **problem, 'id': len(groups), 'line_ids': [], 'rows': [],
                    'kind': COLUMN_BY_KEY[problem['column']].kind if problem['column'] else '',
                    'required': bool(problem['column']) and COLUMN_BY_KEY[problem['column']].required,
                })
                group['line_ids'].append(line.id)
                if len(group['rows']) < 3:
                    group['rows'].append({'row_no': line.row_no, 'name': cell_text(line._get_cell(positions, 'name'))})
        ordered = sorted(groups.values(), key=lambda group: (group['level'] != 'error', -len(group['line_ids']), group['id']))
        return ordered[:MAX_GROUPS], len(ordered[MAX_GROUPS:])

    def _get_preview(self):
        lines = self._get_lines('ready', PREVIEW_ROWS)
        checker = RowChecker(self, lines)
        keys = [column.key for column in COLUMNS if column.key in checker.positions]
        return {
            'headers': [COLUMN_BY_KEY[key].label for key in keys],
            'rows': [{'id': line.id, 'cells': [texts.get(key, '') for key in keys]} for line in lines for texts in [checker.check(line).texts]],
        }

    # Columns and their choices

    def _get_positions(self):
        return {column['key']: position for position, column in enumerate(self.columns) if column['key']}

    def _get_or_add_position(self, key):
        positions = self._get_positions()
        if key not in COLUMN_BY_KEY:
            raise UserError(self.env._('Unknown column: %s', key))
        if key not in positions:
            self.columns = [*self.columns, {'header': COLUMN_BY_KEY[key].label, 'key': key}]
            return len(self.columns) - 1
        return positions[key]

    def _get_choices(self, keys):
        """``{column key: Choices}`` for the columns with a fixed list. "Pay By" also understands a wallet name."""
        keys = set(keys) | ({'mfs_provider_id'} if 'payment_method' in keys else set()) | {'payment_method'}
        Employee = self.env['hr.employee']
        company = self.company_id or self.env.company
        choices = {}
        for key in keys:
            kind, model_field = COLUMN_BY_KEY[key].kind, Employee._fields.get(key)
            if kind == 'selection':
                choices[key] = Choices([(value, label, (value,)) for value, label in model_field._description_selection(self.env)])
            elif kind == 'record':
                Model = self.env[model_field.comodel_name]
                records = Model.search([('company_id', 'in', (False, company.id))] if 'company_id' in Model._fields else [])
                if key == 'job_id':
                    choices[key] = JobChoices(records)
                elif key == 'department_id':
                    choices[key] = Choices([(record.id, record.complete_name, (record.name,)) for record in records])
                else:
                    choices[key] = Choices([(record.id, record.name, (record.code,) if 'code' in Model._fields else ()) for record in records])
        return choices

    # Saving

    def _save_rows(self, rows):
        """Save all rows together, or one by one when one of them fails."""
        if not rows:
            return
        try:
            with self.env.cr.savepoint():
                self._save_employees(rows)
        except OperationalError:
            raise  # a conflict with another user: Odoo runs the whole call again
        except Exception as error:  # noqa: BLE001 any row may fail for its own reason, and must not stop the others
            if len(rows) == 1:
                self._store_failure(rows[0][0], error)
                return
            for row in rows:
                self._save_rows([row])

    def _save_employees(self, rows):
        Employee = self.env['hr.employee'].with_company(self.company_id)
        new = [(line, result) for line, result in rows if not result.employee]
        created = Employee.with_context(tracking_disable=True).create([self._prepare_employee(result.values) for _line, result in new])
        for (line, result), employee in zip(new, created):
            self._add_bank_account(employee, result.values)
            line.write({'state': 'saved', 'employee_id': employee.id})
        for line, result in rows:
            if result.employee:
                employee = Employee.browse(result.employee.id)
                employee.write({key: value for key, value in result.values.items() if key not in BANK_COLUMNS})
                self._add_bank_account(employee, result.values)
                line.state = 'saved'
        self.env.flush_all()

    def _prepare_employee(self, values):
        return {
            **{key: value for key, value in values.items() if key not in BANK_COLUMNS},
            'company_id': self.company_id.id,
            # The first version starts on the joining date, so attendance and salary work from that day.
            'date_version': values['contract_date_start'],
        }

    def _add_bank_account(self, employee, values):
        if values.get('bank_account'):
            employee.bank_account_ids = [Command.create({
                'account_number': values['bank_account'],
                'bank_name': values.get('bank_name'),
                'partner_id': employee.work_contact_id.id,
            })]

    def _store_failure(self, line, error):
        if isinstance(error, UserError):
            message = str(error)
        elif isinstance(error, DatabaseError):
            message = self.env['hr.employee']._sql_error_to_message(error)
        else:
            _logger.exception('Employee upload %s: row %s could not be saved', self.id, line.row_no)
            message = self.env._('An unexpected error stopped this row. Your administrator can see the details in the log.')
        if isinstance(error, AccessError):
            message = self.env._('You are not allowed to save this employee.')
        line.write({'state': 'problem', 'problems': [{
            'column': '', 'label': self.env._('Whole row'), 'level': 'error', 'value': '', 'message': message,
            'fix': self.env._('Correct the cause and press Try again, or leave the row out.'),
            'suggestions': [], 'can_create': False, 'per_row': True,
        }]})

    def _reserve_codes(self, lines):
        """Move the code sequences past the codes written in the file, so they are never given twice."""
        positions = self._get_positions()
        if 'employee_code' not in positions:
            return
        codes = {cell_text(line._get_cell(positions, 'employee_code')) for line in lines}
        for sequence in self.env['hr.employee.type'].sudo().search([('sequence_id', '!=', False)]).sequence_id:
            prefix = sequence.prefix or ''
            if '%' in prefix or sequence.suffix or sequence.use_date_range:
                continue
            numbers = [int(match[1]) for code in codes if (match := re.fullmatch(re.escape(prefix) + r'(\d{1,9})', code, re.IGNORECASE))]
            if numbers and max(numbers) >= sequence.number_next_actual:
                sequence.number_next_actual = max(numbers) + 1

    @api.autovacuum
    def _gc_old_uploads(self):
        """The rows hold salaries and NID numbers: do not keep a second copy for long."""
        self.search([('create_date', '<', fields.Datetime.now() - relativedelta(days=KEEP_DAYS))]).unlink()
