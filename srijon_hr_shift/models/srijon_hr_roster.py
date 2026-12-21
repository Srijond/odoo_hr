from odoo import api, fields, models


class SrijonHrRoster(models.Model):
    _name = 'srijon.hr.roster'
    _description = 'Employee Shift Roster'
    _order = 'date desc, employee_id'

    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        ondelete='cascade',
        index=True,
    )
    department_id = fields.Many2one(
        'hr.department',
        related='employee_id.department_id',
        store=True,
        string='Department / Line',
    )
    date = fields.Date(
        string='Shift Date',
        required=True,
        index=True,
        help='For night shifts, this is the date the shift starts.',
    )
    shift_id = fields.Many2one(
        'srijon.hr.shift',
        string='Shift',
        required=True,
        ondelete='restrict',
    )
    is_off_day = fields.Boolean(string='Weekly Off / Rest Day', default=False)
    company_id = fields.Many2one(
        'res.company',
        related='employee_id.company_id',
        store=True,
    )
    note = fields.Char()

    _employee_date_unique = models.Constraint(
        'UNIQUE(employee_id, date)',
        'An employee can only have one roster entry per date.',
    )

    @api.model
    def get_employee_shift(self, employee, target_date):
        """Return the assigned roster shift for the date, or the employee's default shift."""
        roster = self.search([
            ('employee_id', '=', employee.id),
            ('date', '=', target_date),
        ], limit=1)
        if roster:
            return roster.shift_id, roster.is_off_day
        return employee.default_shift_id, False
