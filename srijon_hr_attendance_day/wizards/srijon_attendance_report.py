from collections import defaultdict
from datetime import UTC
from zoneinfo import ZoneInfo

from odoo import fields, models
from odoo.exceptions import UserError


class SrijonAttendanceReport(models.TransientModel):
    _name = 'srijon.attendance.report'
    _description = 'Attendance Reports'
    _inherit = ['srijon.report.table']

    report_type = fields.Selection(
        [
            ('job_card', 'Job Card (Employee-wise)'),
            ('summary', 'Monthly Attendance Summary'),
            ('manpower', 'Daily Line Manpower'),
            ('late_absent', 'Late / Absent / Odd Entry List'),
            ('ot', 'Overtime Register'),
            ('ot_breach', 'OT Limit Breach List'),
            ('leave', 'Leave Register'),
        ],
        required=True, default='job_card',
    )
    date_from = fields.Date(required=True, default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(required=True, default=fields.Date.context_today)
    department_id = fields.Many2one('hr.department', string='Unit / Department / Line')
    employee_ids = fields.Many2many('hr.employee', string='Employees')

    def _get_report_pdf_action(self):
        return self.env.ref('srijon_hr_attendance_day.action_report_attendance_tables')

    def _get_days(self, extra=()):
        domain = [
            ('date', '>=', self.date_from), ('date', '<=', self.date_to),
            ('company_id', 'in', self.env.companies.ids), *extra]
        if self.employee_ids:
            domain.append(('employee_id', 'in', self.employee_ids.ids))
        elif self.department_id:
            domain.append(('department_id', 'child_of', self.department_id.id))
        return self.env['srijon.attendance.day'].search(domain, order='date')

    def _get_report_tables(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(self.env._('Date From must be on or before Date To.'))
        tables = getattr(self, f'_tables_{self.report_type}')()
        if not tables or not any(table['groups'] for table in tables):
            raise UserError(self.env._('Nothing to report for this selection.'))
        return tables

    # ------------------------------------------------------------ helpers
    def _subtitle(self):
        parts = ['%s - %s' % (self.date_from.strftime('%d/%m/%Y'), self.date_to.strftime('%d/%m/%Y'))]
        if self.department_id:
            parts.append(self.department_id.complete_name)
        return ' | '.join(parts)

    def _title(self):
        return dict(self._fields['report_type']._description_selection(self.env))[self.report_type]

    def _time(self, day, value):
        if not value:
            return ''
        return value.replace(tzinfo=UTC).astimezone(ZoneInfo(day.company_id.tz or 'UTC')).strftime('%H:%M')

    def _by_department(self, rows):
        """Group ``(department, sort key, row)`` tuples and number the rows."""
        grouped = defaultdict(list)
        for department, sort_key, row in rows:
            grouped[department.complete_name or self.env._('No Department')].append((sort_key, row))
        groups, serial = [], 0
        for name in sorted(grouped):
            ordered = [row for _key, row in sorted(grouped[name], key=lambda item: item[0])]
            for row in ordered:
                serial += 1
                row['sl'] = serial
            groups.append({'name': name, 'rows': ordered})
        return groups

    def _employee_cols(self):
        _ = self.env._
        return [
            {'key': 'sl', 'label': _('SL'), 'type': 'int', 'width': 6},
            {'key': 'name', 'label': _('Name')},
            {'key': 'code', 'label': _('Code')},
            {'key': 'job', 'label': _('Designation')},
        ]

    def _employee_row(self, employee):
        employee = employee.sudo()
        return {'name': employee.name, 'code': employee.employee_code or '', 'job': employee.job_id.name or ''}

    def _sort_key(self, employee):
        return (employee.employee_code or '', employee.name or '', employee.id)

    # ------------------------------------------------------------ reports
    def _tables_job_card(self):
        _ = self.env._
        columns = [
            {'key': 'date', 'label': _('Date')},
            {'key': 'shift', 'label': _('Shift')},
            {'key': 'in', 'label': _('In')},
            {'key': 'out', 'label': _('Out')},
            {'key': 'worked', 'label': _('Worked Hours'), 'type': 'num', 'total': True},
            {'key': 'late', 'label': _('Late (Min)'), 'type': 'int', 'total': True},
            {'key': 'early', 'label': _('Early Out (Min)'), 'type': 'int', 'total': True},
            {'key': 'ot', 'label': _('OT Hours'), 'type': 'num', 'total': True},
            {'key': 'status', 'label': _('Status')},
            {'key': 'note', 'label': _('Remarks')},
        ]
        labels = dict(self.env['srijon.attendance.day']._fields['status']._description_selection(self.env))
        tables = []
        days_by_employee = self._get_days().grouped('employee_id')
        for employee in sorted(days_by_employee, key=self._sort_key):
            days = days_by_employee[employee]
            info = self._employee_row(employee)
            counts = defaultdict(int)
            for day in days:
                counts[day.status] += 1
            tables.append({
                'title': _('Job Card'),
                'subtitle': ' | '.join(filter(None, [
                    f"{info['name']} [{info['code']}]", info['job'], days[-1].department_id.complete_name, self._subtitle(),
                    _('Present %(present)s, Absent %(absent)s, Leave %(leave)s, Off %(off)s, Odd %(odd)s',
                      present=counts['present'] + counts['late'], absent=counts['absent'], leave=counts['leave'],
                      off=counts['weekend'] + counts['holiday'], odd=counts['odd_entry']),
                ])),
                'columns': columns,
                'groups': [{'name': False, 'rows': [{
                    'date': day.date.strftime('%d/%m/%Y %a'),
                    'shift': day.shift_id.name or '',
                    'in': self._time(day, day.check_in),
                    'out': self._time(day, day.check_out),
                    'worked': day.worked_hours,
                    'late': day.late_minutes,
                    'early': day.early_out_minutes,
                    'ot': day.ot_hours,
                    'status': labels[day.status],
                    'note': day.note or '',
                } for day in days]}],
                'signatures': [_('Employee'), _('Time Keeper'), _('HR Manager')],
            })
        return tables

    def _tables_summary(self):
        _ = self.env._
        columns = self._employee_cols() + [
            {'key': 'present', 'label': _('Present'), 'type': 'num', 'total': True},
            {'key': 'late', 'label': _('Late'), 'type': 'int', 'total': True},
            {'key': 'absent', 'label': _('Absent'), 'type': 'int', 'total': True},
            {'key': 'leave', 'label': _('Leave'), 'type': 'num', 'total': True},
            {'key': 'off', 'label': _('Weekly Off'), 'type': 'int', 'total': True},
            {'key': 'holiday', 'label': _('Holiday'), 'type': 'int', 'total': True},
            {'key': 'odd', 'label': _('Odd'), 'type': 'int', 'total': True},
            {'key': 'days', 'label': _('Days'), 'type': 'int', 'total': True},
            {'key': 'ot', 'label': _('OT Hours'), 'type': 'num', 'total': True},
        ]
        rows = []
        for employee, days in self._get_days().grouped('employee_id').items():
            count = lambda *statuses: len(days.filtered(lambda d: d.status in statuses))  # noqa: E731
            half = sum(days.filtered(lambda d: d.leave_days == 0.5).mapped('leave_days'))
            worked = days.filtered(lambda d: d.status in ('present', 'late'))
            rows.append((days[-1].department_id, self._sort_key(employee), {
                **self._employee_row(employee),
                'present': len(worked) - sum(worked.mapped('leave_days')),
                'late': len(days.filtered('late_minutes')),
                'absent': count('absent'),
                'leave': sum(days.mapped('leave_days')) if half else count('leave'),
                'off': count('weekend'),
                'holiday': count('holiday'),
                'odd': count('odd_entry'),
                'days': len(days),
                'ot': sum(days.mapped('ot_hours')),
            }))
        return [{'title': self._title(), 'subtitle': self._subtitle(), 'columns': columns,
                 'groups': self._by_department(rows), 'signatures': [_('Prepared by'), _('Checked by'), _('Approved by')]}]

    def _tables_manpower(self):
        _ = self.env._
        columns = [
            {'key': 'date', 'label': _('Date')},
            {'key': 'line', 'label': _('Department / Line')},
            {'key': 'total', 'label': _('On Roll'), 'type': 'int', 'total': True},
            {'key': 'present', 'label': _('Present'), 'type': 'int', 'total': True},
            {'key': 'late', 'label': _('Of Which Late'), 'type': 'int', 'total': True},
            {'key': 'absent', 'label': _('Absent'), 'type': 'int', 'total': True},
            {'key': 'leave', 'label': _('Leave'), 'type': 'int', 'total': True},
            {'key': 'off', 'label': _('Off / Holiday'), 'type': 'int', 'total': True},
            {'key': 'rate', 'label': _('Absent %'), 'type': 'num'},
            {'key': 'ot', 'label': _('OT Hours'), 'type': 'num', 'total': True},
        ]
        groups = []
        for date, days in self._get_days().grouped('date').items():
            rows = []
            for department, recs in days.grouped('department_id').items():
                absent = len(recs.filtered(lambda d: d.status == 'absent'))
                off = len(recs.filtered(lambda d: d.status in ('weekend', 'holiday')))
                due = len(recs) - off
                rows.append({
                    'date': date.strftime('%d/%m/%Y'),
                    'line': department.complete_name or _('No Department'),
                    'total': len(recs),
                    'present': len(recs.filtered(lambda d: d.check_in or d.check_out or d.status in ('present', 'late'))),
                    'late': len(recs.filtered('late_minutes')),
                    'absent': absent,
                    'leave': len(recs.filtered(lambda d: d.status == 'leave')),
                    'off': off,
                    'rate': 100.0 * absent / due if due else 0.0,
                    'ot': sum(recs.mapped('ot_hours')),
                })
            groups.append({'name': date.strftime('%d/%m/%Y %A'), 'rows': sorted(rows, key=lambda r: r['line'])})
        return [{'title': self._title(), 'subtitle': self._subtitle(), 'columns': columns, 'groups': groups}]

    def _tables_late_absent(self):
        _ = self.env._
        labels = dict(self.env['srijon.attendance.day']._fields['status']._description_selection(self.env))
        columns = self._employee_cols() + [
            {'key': 'date', 'label': _('Date')},
            {'key': 'status', 'label': _('Status')},
            {'key': 'in', 'label': _('In')},
            {'key': 'out', 'label': _('Out')},
            {'key': 'late', 'label': _('Late (Min)'), 'type': 'int'},
        ]
        days = self._get_days([('status', 'in', ('late', 'absent', 'odd_entry'))])
        rows = [(day.department_id, (day.date, *self._sort_key(day.employee_id)), {
            **self._employee_row(day.employee_id),
            'date': day.date.strftime('%d/%m/%Y'),
            'status': labels[day.status],
            'in': self._time(day, day.check_in),
            'out': self._time(day, day.check_out),
            'late': day.late_minutes,
        }) for day in days]
        return [{'title': self._title(), 'subtitle': self._subtitle(), 'columns': columns, 'groups': self._by_department(rows)}]

    def _tables_ot(self):
        _ = self.env._
        columns = self._employee_cols() + [
            {'key': 'days', 'label': _('OT Days'), 'type': 'int', 'total': True},
            {'key': 'normal', 'label': _('Working Day OT'), 'type': 'num', 'total': True},
            {'key': 'off', 'label': _('Off / Holiday OT'), 'type': 'num', 'total': True},
            {'key': 'total', 'label': _('Total OT'), 'type': 'num', 'total': True},
            {'key': 'breach', 'label': _('Limit Breach Days'), 'type': 'int', 'total': True},
        ]
        rows = []
        for employee, days in self._get_days([('ot_hours', '>', 0)]).grouped('employee_id').items():
            off = sum(days.filtered(lambda d: d.status in ('weekend', 'holiday')).mapped('ot_hours'))
            total = sum(days.mapped('ot_hours'))
            rows.append((days[-1].department_id, self._sort_key(employee), {
                **self._employee_row(employee), 'days': len(days), 'normal': total - off, 'off': off, 'total': total,
                'breach': len(days.filtered('ot_limit_breached')),
            }))
        return [{'title': self._title(), 'subtitle': self._subtitle(), 'columns': columns, 'groups': self._by_department(rows)}]

    def _tables_ot_breach(self):
        _ = self.env._
        columns = self._employee_cols() + [
            {'key': 'date', 'label': _('Date')},
            {'key': 'shift', 'label': _('Shift')},
            {'key': 'in', 'label': _('In')},
            {'key': 'out', 'label': _('Out')},
            {'key': 'ot', 'label': _('OT Hours'), 'type': 'num', 'total': True},
        ]
        rows = [(day.department_id, (day.date, *self._sort_key(day.employee_id)), {
            **self._employee_row(day.employee_id),
            'date': day.date.strftime('%d/%m/%Y'),
            'shift': day.shift_id.name or '',
            'in': self._time(day, day.check_in),
            'out': self._time(day, day.check_out),
            'ot': day.ot_hours,
        }) for day in self._get_days([('ot_limit_breached', '=', True)])]
        return [{'title': self._title(), 'subtitle': self._subtitle(), 'columns': columns, 'groups': self._by_department(rows)}]

    def _tables_leave(self):
        """Allocated, taken (to the end date) and balance per leave type, from Odoo Time Off."""
        _ = self.env._
        employees = self.employee_ids or self.env['srijon.attendance.generate']._get_employees(
            self.date_from, self.date_to, self.department_id)
        types = self.env['hr.work.entry.type'].search([('srijon_entitlement', '!=', False)], order='sequence')
        balances = types.sudo().get_allocation_data(employees, self.date_to) if types and employees else {}
        other = defaultdict(float)
        for employee, leave_days in self.env['srijon.attendance.day']._read_group([
            ('employee_id', 'in', employees.ids), ('leave_type_id', '!=', False), ('leave_type_id', 'not in', types.ids),
            ('date', '>=', self.date_from), ('date', '<=', self.date_to),
        ], ['employee_id'], ['leave_days:sum']):
            other[employee] = leave_days
        columns = self._employee_cols()
        for leave_type in types:
            short = leave_type.display_code or leave_type.name
            columns += [
                {'key': f'a{leave_type.id}', 'label': _('%s Entitled', short), 'type': 'num'},
                {'key': f't{leave_type.id}', 'label': _('%s Taken', short), 'type': 'num', 'total': True},
                {'key': f'b{leave_type.id}', 'label': _('%s Balance', short), 'type': 'num'},
            ]
        columns.append({'key': 'other', 'label': _('Other Leave in Period'), 'type': 'num', 'total': True})
        rows = []
        for employee in employees:
            row = {**self._employee_row(employee), 'other': other[employee]}
            for data in balances.get(employee, ()):
                type_id = data[3]
                row[f'a{type_id}'] = data[1]['max_leaves']
                row[f't{type_id}'] = data[1]['leaves_taken']
                row[f'b{type_id}'] = data[1]['remaining_leaves']
            rows.append((employee.department_id, self._sort_key(employee), row))
        return [{'title': self._title(), 'subtitle': self._subtitle(), 'columns': columns, 'groups': self._by_department(rows)}]
