from odoo import fields, models
from odoo.exceptions import UserError
from odoo.addons.srijon_hr_shift.tools import ShiftMap


class SrijonAttendanceManualBulk(models.TransientModel):
    _name = 'srijon.attendance.manual.bulk'
    _description = 'Line-wise Bulk Manual Attendance'

    date = fields.Date(string='Date', required=True, default=fields.Date.today)
    department_id = fields.Many2one('hr.department', string='Department / Line', required=True)
    shift_id = fields.Many2one('srijon.hr.shift', string='Default Shift')
    line_ids = fields.One2many('srijon.attendance.manual.bulk.line', 'wizard_id', string='Employees')

    def action_load_employees(self):
        self.ensure_one()
        employees = self.env['srijon.attendance.generate']._get_employees(
            self.date, self.date, self.department_id).sorted(lambda e: (e.employee_code or '', e.name))
        if not employees:
            raise UserError(self.env._('No employees found in the selected Department / Line.'))
        days = {d.employee_id.id: d for d in self.env['srijon.attendance.day'].search([
            ('employee_id', 'in', employees.ids), ('date', '=', self.date)])}
        shift_map = ShiftMap(employees, self.date, self.date)
        lines = [(5, 0, 0)]
        for emp in employees:
            day = days.get(emp.id) or self.env['srijon.attendance.day']
            shift = self.shift_id or day.shift_id or shift_map.shift_on(emp.id, self.date)[0]
            bounds = shift_map.bounds(emp.id, self.date, shift) or (False, False)
            status = {'late': 'present', 'odd_entry': 'present', 'holiday': 'weekend'}.get(day.status, day.status) or 'present'
            lines.append((0, 0, {
                'employee_id': emp.id,
                'shift_id': shift.id,
                'status': status,
                'check_in': day.check_in or bounds[0],
                'check_out': day.check_out or bounds[1],
                'ot_hours': day.ot_hours,
                'ot_override': day.ot_override,
            }))
        self.line_ids = lines
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_apply(self):
        """Store the lines as corrections and recompute. Lines on leave are left to Time Off."""
        self.ensure_one()
        if not self.line_ids:
            raise UserError(self.env._('Load employees first before applying attendance.'))
        day_model = self.env['srijon.attendance.day'].with_context(srijon_skip_recompute=True)
        existing = {d.employee_id.id: d for d in day_model.search([
            ('employee_id', 'in', self.line_ids.employee_id.ids), ('date', '=', self.date)])}
        days = day_model
        for line in self.line_ids.filtered(lambda l: l.status != 'leave'):
            present = line.status == 'present'
            off_day_work = line.status == 'weekend' and line.ot_override
            if present and not (line.check_in and line.check_out):
                raise UserError(self.env._('Enter check-in and check-out for %s.', line.employee_id.name))
            vals = {
                'manual_status': line.status if line.status != 'present' else False,
                'manual_check_in': line.check_in if present or off_day_work else False,
                'manual_check_out': line.check_out if present or off_day_work else False,
                'ot_override': line.ot_override,
                'manual_ot_hours': line.ot_hours if line.ot_override else 0.0,
            }
            day = existing.get(line.employee_id.id)
            if day:
                day.write(vals)
            else:
                day = day_model.create({**vals, 'employee_id': line.employee_id.id, 'date': self.date})
            days |= day
            self._apply_shift(line)
        days._recompute()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Manual Attendance Saved'),
                'message': self.env._('Updated %(count)s job card(s) for %(date)s.', count=len(days), date=self.date),
                'type': 'success',
                'sticky': False,
            },
        }

    def _apply_shift(self, line):
        """A shift different from the planned one becomes a roster entry of that day."""
        shift, is_off = self.env['srijon.hr.roster'].get_employee_shift(line.employee_id, self.date)
        if line.shift_id and line.shift_id != shift:
            roster = self.env['srijon.hr.roster'].search([
                ('employee_id', '=', line.employee_id.id), ('date', '=', self.date)])
            if roster:
                roster.shift_id = line.shift_id
            elif shift or line.status == 'present':
                self.env['srijon.hr.roster'].create({
                    'employee_id': line.employee_id.id, 'date': self.date,
                    'shift_id': line.shift_id.id, 'is_off_day': is_off})


class SrijonAttendanceManualBulkLine(models.TransientModel):
    _name = 'srijon.attendance.manual.bulk.line'
    _description = 'Bulk Manual Attendance Line'

    wizard_id = fields.Many2one('srijon.attendance.manual.bulk', required=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    employee_code = fields.Char(related='employee_id.employee_code', string='Code')
    shift_id = fields.Many2one('srijon.hr.shift', string='Shift')
    status = fields.Selection(
        [
            ('present', 'Present'),
            ('absent', 'Absent'),
            ('leave', 'Leave (from Time Off)'),
            ('weekend', 'Weekend / Off'),
        ],
        default='present',
        required=True,
    )
    check_in = fields.Datetime(string='Check In')
    check_out = fields.Datetime(string='Check Out')
    ot_override = fields.Boolean(string='Set OT Manually')
    ot_hours = fields.Float(string='OT Hours')
