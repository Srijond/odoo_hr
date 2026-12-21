from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    is_attendance_bonus = fields.Boolean(
        related='version_id.is_attendance_bonus',
        readonly=False,
        inherited=True,
        string='Attendance Bonus Eligible',
    )
    is_nightbill = fields.Boolean(
        related='version_id.is_nightbill',
        readonly=False,
        inherited=True,
        string='Night Bill Eligible',
    )
    is_tiffinbill = fields.Boolean(
        related='version_id.is_tiffinbill',
        readonly=False,
        inherited=True,
        string='Tiffin Bill Eligible',
    )
    is_shiftallowance = fields.Boolean(
        related='version_id.is_shiftallowance',
        readonly=False,
        inherited=True,
        string='Shift Allowance Eligible',
    )
    is_doublemachine = fields.Boolean(
        related='version_id.is_doublemachine',
        readonly=False,
        inherited=True,
        string='Double Machine Operator',
    )
    is_pieceworker = fields.Boolean(
        related='version_id.is_pieceworker',
        readonly=False,
        inherited=True,
        string='Piece Worker',
    )
