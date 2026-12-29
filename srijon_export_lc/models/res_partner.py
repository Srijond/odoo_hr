from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    export_require_double_check = fields.Boolean(
        string='Require Double Check (Maker–Checker)',
        help=(
            'Require a second user to review and approve export bank submissions '
            'for this buyer before they can be submitted to the bank.'
        ),
    )
