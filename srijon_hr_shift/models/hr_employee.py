from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    default_shift_id = fields.Many2one(
        'srijon.hr.shift',
        related='version_id.default_shift_id',
        readonly=False,
        inherited=True,
        string='Default Shift',
    )
