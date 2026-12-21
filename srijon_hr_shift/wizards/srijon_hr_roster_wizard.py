from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError


class SrijonHrRosterWizard(models.TransientModel):
    _name = 'srijon.hr.roster.wizard'
    _description = 'Bulk Assign Shift Roster'

    department_id = fields.Many2one('hr.department', string='Department / Line')
    employee_ids = fields.Many2many('hr.employee', string='Employees')
    date_from = fields.Date(string='Date From', required=True, default=fields.Date.today)
    date_to = fields.Date(string='Date To', required=True, default=fields.Date.today)
    shift_id = fields.Many2one('srijon.hr.shift', string='Shift', required=True)
    is_off_day = fields.Boolean(string='Mark as Off Day', default=False)
    overwrite_existing = fields.Boolean(string='Overwrite Existing Entries', default=True)

    def action_assign(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(self.env._('Date From must be on or before Date To.'))
        employees = self.employee_ids
        if not employees and self.department_id:
            employees = self.env['hr.employee'].search([
                ('department_id', 'child_of', self.department_id.id),
            ])
        if not employees:
            raise UserError(self.env._('Select a Department/Line or at least one Employee.'))

        roster_model = self.env['srijon.hr.roster']
        current = self.date_from
        created = 0
        updated = 0
        while current <= self.date_to:
            existing = roster_model.search([
                ('employee_id', 'in', employees.ids),
                ('date', '=', current),
            ])
            existing_by_emp = {rec.employee_id.id: rec for rec in existing}
            to_create = []
            for emp in employees:
                if emp.id in existing_by_emp:
                    if self.overwrite_existing:
                        existing_by_emp[emp.id].write({
                            'shift_id': self.shift_id.id,
                            'is_off_day': self.is_off_day,
                        })
                        updated += 1
                else:
                    to_create.append({
                        'employee_id': emp.id,
                        'date': current,
                        'shift_id': self.shift_id.id,
                        'is_off_day': self.is_off_day,
                    })
            if to_create:
                roster_model.create(to_create)
                created += len(to_create)
            current += timedelta(days=1)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Roster Assigned'),
                'message': self.env._('Created: %s, Updated: %s roster entries.', created, updated),
                'type': 'success',
                'sticky': False,
            },
        }
