from odoo import fields, models


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    org_level = fields.Selection(
        [
            ('unit', 'Unit'),
            ('floor', 'Floor'),
            ('section', 'Section'),
            ('line', 'Line'),
            ('other', 'Other'),
        ],
        string='Garments Level',
        default='other',
    )
    daily_ot_limit = fields.Float(
        string='Daily OT Limit (Hours)',
        default=2.0,
        help='Warning threshold for daily overtime hours in this unit/section/line.',
    )
