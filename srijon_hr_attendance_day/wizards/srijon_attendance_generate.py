from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


class SrijonAttendanceGenerate(models.TransientModel):
    _name = 'srijon.attendance.generate'
    _description = 'Generate Daily Job Cards'

    date_from = fields.Date(required=True, default=lambda self: fields.Date.context_today(self) - timedelta(days=1))
    date_to = fields.Date(required=True, default=fields.Date.context_today)
    department_id = fields.Many2one('hr.department', string='Unit / Department / Line')
    employee_ids = fields.Many2many('hr.employee', string='Employees')

    @api.model
    def _get_employees(self, date_from, date_to, department=None, employees=None):
        domain = [('company_id', 'in', self.env.companies.ids)]
        if employees:
            domain.append(('id', 'in', employees.ids))
        elif department:
            domain.append(('department_id', 'child_of', department.id))
        return self.env['hr.employee'].with_context(active_test=False).search(domain)._srijon_employed_between(date_from, date_to)

    def action_generate(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(self.env._('Date From must be on or before Date To.'))
        if (self.date_to - self.date_from).days > 62:
            raise UserError(self.env._('Generate at most two months at a time.'))
        employees = self._get_employees(self.date_from, self.date_to, self.department_id, self.employee_ids)
        if not employees:
            raise UserError(self.env._('No employees found.'))
        count = self.env['srijon.attendance.day']._generate(employees, self.date_from, self.date_to)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Job Cards'),
                'message': self.env._('%(count)s job card(s) created or updated for %(employees)s employee(s). Locked days are not changed.',
                                      count=count, employees=len(employees)),
                'type': 'success',
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
