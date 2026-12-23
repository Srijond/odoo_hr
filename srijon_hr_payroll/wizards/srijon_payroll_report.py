from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError


class SrijonPayrollReport(models.TransientModel):
    _name = 'srijon.payroll.report'
    _description = 'Payroll Reports'
    _inherit = ['srijon.report.table']

    report_type = fields.Selection(
        [
            ('salary_sheet', 'Salary Sheet (by Line)'),
            ('top_sheet', 'Top Sheet (Department Totals)'),
            ('comparison', 'Comparison with Previous Month'),
            ('exceptions', 'Exception List'),
        ],
        required=True, default='salary_sheet',
    )
    run_ids = fields.Many2many('srijon.payslip.run', string='Payslip Runs', required=True)
    department_id = fields.Many2one('hr.department', string='Unit / Department / Line')

    def _get_report_pdf_action(self):
        return self.env.ref('srijon_hr_payroll.action_report_payroll_tables')

    def _get_slips(self):
        domain = [('run_id', 'in', self.run_ids.ids)]
        if self.department_id:
            domain.append(('department_id', 'child_of', self.department_id.id))
        slips = self.env['srijon.payslip'].search(domain)
        if not slips:
            raise UserError(self.env._('No payslips for this selection.'))
        return slips

    def _get_report_tables(self):
        self.ensure_one()
        return getattr(self, f'_tables_{self.report_type}')(self._get_slips())

    # ------------------------------------------------------------ helpers
    @api.model
    def _head_columns(self, slips):
        """One column per salary rule that has an amount, in rule order."""
        heads = {}
        for line in slips.line_ids.sorted(lambda l: (l.sequence, l.code)):
            if line.amount and line.code not in heads:
                heads[line.code] = {'key': f'r_{line.code}', 'label': line.name, 'type': 'money', 'total': True, 'digits': 0}
        return list(heads.values())

    @api.model
    def _amounts(self, slip):
        amounts = defaultdict(float)
        for line in slip.line_ids:
            amounts[f'r_{line.code}'] += line.amount
        return amounts

    @api.model
    def _slip_row(self, slip):
        worked = slip._get_worked()
        days = lambda code: worked[code].number_of_days if code in worked else 0.0  # noqa: E731
        return {
            'name': slip.employee_id.name, 'code': slip.employee_code or '', 'job': slip.job_id.name or '',
            'present': days('P'), 'absent': days('A'), 'leave': days('PL') + days('LWP'), 'off': days('WO') + days('H'),
            'ot_hours': worked['OT'].number_of_hours if 'OT' in worked else 0.0,
            **self._amounts(slip),
        }

    @api.model
    def _grouped_rows(self, slips, make_row):
        groups, serial = [], 0
        by_department = slips.grouped('department_id')
        for department in sorted(by_department, key=lambda d: d.complete_name or ''):
            rows = []
            for slip in by_department[department].sorted(lambda s: (s.employee_code or '', s.employee_id.name or '')):
                serial += 1
                rows.append({'sl': serial, **make_row(slip)})
            groups.append({'name': department.complete_name or self.env._('No Department'), 'rows': rows})
        return groups

    def _names(self):
        return ', '.join(self.run_ids.mapped('name'))

    @api.model
    def _signatures(self):
        _ = self.env._
        return [_('Prepared by'), _('HR Manager'), _('Accounts'), _('Approved by')]

    # ------------------------------------------------------------ reports
    @api.model
    def _salary_sheet_table(self, slips, subtitle):
        _ = self.env._
        columns = [
            {'key': 'sl', 'label': _('SL'), 'type': 'int', 'width': 6},
            {'key': 'name', 'label': _('Name')},
            {'key': 'code', 'label': _('Code')},
            {'key': 'job', 'label': _('Designation')},
            {'key': 'present', 'label': _('Present'), 'type': 'num'},
            {'key': 'absent', 'label': _('Absent'), 'type': 'num'},
            {'key': 'leave', 'label': _('Leave'), 'type': 'num'},
            {'key': 'off', 'label': _('Off / Holiday'), 'type': 'num'},
            {'key': 'ot_hours', 'label': _('OT Hours'), 'type': 'num', 'total': True},
            *self._head_columns(slips),
            {'key': 'signature', 'label': _('Signature'), 'width': 20},
        ]
        return {
            'title': _('Salary Sheet'), 'subtitle': subtitle, 'columns': columns,
            'groups': self._grouped_rows(slips, self._slip_row), 'signatures': self._signatures(), 'row_style': 'height: 30px;',
        }

    def _tables_salary_sheet(self, slips):
        return [self._salary_sheet_table(slips, self._names())]

    def _tables_top_sheet(self, slips):
        _ = self.env._
        heads = self._head_columns(slips)
        rows = []
        for department, recs in slips.grouped('department_id').items():
            row = defaultdict(float, line=department.complete_name or _('No Department'), count=len(recs))
            for slip in recs:
                for key, amount in self._amounts(slip).items():
                    row[key] += amount
                row['ot_hours'] += sum(d.number_of_hours for d in slip.worked_day_ids if d.code == 'OT')
            rows.append(row)
        rows.sort(key=lambda r: r['line'])
        columns = [
            {'key': 'line', 'label': _('Department / Line'), 'width': 28},
            {'key': 'count', 'label': _('Employees'), 'type': 'int', 'total': True},
            {'key': 'ot_hours', 'label': _('OT Hours'), 'type': 'num', 'total': True},
            *heads,
        ]
        return [{'title': _('Salary Top Sheet'), 'subtitle': self._names(), 'columns': columns,
                 'groups': [{'name': False, 'rows': rows}], 'signatures': self._signatures()}]

    def _tables_comparison(self, slips):
        _ = self.env._
        previous = slips._get_previous_net()
        columns = [
            {'key': 'line', 'label': _('Department / Line'), 'width': 28},
            {'key': 'count', 'label': _('Employees'), 'type': 'int', 'total': True},
            {'key': 'previous', 'label': _('Previous Net'), 'type': 'money', 'total': True},
            {'key': 'net', 'label': _('Current Net'), 'type': 'money', 'total': True},
            {'key': 'difference', 'label': _('Difference'), 'type': 'money', 'total': True},
            {'key': 'percent', 'label': _('Change %'), 'type': 'num'},
        ]
        rows = []
        for department, recs in slips.grouped('department_id').items():
            old = sum(previous.get(s.employee_id.id, 0.0) for s in recs)
            new = sum(recs.mapped('net_amount'))
            rows.append({'line': department.complete_name or _('No Department'), 'count': len(recs), 'previous': old, 'net': new,
                         'difference': new - old, 'percent': (new - old) * 100.0 / old if old else 0.0})
        rows.sort(key=lambda r: r['line'])
        return [{'title': _('Salary Comparison'), 'subtitle': self._names(), 'columns': columns, 'groups': [{'name': False, 'rows': rows}]}]

    def _tables_exceptions(self, slips):
        _ = self.env._
        slips = slips.filtered(lambda s: s.exception_note or s.salary_held)
        if not slips:
            raise UserError(_('No exceptions in this selection.'))
        columns = [
            {'key': 'sl', 'label': _('SL'), 'type': 'int', 'width': 6},
            {'key': 'name', 'label': _('Name')},
            {'key': 'code', 'label': _('Code')},
            {'key': 'gross', 'label': _('Gross'), 'type': 'money'},
            {'key': 'net', 'label': _('Net'), 'type': 'money', 'total': True},
            {'key': 'note', 'label': _('Exception'), 'width': 60},
        ]
        return [{'title': _('Payroll Exceptions'), 'subtitle': self._names(), 'columns': columns, 'groups': self._grouped_rows(slips, lambda slip: {
            'name': slip.employee_id.name, 'code': slip.employee_code or '', 'gross': slip.gross_amount, 'net': slip.net_amount,
            'note': ', '.join(filter(None, [_('Salary held') if slip.salary_held else '', slip.exception_note])),
        })}]
