from datetime import timedelta

from odoo import api, models
from odoo.exceptions import UserError
from odoo.addons.srijon_hr_attendance_device.tools import SYSTEM_TOKEN
from odoo.addons.srijon_hr_shift.tools import ShiftMap


class HrAttendance(models.Model):
    _inherit = 'hr.attendance'

    def _is_day_sync_skipped(self):
        """The punch import updates the job cards itself."""
        return self.env.context.get('srijon_skip_day_sync') is SYSTEM_TOKEN

    def _srijon_day_keys(self, check_lock=True):
        """``(employee_id, work_date)`` of the attendances; raises when one is locked."""
        records = self.sudo().filtered(lambda a: a.check_in and a.employee_id and not a.source_attendance_id)
        if not records:
            return set()
        dates = [d.date() for d in records.mapped('check_in')]
        date_from, date_to = min(dates) - timedelta(days=1), max(dates) + timedelta(days=1)
        shift_map = ShiftMap(records.employee_id, date_from, date_to)
        locks = self.env['srijon.attendance.period']._get_locks(date_from, date_to)
        keys = set()
        for att in records:
            key = (att.employee_id.id, shift_map.work_date(att.employee_id.id, att.check_in))
            keys.add(key)
            department = shift_map.timeline.at(*key).department_id
            if check_lock and locks.is_locked(department, att.employee_id.company_id, key[1]):
                raise UserError(self.env._('Attendance period for %s is locked. Unlock it first.', key[1]))
        return keys

    def _srijon_sync_days(self, keys):
        if keys:
            dates = [key[1] for key in keys]
            employees = self.env['hr.employee'].browse({key[0] for key in keys})
            self.env['srijon.attendance.day']._generate(employees, min(dates), max(dates), only=keys)

    @api.model_create_multi
    def create(self, vals_list):
        attendances = super().create(vals_list)
        if not self._is_day_sync_skipped():
            self._srijon_sync_days(attendances._srijon_day_keys())
        return attendances

    def write(self, vals):
        if self._is_day_sync_skipped() or not {'check_in', 'check_out', 'employee_id', 'state'} & vals.keys():
            return super().write(vals)
        time_changed = bool({'check_in', 'check_out', 'employee_id'} & vals.keys()) or vals.get('state') == 'refused'
        keys = self._srijon_day_keys(check_lock=time_changed)
        result = super().write(vals)
        self._srijon_sync_days(keys | self._srijon_day_keys(check_lock=time_changed))
        return result

    def unlink(self):
        keys = set() if self._is_day_sync_skipped() else self._srijon_day_keys()
        result = super().unlink()
        self._srijon_sync_days(keys)
        return result
