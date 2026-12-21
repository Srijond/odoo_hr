from odoo import fields, models
from odoo.exceptions import UserError


class SrijonAttendanceAdjustment(models.Model):
    _name = 'srijon.attendance.adjustment'
    _description = 'Attendance Adjustment Request'
    _order = 'date desc, id desc'

    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True)
    department_id = fields.Many2one('hr.department', related='employee_id.department_id', store=True, string='Department / Line')
    date = fields.Date(string='Attendance Date', required=True)
    adjustment_type = fields.Selection(
        [
            ('missing_in', 'Missing In-Punch'),
            ('missing_out', 'Missing Out-Punch'),
            ('late', 'Late Adjustment'),
            ('early_out', 'Early Out Adjustment'),
            ('absent', 'Absent Adjustment'),
        ],
        string='Type',
        required=True,
        default='missing_in',
    )
    requested_check_in = fields.Datetime(string='Requested Check In')
    requested_check_out = fields.Datetime(string='Requested Check Out')
    reason = fields.Text(required=True)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('submitted', 'To Approve'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        default='draft',
        required=True,
    )
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True)
    approved_date = fields.Datetime(string='Approved On', readonly=True)

    def _check_not_locked(self):
        for rec in self:
            if self.env['srijon.attendance.period']._is_date_locked(rec.date, rec.department_id):
                raise UserError(self.env._('Attendance period for %s is locked.', rec.date))

    def action_submit(self):
        self._check_not_locked()
        self.write({'state': 'submitted'})

    def action_approve(self):
        self._check_not_locked()
        day_model = self.env['srijon.attendance.day']
        for rec in self:
            day = day_model.search([
                ('employee_id', '=', rec.employee_id.id),
                ('date', '=', rec.date),
            ], limit=1)
            if not day:
                day = day_model.create({
                    'employee_id': rec.employee_id.id,
                    'date': rec.date,
                })
            vals = {}
            if rec.requested_check_in:
                vals['check_in'] = rec.requested_check_in
            if rec.requested_check_out:
                vals['check_out'] = rec.requested_check_out
            if vals:
                day.write(vals)
            day._compute_from_attendance()
            rec.write({
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approved_date': fields.Datetime.now(),
            })

    def action_reject(self):
        self.write({'state': 'rejected'})

    def action_reset_draft(self):
        self._check_not_locked()
        self.write({'state': 'draft'})
