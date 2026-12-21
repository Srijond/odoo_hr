from datetime import datetime, time, timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


class SrijonAttendanceDay(models.Model):
    _name = 'srijon.attendance.day'
    _description = 'Daily Job Card'
    _order = 'date desc, employee_id'

    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True, ondelete='cascade')
    department_id = fields.Many2one('hr.department', related='employee_id.department_id', store=True, string='Department / Line')
    date = fields.Date(string='Date', required=True, index=True)
    shift_id = fields.Many2one('srijon.hr.shift', string='Shift')
    period_id = fields.Many2one('srijon.attendance.period', string='Period', ondelete='set null')
    check_in = fields.Datetime(string='Check In')
    check_out = fields.Datetime(string='Check Out')
    worked_hours = fields.Float(string='Worked Hours')
    late_minutes = fields.Integer(string='Late (Min)')
    early_out_minutes = fields.Integer(string='Early Out (Min)')
    ot_hours = fields.Float(string='OT Hours')
    ot_limit_breached = fields.Boolean(string='OT Limit Breached', default=False)
    is_night_shift_day = fields.Boolean(string='Night Shift Day', default=False)
    status = fields.Selection(
        [
            ('present', 'Present'),
            ('late', 'Late'),
            ('absent', 'Absent'),
            ('leave', 'Leave'),
            ('holiday', 'Public Holiday'),
            ('weekend', 'Weekend / Off'),
            ('odd_entry', 'Odd Entry'),
        ],
        string='Status',
        default='absent',
        required=True,
        index=True,
    )
    note = fields.Char()
    company_id = fields.Many2one('res.company', related='employee_id.company_id', store=True)

    _employee_date_unique = models.Constraint(
        'UNIQUE(employee_id, date)',
        'Only one Daily Job Card is allowed per employee and date.',
    )

    def _check_not_locked(self, target_date, department=False):
        if self.env['srijon.attendance.period']._is_date_locked(target_date, department):
            raise UserError(self.env._('Attendance period for %s is locked. Unlock it first.', target_date))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('date'):
                emp = self.env['hr.employee'].browse(vals['employee_id']) if vals.get('employee_id') else False
                self._check_not_locked(vals['date'], emp.department_id if emp else False)
        return super().create(vals_list)

    def write(self, vals):
        for rec in self:
            rec._check_not_locked(rec.date, rec.department_id)
        return super().write(vals)

    def action_recompute_day(self):
        for rec in self:
            rec._compute_from_attendance()

    def _compute_from_attendance(self):
        self.ensure_one()
        shift, is_off = self.env['srijon.hr.roster'].get_employee_shift(self.employee_id, self.date)
        if shift and not self.shift_id:
            self.shift_id = shift.id
        shift = self.shift_id

        # Check approved leave
        leave = self.env['hr.leave'].search([
            ('employee_id', '=', self.employee_id.id),
            ('state', '=', 'validate'),
            ('request_date_from', '<=', self.date),
            ('request_date_to', '>=', self.date),
        ], limit=1)
        if leave:
            self.write({
                'status': 'leave',
                'worked_hours': 0.0,
                'late_minutes': 0,
                'early_out_minutes': 0,
                'ot_hours': 0.0,
                'ot_limit_breached': False,
                'note': leave.work_entry_type_id.name if hasattr(leave, 'work_entry_type_id') and leave.work_entry_type_id else 'Leave',
            })
            return

        if is_off:
            self.write({'status': 'weekend', 'late_minutes': 0, 'early_out_minutes': 0, 'ot_hours': 0.0})
            return

        day_start = datetime.combine(self.date, time.min)
        day_end = datetime.combine(self.date, time.max)
        att = self.env['hr.attendance'].search([
            ('employee_id', '=', self.employee_id.id),
            ('check_in', '>=', day_start),
            ('check_in', '<=', day_end),
        ], order='check_in asc', limit=1)

        if not att and not self.check_in and not self.check_out:
            self.write({
                'status': 'absent',
                'worked_hours': 0.0,
                'late_minutes': 0,
                'early_out_minutes': 0,
                'ot_hours': 0.0,
                'ot_limit_breached': False,
            })
            return

        cin = att.check_in if att else self.check_in
        cout = att.check_out if att else self.check_out
        if not cin or not cout:
            self.write({
                'check_in': cin,
                'check_out': cout,
                'status': 'odd_entry',
                'worked_hours': 0.0,
                'late_minutes': 0,
                'early_out_minutes': 0,
                'ot_hours': 0.0,
            })
            return

        worked = round((cout - cin).total_seconds() / 3600.0, 2)
        late_min = 0
        early_min = 0
        ot_hours = 0.0
        is_night = bool(shift and shift.is_night_shift)

        if shift:
            local_in = fields.Datetime.context_timestamp(self, cin)
            local_out = fields.Datetime.context_timestamp(self, cout)
            shift_start_h = int(shift.start_hour)
            shift_start_m = int(round((shift.start_hour - shift_start_h) * 60))
            expected_in = local_in.replace(hour=shift_start_h, minute=shift_start_m, second=0, microsecond=0)
            if is_night and local_in.hour < 12:
                expected_in -= timedelta(days=1)

            shift_end_h = int(shift.end_hour)
            shift_end_m = int(round((shift.end_hour - shift_end_h) * 60))
            expected_end_date = expected_in.date() + (timedelta(days=1) if is_night else timedelta(days=0))
            expected_out = local_out.replace(
                year=expected_end_date.year,
                month=expected_end_date.month,
                day=expected_end_date.day,
                hour=shift_end_h,
                minute=shift_end_m,
                second=0,
                microsecond=0,
            )

            diff_in = (local_in - expected_in).total_seconds() / 60.0
            if diff_in > (shift.grace_minutes or 0):
                late_min = int(diff_in)

            diff_out = (expected_out - local_out).total_seconds() / 60.0
            if diff_out > 0:
                early_min = int(diff_out)
            else:
                extra_min = abs(diff_out) - (shift.ot_start_after_minutes or 0)
                if extra_min > 0:
                    ot_hours = shift.round_ot_hours(extra_min)

        ot_limit = (shift.max_daily_ot_hours if shift else 2.0) or 2.0
        status = 'late' if late_min > 0 else 'present'
        self.write({
            'check_in': cin,
            'check_out': cout,
            'worked_hours': worked,
            'late_minutes': late_min,
            'early_out_minutes': early_min,
            'ot_hours': ot_hours,
            'ot_limit_breached': ot_hours > ot_limit,
            'is_night_shift_day': is_night,
            'status': status,
        })
