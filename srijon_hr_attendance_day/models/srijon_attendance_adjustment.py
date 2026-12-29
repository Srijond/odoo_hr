from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date
from odoo.addons.srijon_hr_attendance_device.tools import SYSTEM_TOKEN

APPROVAL_FIELDS = {'state', 'approved_by_id', 'approved_date'}


class SrijonAttendanceAdjustment(models.Model):
    _name = 'srijon.attendance.adjustment'
    _description = 'Attendance Adjustment Request'
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'

    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True, tracking=True)
    department_id = fields.Many2one('hr.department', related='employee_id.department_id', store=True, string='Department / Line')
    date = fields.Date(string='Attendance Date', required=True, tracking=True, help='For a night shift: the date the shift started.')
    adjustment_type = fields.Selection(
        [
            ('missing_in', 'Missing In-Punch'),
            ('missing_out', 'Missing Out-Punch'),
            ('late', 'Waive Late'),
            ('early_out', 'Waive Early Out'),
            ('absent', 'Was Present (Not Absent)'),
        ],
        string='Type',
        required=True,
        default='missing_in',
        tracking=True,
    )
    requested_check_in = fields.Datetime(string='Requested Check In', tracking=True)
    requested_check_out = fields.Datetime(string='Requested Check Out', tracking=True)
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
        readonly=True,
        copy=False,
        tracking=True,
    )
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    approved_date = fields.Datetime(string='Approved On', readonly=True, copy=False)

    @api.depends('employee_id', 'date')
    def _compute_display_name(self):
        for rec in self:
            parts = [rec.employee_id.name, rec.date and format_date(self.env, rec.date)]
            rec.display_name = ' - '.join(filter(None, parts)) or self.env._('New')

    @api.constrains('adjustment_type', 'requested_check_in', 'requested_check_out')
    def _check_times(self):
        for rec in self:
            if rec.adjustment_type == 'missing_in' and not rec.requested_check_in:
                raise ValidationError(self.env._('Enter the requested check-in time.'))
            if rec.adjustment_type == 'missing_out' and not rec.requested_check_out:
                raise ValidationError(self.env._('Enter the requested check-out time.'))
            if rec.requested_check_in and rec.requested_check_out and rec.requested_check_in >= rec.requested_check_out:
                raise ValidationError(self.env._('Check-out must be after check-in.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            # Set explicitly: a value could also come from a default_* context key.
            start = {'state': 'draft', 'approved_by_id': False, 'approved_date': False}
            vals_list = [{**vals, **start} for vals in vals_list]
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and self.env.context.get('srijon_adjustment_action') is not SYSTEM_TOKEN:
            if APPROVAL_FIELDS & vals.keys():
                raise UserError(self.env._('Use the buttons to change the status of an adjustment.'))
            if 'approved' in self.mapped('state'):
                raise UserError(self.env._('An approved adjustment cannot be changed.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_approved(self):
        if 'approved' in self.mapped('state'):
            raise UserError(self.env._('An approved adjustment cannot be deleted.'))

    def _check_not_locked(self):
        for rec in self:
            employee = rec.employee_id.sudo()
            department = employee._get_version(rec.date).department_id
            if self.env['srijon.attendance.period']._is_date_locked(rec.date, department, employee.company_id):
                raise UserError(self.env._('Attendance period for %s is locked.', rec.date))

    def _check_approver(self):
        if not self.env.su and not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(self.env._('Only HR can approve or reject adjustments.'))

    def _set_state(self, vals):
        self.with_context(srijon_adjustment_action=SYSTEM_TOKEN).write(vals)

    def action_submit(self):
        self._check_not_locked()
        self.filtered(lambda r: r.state == 'draft')._set_state({'state': 'submitted'})

    def action_approve(self):
        self._check_approver()
        self._check_not_locked()
        day_model = self.env['srijon.attendance.day'].with_context(srijon_skip_recompute=True)
        for rec in self.filtered(lambda r: r.state == 'submitted'):
            day = day_model.search([('employee_id', '=', rec.employee_id.id), ('date', '=', rec.date)], limit=1)
            if not day:
                day = day_model.create({'employee_id': rec.employee_id.id, 'date': rec.date})
            day.write(rec._get_correction_vals())
            day._recompute()
            rec._set_state({
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approved_date': fields.Datetime.now(),
            })

    def _get_correction_vals(self):
        self.ensure_one()
        vals = {}
        if self.requested_check_in:
            vals['manual_check_in'] = self.requested_check_in
        if self.requested_check_out:
            vals['manual_check_out'] = self.requested_check_out
        if self.adjustment_type == 'late':
            vals['late_waived'] = True
        elif self.adjustment_type == 'early_out':
            vals['early_waived'] = True
        elif self.adjustment_type == 'absent':
            vals['manual_status'] = 'present'
        return vals

    def action_reject(self):
        self._check_approver()
        self.filtered(lambda r: r.state == 'submitted')._set_state({'state': 'rejected'})

    def action_reset_draft(self):
        self._check_not_locked()
        self.filtered(lambda r: r.state in ('submitted', 'rejected'))._set_state({'state': 'draft'})
