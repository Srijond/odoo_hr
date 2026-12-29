from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.addons.srijon_hr_attendance_device.tools import SYSTEM_TOKEN


class PeriodLocks:
    """Locked periods overlapping a date range, answered without a query per employee."""

    def __init__(self, env, date_from, date_to):
        periods = env['srijon.attendance.period'].sudo().search([
            ('state', '=', 'locked'),
            ('date_from', '<=', date_to),
            ('date_to', '>=', date_from),
        ])
        self._locks = [(p.company_id.id, p.department_id.id, p.date_from, p.date_to) for p in periods]

    def is_locked(self, department, company, date):
        if not self._locks:
            return False
        ancestors = None
        for company_id, department_id, date_from, date_to in self._locks:
            if not date_from <= date <= date_to or (company_id and company_id != company.id):
                continue
            if not department_id:
                return True
            if ancestors is None:
                ancestors = {int(i) for i in (department.sudo().parent_path or '').split('/') if i}
            if department_id in ancestors:
                return True
        return False


class SrijonAttendancePeriod(models.Model):
    _name = 'srijon.attendance.period'
    _description = 'Monthly Attendance Lock Period'
    _inherit = ['mail.thread']
    _order = 'date_from desc, id desc'

    name = fields.Char(required=True)
    date_from = fields.Date(string='Date From', required=True)
    date_to = fields.Date(string='Date To', required=True)
    department_id = fields.Many2one(
        'hr.department', string='Unit / Department',
        help='Locks this department and everything below it. Empty: the whole company.',
    )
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
        readonly=True,
        copy=False,
        tracking=True,
    )
    locked_by_id = fields.Many2one('res.users', string='Locked By', readonly=True, copy=False)
    lock_date = fields.Datetime(string='Locked On', readonly=True, copy=False)
    unlock_reason = fields.Text(string='Last Unlock Reason', copy=False)
    unlock_history = fields.Text(string='Unlock Audit Log', readonly=True, copy=False)

    missing_card_count = fields.Integer(string='Missing Job Cards', readonly=True, copy=False)
    incomplete_count = fields.Integer(string='Odd / Incomplete Entries', readonly=True, copy=False)
    pending_adjustment_count = fields.Integer(string='Adjustments to Approve', readonly=True, copy=False)
    pending_leave_count = fields.Integer(string='Leaves to Approve', readonly=True, copy=False)
    unmatched_punch_count = fields.Integer(string='Punches with Unknown Card', readonly=True, copy=False)
    last_check = fields.Datetime(string='Last Month Check', readonly=True, copy=False)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        if any(p.date_from > p.date_to for p in self):
            raise ValidationError(self.env._('Date From must be on or before Date To.'))

    def write(self, vals):
        if {'date_from', 'date_to', 'department_id', 'company_id'} & vals.keys() and 'locked' in self.mapped('state'):
            raise UserError(self.env._('Unlock the period before changing its dates or department.'))
        if 'state' in vals and self.env.context.get('srijon_period_action') is not SYSTEM_TOKEN and not self.env.su:
            raise UserError(self.env._('Use the Lock and Unlock buttons.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_locked(self):
        if 'locked' in self.mapped('state'):
            raise UserError(self.env._('A locked attendance period cannot be deleted.'))

    # ------------------------------------------------------------ month check
    def _get_employees(self):
        """Everyone who worked at least one day of the period, leavers included."""
        self.ensure_one()
        domain = [('company_id', '=', self.company_id.id)]
        if self.department_id:
            domain.append(('department_id', 'child_of', self.department_id.id))
        return self.env['hr.employee'].sudo().with_context(active_test=False).search(domain)._srijon_employed_between(
            self.date_from, self.date_to)

    def action_month_check(self):
        for period in self:
            employees = period._get_employees()
            in_period = [
                ('employee_id', 'in', employees.ids),
                ('date', '>=', period.date_from),
                ('date', '<=', period.date_to),
            ]
            day_model = self.env['srijon.attendance.day'].sudo()
            period.sudo().write({
                'missing_card_count': day_model._count_missing(employees, period.date_from, period.date_to),
                'incomplete_count': day_model.search_count(in_period + [('is_incomplete', '=', True)]),
                'pending_adjustment_count': self.env['srijon.attendance.adjustment'].sudo().search_count(
                    in_period + [('state', '=', 'submitted')]),
                'pending_leave_count': self.env['hr.leave'].sudo().search_count([
                    ('employee_id', 'in', employees.ids),
                    ('state', 'in', ('confirm', 'validate1')),
                    ('request_date_from', '<=', period.date_to),
                    ('request_date_to', '>=', period.date_from),
                ]),
                'unmatched_punch_count': self.env['srijon.attendance.punch'].sudo().search_count([
                    ('state', '=', 'unmatched'),
                    ('company_id', '=', period.company_id.id),
                    ('punch_date', '>=', period.date_from),
                    ('punch_date', '<=', period.date_to),
                ]),
                'last_check': fields.Datetime.now(),
            })

    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group('hr.group_hr_manager'):
            raise UserError(self.env._('Only HR Managers can lock or unlock an attendance period.'))

    def action_generate_days(self):
        for period in self:
            self.env['srijon.attendance.day']._generate(period._get_employees(), period.date_from, period.date_to)
            period.action_month_check()

    def action_lock(self):
        self._check_manager()
        for period in self.filtered(lambda p: p.state == 'open'):
            if period.date_to >= fields.Date.context_today(self):
                raise UserError(self.env._('The period %s is not over yet.', period.name))
            period.action_month_check()
            if period.missing_card_count or period.incomplete_count or period.pending_adjustment_count or period.pending_leave_count:
                if not self.env.context.get('srijon_force_lock'):
                    raise UserError(self.env._(
                        'Finish the pending work first, or use "Lock Anyway":\n'
                        '- Missing job cards: %(cards)s\n- Odd / incomplete entries: %(odd)s\n'
                        '- Adjustments to approve: %(adjustments)s\n- Leaves to approve: %(leaves)s',
                        cards=period.missing_card_count, odd=period.incomplete_count,
                        adjustments=period.pending_adjustment_count, leaves=period.pending_leave_count))
                period.message_post(body=self.env._('Locked with pending work.'))
            period.with_context(srijon_period_action=SYSTEM_TOKEN).write({
                'state': 'locked',
                'locked_by_id': self.env.user.id,
                'lock_date': fields.Datetime.now(),
            })
            self.env['hr.leave.allocation'].sudo()._srijon_sync_allocations(period._get_employees())

    def action_unlock(self):
        self._check_manager()
        for period in self.filtered(lambda p: p.state == 'locked'):
            if not (period.unlock_reason or '').strip():
                raise UserError(self.env._('Please enter an Unlock Reason before unlocking this period.'))
            log_line = '%s | %s | %s' % (
                fields.Datetime.to_string(fields.Datetime.now()), self.env.user.name, period.unlock_reason)
            period.with_context(srijon_period_action=SYSTEM_TOKEN).write({
                'state': 'open',
                'unlock_history': '\n'.join(filter(None, [period.unlock_history, log_line])),
                'unlock_reason': False,
            })
            period.message_post(body=self.env._('Unlocked: %s', log_line))

    # ------------------------------------------------------------ locks
    @api.model
    def _get_locks(self, date_from, date_to):
        return PeriodLocks(self.env, date_from, date_to)

    @api.model
    def _is_date_locked(self, target_date, department=False, company=False):
        return self._get_locks(target_date, target_date).is_locked(
            department or self.env['hr.department'], company or (department and department.company_id) or self.env.company, target_date)

    @api.model
    def _create_month(self, any_date):
        """Open company period of the month of ``any_date``."""
        first = any_date.replace(day=1)
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        return self.create({'name': first.strftime('%B %Y'), 'date_from': first, 'date_to': last})
