from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

DATE_FIELDS = {
    'request_date_from', 'request_date_to', 'date_from', 'date_to', 'employee_id', 'work_entry_type_id',
    'request_date_from_period', 'request_date_to_period',
}


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def _srijon_day_ranges(self):
        return [(leave.employee_id, leave.request_date_from, leave.request_date_to)
                for leave in self.sudo() if leave.state == 'validate' and leave.employee_id and leave.request_date_from]

    def _srijon_check_lock(self):
        for employee, date_from, date_to in self._srijon_day_ranges():
            locks = self.env['srijon.attendance.period']._get_locks(date_from, date_to)
            for offset in range((date_to - date_from).days + 1):
                day_date = date_from + timedelta(days=offset)
                if locks.is_locked(employee._get_version(day_date).department_id, employee.company_id, day_date):
                    raise UserError(self.env._(
                        'The leave of %(employee)s touches the locked attendance period (%(date)s).',
                        employee=employee.name, date=day_date))

    def _srijon_sync_days(self, ranges):
        for employee, date_from, date_to in ranges:
            self.env['srijon.attendance.day']._generate(employee, date_from, date_to)

    @api.model_create_multi
    def create(self, vals_list):
        leaves = super().create(vals_list)
        leaves._srijon_check_lock()
        self._srijon_sync_days(leaves._srijon_day_ranges())
        return leaves

    def write(self, vals):
        if 'state' not in vals and not DATE_FIELDS & vals.keys():
            return super().write(vals)
        # A no-op rewrite of the same state must not hit the lock.
        changes = DATE_FIELDS & vals.keys() or any(leave.state != vals['state'] for leave in self)
        if not changes:
            return super().write(vals)
        self._srijon_check_lock()
        ranges = self._srijon_day_ranges()
        result = super().write(vals)
        self._srijon_check_lock()
        self._srijon_sync_days(ranges + self._srijon_day_ranges())
        return result

    def unlink(self):
        self._srijon_check_lock()
        ranges = self._srijon_day_ranges()
        result = super().unlink()
        self._srijon_sync_days(ranges)
        return result

    @api.constrains('request_date_from', 'request_date_to', 'work_entry_type_id', 'state', 'employee_id')
    def _check_srijon_limits(self):
        for leave in self.sudo():
            leave_type = leave.work_entry_type_id
            if leave.state in ('refuse', 'cancel') or not leave.request_date_from or not leave.request_date_to:
                continue
            days = (leave.request_date_to - leave.request_date_from).days + 1
            if leave_type.srijon_max_request_days and days > leave_type.srijon_max_request_days:
                raise ValidationError(self.env._(
                    '%(type)s: maximum %(max)s calendar days per request, requested %(days)s.',
                    type=leave_type.name, max=leave_type.srijon_max_request_days, days=days))
            if leave_type.srijon_max_requests and self.sudo().search_count([
                ('employee_id', '=', leave.employee_id.id),
                ('work_entry_type_id', '=', leave_type.id),
                ('state', 'not in', ('refuse', 'cancel')),
            ]) > leave_type.srijon_max_requests:
                raise ValidationError(self.env._(
                    '%(type)s can be taken at most %(max)s times.', type=leave_type.name, max=leave_type.srijon_max_requests))
            if leave_type.srijon_min_service_months:
                start = leave.employee_id._get_first_contract_date()
                if start and fields.Date.add(start, months=leave_type.srijon_min_service_months) > leave.request_date_from:
                    raise ValidationError(self.env._(
                        '%(type)s requires %(months)s months of service.',
                        type=leave_type.name, months=leave_type.srijon_min_service_months))
