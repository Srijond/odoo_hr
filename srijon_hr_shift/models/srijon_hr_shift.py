from odoo import api, fields, models


class SrijonHrShift(models.Model):
    _name = 'srijon.hr.shift'
    _description = 'HR Shift Definition'
    _order = 'sequence, code, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
    )

    start_hour = fields.Float(
        string='Start Time',
        required=True,
        default=8.0,
        help='Shift start time in 24-hour decimal format (e.g., 8.0 = 08:00, 20.0 = 20:00).',
    )
    end_hour = fields.Float(
        string='End Time',
        required=True,
        default=17.0,
        help='Shift end time in 24-hour decimal format (e.g., 17.0 = 17:00, 5.0 = 05:00 next day).',
    )
    break_hours = fields.Float(
        string='Break Duration (Hours)',
        default=1.0,
    )
    is_night_shift = fields.Boolean(
        string='Night Shift (Crosses Midnight)',
        compute='_compute_is_night_shift',
        store=True,
        readonly=False,
        help='True if the shift ends on the following calendar day.',
    )
    planned_hours = fields.Float(
        string='Planned Work Hours',
        compute='_compute_planned_hours',
        store=True,
    )

    grace_minutes = fields.Integer(
        string='Grace Time (Minutes)',
        default=5,
        help='Minutes allowed after start time without being marked late.',
    )
    late_limit_minutes = fields.Integer(
        string='Late Limit (Minutes)',
        default=15,
        help='A late arrival above this limit counts against the late policy (late = absent ratio, attendance bonus).',
    )
    early_out_limit_minutes = fields.Integer(
        string='Early Out Limit (Minutes)',
        default=0,
        help='Leaving early by this many minutes or less is ignored.',
    )
    ot_start_after_minutes = fields.Integer(
        string='OT Starts After End (Minutes)',
        default=0,
    )
    ot_rounding_minutes = fields.Integer(
        string='OT Rounding Step (Minutes)',
        default=lambda self: self.env['ir.config_parameter'].sudo().get_int('srijon_hr.default_ot_rounding', 30),
        help='Overtime minutes are floored to multiples of this value (e.g., 30 min = 0.5 hr).',
    )
    max_daily_ot_hours = fields.Float(
        string='Daily OT Limit (Hours)',
        default=lambda self: self.env['ir.config_parameter'].sudo().get_float('srijon_hr.default_daily_ot_limit', 2.0),
    )
    in_window_before_hours = fields.Float(
        string='In-Punch Window Before Start (Hours)',
        default=3.0,
    )
    out_window_after_hours = fields.Float(
        string='Out-Punch Window After End (Hours)',
        default=6.0,
    )

    _code_company_unique = models.Constraint(
        'UNIQUE(code, company_id)',
        'Shift code must be unique per company.',
    )

    @api.depends('start_hour', 'end_hour')
    def _compute_is_night_shift(self):
        for shift in self:
            shift.is_night_shift = shift.end_hour <= shift.start_hour

    @api.depends('start_hour', 'end_hour', 'break_hours', 'is_night_shift')
    def _compute_planned_hours(self):
        for shift in self:
            span = shift.end_hour - shift.start_hour
            if shift.is_night_shift:
                span += 24.0
            shift.planned_hours = max(0.0, span - (shift.break_hours or 0.0))

    def round_ot_hours(self, raw_ot_minutes):
        """Floor overtime minutes using the shift's rounding step and return hours."""
        self.ensure_one()
        if raw_ot_minutes <= 0:
            return 0.0
        step = self.ot_rounding_minutes or 1
        rounded_minutes = (int(raw_ot_minutes) // step) * step
        return round(rounded_minutes / 60.0, 2)
