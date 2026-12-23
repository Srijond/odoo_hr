from odoo import api, models


class SrijonAttendancePunch(models.Model):
    _inherit = 'srijon.attendance.punch'

    @api.model
    def _is_work_date_locked(self, shift_map, employee, work_date):
        department = shift_map.timeline.at(employee.id, work_date).department_id
        locks = getattr(shift_map, 'period_locks', None)
        if locks is None:
            Period = self.env['srijon.attendance.period']
            first = Period.sudo().search([('state', '=', 'locked')], order='date_from', limit=1).date_from or work_date
            last = Period.sudo().search([('state', '=', 'locked')], order='date_to desc', limit=1).date_to or work_date
            locks = shift_map.period_locks = Period._get_locks(first, last)
        return locks.is_locked(department, employee.company_id, work_date)

    @api.model
    def _after_process(self, keys):
        super()._after_process(keys)
        dates = [key[1] for key in keys]
        employees = self.env['hr.employee'].browse({key[0] for key in keys})
        self.env['srijon.attendance.day']._generate(employees, min(dates), max(dates), only=keys)
