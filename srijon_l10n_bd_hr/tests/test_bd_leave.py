from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.srijon_hr_attendance_day.tests.common import SrijonAttendanceCommon


@tagged('post_install', '-at_install', 'srijon')
class TestBdLeave(SrijonAttendanceCommon):

    def _type(self, code):
        return self.env.ref(f'srijon_l10n_bd_hr.bd_leave_type_{code}')

    def _leave(self, employee, code, start, end):
        leave = self.env['hr.leave'].create({
            'employee_id': employee.id, 'work_entry_type_id': self._type(code).id,
            'request_date_from': start, 'request_date_to': end})
        leave._action_validate()
        return leave

    def _allocated(self, employee, code):
        return sum(self.env['hr.leave.allocation'].search([
            ('employee_id', '=', employee.id), ('work_entry_type_id', '=', self._type(code).id),
            ('state', '=', 'validate')]).mapped('number_of_days'))

    def test_leave_types_offered_in_request(self):
        leave = self.env['hr.leave'].new({'employee_id': self.rahima.id})
        for code in ('cl', 'sl', 'el', 'ml', 'lwp'):
            self.assertIn(self._type(code), leave.allowed_work_entry_type_ids._origin)

    def test_yearly_entitlement(self):
        joiner = self._employee('Joiner', '90010', contract_date_start=date(2026, 7, 1), date_version=date(2026, 7, 1))
        Allocation = self.env['hr.leave.allocation']
        for _i in range(2):
            Allocation._srijon_sync_allocations(self.rahima | joiner, today=date(2026, 11, 10))
        self.assertEqual((self._allocated(self.rahima, 'cl'), self._allocated(self.rahima, 'sl')), (10, 14))
        self.assertEqual(self._allocated(joiner, 'cl'), 5)

    def test_earned_leave_from_present_days(self):
        joiner = self._employee('New', '90011', contract_date_start=date(2026, 7, 1), date_version=date(2026, 7, 1))
        self.env['srijon.attendance.day'].create([
            {'employee_id': emp.id, 'date': date(2026, 10, d), 'status': 'present'}
            for emp in (self.rahima, joiner) for d in range(1, 29)])
        self.env['hr.leave.allocation']._srijon_sync_allocations(self.rahima | joiner, today=date(2026, 11, 10))
        self.assertEqual(self._allocated(self.rahima, 'el'), 2.0)
        self.assertEqual(self._allocated(joiner, 'el'), 0.0, 'No earned leave in the first year')

    def test_leave_on_job_card_and_refuse(self):
        self.env['hr.leave.allocation']._srijon_sync_allocations(self.rahima, today=date(2026, 11, 1))
        leave = self._leave(self.rahima, 'cl', date(2026, 11, 5), date(2026, 11, 7))
        self.assertEqual(leave.number_of_days, 2)
        statuses = lambda: [self._day(self.rahima, date(2026, 11, d)).status for d in (5, 6, 7)]  # noqa: E731
        self.assertEqual(statuses(), ['leave', 'weekend', 'leave'])
        leave.action_refuse()
        self.assertEqual(statuses(), ['absent', 'weekend', 'absent'])

    def test_maternity(self):
        self._leave(self.rahima, 'ml', date(2026, 7, 1), date(2026, 10, 28))
        self.assertEqual(self._day(self.rahima, date(2026, 7, 3)).status, 'leave')
        with self.assertRaises(ValidationError):
            self._leave(self.rahima, 'ml', date(2027, 7, 1), date(2027, 10, 29))

    def test_holidays_through_odoo_loader(self):
        Leaves = self.env['resource.calendar.leaves'].with_context(allowed_company_ids=self.company.ids)
        data = Leaves._prepare_public_holidays_data(date(2027, 1, 1), date(2027, 12, 31))
        self.assertEqual(len(data['prepared_public_holidays'][self.company.id]), 27)
        Leaves.create(data['prepared_public_holidays'][self.company.id])
        self.env['srijon.attendance.day'].create({'employee_id': self.rahima.id, 'date': date(2027, 12, 16)})
        holidays = self.env['srijon.attendance.day']._load_holidays(self.rahima, date(2027, 12, 14), date(2027, 12, 18))
        self.assertEqual([key[2] for key in holidays], [date(2027, 12, 16)])
        again = Leaves._prepare_public_holidays_data(date(2027, 1, 1), date(2027, 12, 31))
        self.assertFalse(again['prepared_public_holidays'])
