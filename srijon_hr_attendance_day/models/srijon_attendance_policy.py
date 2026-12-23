from odoo import api, fields, models


class SrijonAttendancePolicy(models.Model):
    _name = 'srijon.attendance.policy'
    _description = 'Attendance Policy'
    _order = 'name'

    name = fields.Char(required=True)
    department_id = fields.Many2one(
        'hr.department', string='Unit / Department',
        help='Empty: applies to the whole company. The closest department policy wins.',
    )
    late_to_absent_ratio = fields.Integer(
        string='Lates Equal 1 Absent',
        default=3,
        help='Number of late days counted as 1 day late-absent (e.g., 3 lates = 1 absent). Set 0 to disable.',
    )
    bonus_max_late_days = fields.Integer(
        string='Max Late Days for Attendance Bonus',
        default=2,
        help='Maximum late arrivals allowed in a month while remaining eligible for attendance bonus.',
    )
    off_day_work = fields.Selection(
        [
            ('ot', 'All hours are overtime'),
            ('regular', 'Regular day (no overtime)'),
        ],
        string='Work on Weekly Off / Holiday',
        default='ot',
        required=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
    )
    active = fields.Boolean(default=True)

    @api.model
    def _get_for(self, department, company):
        """Closest policy of the department or its parents, else the company policy."""
        policies = self.sudo().search([('company_id', 'in', (company.id, False))], order='company_id, id')
        by_department = {p.department_id.id: p for p in reversed(policies)}
        ancestors = [int(i) for i in (department.sudo().parent_path or '').split('/') if i]
        for department_id in reversed(ancestors):
            if department_id in by_department:
                return by_department[department_id]
        return by_department.get(False, self.browse())
