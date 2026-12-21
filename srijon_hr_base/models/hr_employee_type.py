from odoo import fields, models


class HrEmployeeType(models.Model):
    _inherit = 'hr.employee.type'

    sequence_id = fields.Many2one(
        'ir.sequence',
        string='Employee Code Sequence',
        help='If set, new employees of this type automatically receive a code from this sequence.',
    )
    code_prefix = fields.Char(
        string='Code Prefix',
        help='Reference prefix (e.g., W-, S-) for employee codes of this type.',
    )
