from odoo import fields, models


class HrVersion(models.Model):
    _inherit = 'hr.version'

    grade_id = fields.Many2one(
        'srijon.hr.grade',
        string='Pay Grade',
        tracking=True,
    )
    gross_wage = fields.Monetary(
        string='Gross Salary',
        currency_field='currency_id',
        tracking=True,
        groups='hr.group_hr_user',
    )
    is_ot_eligible = fields.Boolean(
        string='OT Eligible',
        default=True,
        tracking=True,
    )
