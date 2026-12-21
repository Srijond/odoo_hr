from odoo import fields, models


class SrijonAttendancePolicy(models.Model):
    _name = 'srijon.attendance.policy'
    _description = 'Attendance Policy'
    _order = 'name'

    name = fields.Char(required=True)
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
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
    )
    active = fields.Boolean(default=True)
