from odoo import fields, models


class HrVersion(models.Model):
    _inherit = 'hr.version'

    default_shift_id = fields.Many2one(
        'srijon.hr.shift',
        string='Default Shift',
        tracking=True,
    )
