from datetime import datetime, time, timedelta

from odoo import fields, models
from odoo.exceptions import UserError


class SrijonAttendanceManualBulk(models.TransientModel):
    _name = 'srijon.attendance.manual.bulk'
    _description = 'Line-wise Bulk Manual Attendance'

    date = fields.Date(string='Date', required=True, default=fields.Date.today)
    department_id = fields.Many2one('hr.department', string='Department / Line', required=True)
    shift_id = fields.Many2one('srijon.hr.shift', string='Default Shift')
    line_ids = fields.One2many('srijon.attendance.manual.bulk.line', 'wizard_id', string='Employees')

    def action_load_employees(self):
        self.ensure_one()
        employees = self.env['hr.employee'].search([
            ('department_id', 'child_of', self.department_id.id),
        ], order='employee_code, name')
        if not employees:
            raise UserError(self.env._('No employees found in the selected Department / Line.'))

        day_model = self.env['srijon.attendance.day']
        existing_days = day_model.search([
            ('employee_id', 'in', employees.ids),
            ('date', '=', self.date),
        ])
        day_by_emp = {d.employee_id.id: d for d in existing_days}

        lines = [(5, 0, 0)]
        for emp in employees:
            day = day_by_emp.get(emp.id)
            shift = day.shift_id if day and day.shift_id else (self.shift_id or emp.default_shift_id)
            default_in = False
            default_out = False
            if day and day.check_in:
                default_in = day.check_in
            elif shift:
                sh = int(shift.start_hour)
                sm = int(round((shift.start_hour - sh) * 60))
                default_in = datetime.combine(self.date, time(sh, sm))
            if day and day.check_out:
                default_out = day.check_out
            elif shift:
                eh = int(shift.end_hour)
                em = int(round((shift.end_hour - eh) * 60))
                end_date = self.date + (timedelta(days=1) if shift.is_night_shift else timedelta(days=0))
                default_out = datetime.combine(end_date, time(eh, em))

            lines.append((0, 0, {
                'employee_id': emp.id,
                'shift_id': shift.id if shift else False,
                'status': day.status if day else 'present',
                'check_in': default_in,
                'check_out': default_out,
                'ot_hours': day.ot_hours if day else 0.0,
                'note': day.note if day else False,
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
        self.ensure_one()
        if self.env['srijon.attendance.period']._is_date_locked(self.date, self.department_id):
            raise UserError(self.env._('Attendance period for %s is locked. Unlock it first.', self.date))
        if not self.line_ids:
            raise UserError(self.env._('Load employees first before applying attendance.'))

        day_model = self.env['srijon.attendance.day']
        att_model = self.env['hr.attendance']
        count = 0
        for line in self.line_ids:
            day = day_model.search([
                ('employee_id', '=', line.employee_id.id),
                ('date', '=', self.date),
            ], limit=1)
            vals = {
                'shift_id': line.shift_id.id if line.shift_id else False,
                'status': line.status,
                'check_in': line.check_in if line.status in ('present', 'late', 'odd_entry') else False,
                'check_out': line.check_out if line.status in ('present', 'late') else False,
                'ot_hours': line.ot_hours if line.status in ('present', 'late') else 0.0,
                'note': line.note,
            }
            if day:
                day.write(vals)
            else:
                vals.update({'employee_id': line.employee_id.id, 'date': self.date})
                day = day_model.create(vals)

            if line.status in ('present', 'late') and line.check_in:
                day_start = datetime.combine(self.date, time.min)
                day_end = datetime.combine(self.date, time.max)
                att = att_model.search([
                    ('employee_id', '=', line.employee_id.id),
                    ('check_in', '>=', day_start),
                    ('check_in', '<=', day_end),
                ], limit=1)
                if att:
                    att.write({'check_in': line.check_in, 'check_out': line.check_out})
                else:
                    att_model.create({
                        'employee_id': line.employee_id.id,
                        'check_in': line.check_in,
                        'check_out': line.check_out,
                    })
            count += 1

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Manual Attendance Saved'),
                'message': self.env._('Updated %s employee job card(s) for %s.', count, self.date),
                'type': 'success',
                'sticky': False,
            },
        }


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
            ('late', 'Late'),
            ('absent', 'Absent'),
            ('leave', 'Leave'),
            ('weekend', 'Weekend / Off'),
            ('odd_entry', 'Odd Entry'),
        ],
        default='present',
        required=True,
    )
    check_in = fields.Datetime(string='Check In')
    check_out = fields.Datetime(string='Check Out')
    ot_hours = fields.Float(string='OT Hours')
    note = fields.Char()
