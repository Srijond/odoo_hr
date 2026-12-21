from odoo import fields, models
from odoo.exceptions import UserError


class SrijonAttendancePeriod(models.Model):
    _name = 'srijon.attendance.period'
    _description = 'Monthly Attendance Lock Period'
    _order = 'date_from desc, id desc'

    name = fields.Char(required=True)
    date_from = fields.Date(string='Date From', required=True)
    date_to = fields.Date(string='Date To', required=True)
    department_id = fields.Many2one('hr.department', string='Unit / Department')
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
    )
    state = fields.Selection(
        [
            ('open', 'Open'),
            ('locked', 'Locked'),
        ],
        default='open',
        required=True,
    )
    locked_by_id = fields.Many2one('res.users', string='Locked By', readonly=True)
    lock_date = fields.Datetime(string='Locked On', readonly=True)
    unlock_reason = fields.Text(string='Last Unlock Reason')
    unlock_history = fields.Text(string='Unlock Audit Log', readonly=True)

    def action_lock(self):
        for rec in self:
            rec.write({
                'state': 'locked',
                'locked_by_id': self.env.user.id,
                'lock_date': fields.Datetime.now(),
            })

    def action_unlock(self):
        for rec in self:
            if not self.env.user.has_group('hr.group_hr_manager'):
                raise UserError(self.env._('Only HR Managers can unlock a locked attendance period.'))
            if not rec.unlock_reason:
                raise UserError(self.env._('Please enter an Unlock Reason before unlocking this period.'))
            log_line = '%s | %s | %s' % (
                fields.Datetime.to_string(fields.Datetime.now()),
                self.env.user.name,
                rec.unlock_reason,
            )
            existing_log = (rec.unlock_history + '\n') if rec.unlock_history else ''
            rec.write({
                'state': 'open',
                'unlock_history': existing_log + log_line,
            })

    def _is_date_locked(self, target_date, department=False):
        domain = [
            ('state', '=', 'locked'),
            ('date_from', '<=', target_date),
            ('date_to', '>=', target_date),
        ]
        periods = self.search(domain)
        for p in periods:
            if not p.department_id:
                return True
            if department and department.id == p.department_id.id:
                return True
        return False
