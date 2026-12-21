from odoo import fields, models


class HrVersion(models.Model):
    _inherit = 'hr.version'

    is_attendance_bonus = fields.Boolean(
        string='Attendance Bonus Eligible',
        default=True,
        tracking=True,
    )
    is_nightbill = fields.Boolean(
        string='Night Bill Eligible',
        default=False,
        tracking=True,
    )
    is_tiffinbill = fields.Boolean(
        string='Tiffin Bill Eligible',
        default=False,
        tracking=True,
    )
    is_shiftallowance = fields.Boolean(
        string='Shift Allowance Eligible',
        default=False,
        tracking=True,
    )
    is_doublemachine = fields.Boolean(
        string='Double Machine Operator',
        default=False,
        tracking=True,
    )
    is_pieceworker = fields.Boolean(
        string='Piece Worker',
        default=False,
        tracking=True,
    )
