from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import SrijonAttendanceCommon

# What a client could send through the API to look like the attendance modules themselves.
FORGED_CONTEXTS = [{}] + [
    {key: value}
    for key in ('srijon_period_action', 'srijon_adjustment_action', 'srijon_day_engine', 'srijon_skip_day_sync')
    for value in (True, 'SYSTEM_TOKEN')
]


@tagged('post_install', '-at_install', 'srijon')
class TestAttendanceAccessRights(SrijonAttendanceCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = {'company_id': cls.company.id, 'company_ids': cls.company.ids}
        cls.officer = new_test_user(
            cls.env, 'att_officer', groups='hr.group_hr_user,hr_attendance.group_hr_attendance_manager', **company)
        cls.manager = new_test_user(cls.env, 'att_manager', groups='hr.group_hr_manager', **company)

    def _assert_forged_denied(self, action):
        for context in FORGED_CONTEXTS:
            with self.subTest(context=context), self.assertRaises((AccessError, UserError)):
                action(context)

    def test_locked_month_stays_locked(self):
        self._punch(('90001', '2026-11-02 07:55'), ('90001', '2026-11-02 17:00'))
        self._generate(self.rahima, date(2026, 11, 1), date(2026, 11, 30))
        day = self._day(self.rahima, date(2026, 11, 2))
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.rahima.id)], limit=1)
        open_day = self._generate(self.rahima, date(2026, 12, 1))
        period = self.env['srijon.attendance.period'].create({
            'name': 'Nov', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30)})
        period.with_user(self.manager).with_context(srijon_force_lock=True).action_lock()

        self._assert_forged_denied(
            lambda context: period.with_user(self.manager).with_context(**context).write({'state': 'open'}))
        self._assert_forged_denied(
            lambda context: day.with_user(self.officer).with_context(**context).write({'manual_ot_hours': 9, 'ot_override': True}))
        self._assert_forged_denied(
            lambda context: day.with_user(self.manager).with_context(**context).unlink())
        self._assert_forged_denied(
            lambda context: open_day.with_user(self.officer).with_context(**context).write({'date': date(2026, 11, 2)}))
        self._assert_forged_denied(
            lambda context: attendance.with_user(self.officer).with_context(**context).write({
                'check_out': self._utc('2026-11-02 23:00')}))
        self._assert_forged_denied(
            lambda context: attendance.with_user(self.officer).with_context(**context).unlink())
        with self.assertRaises(UserError):
            period.with_user(self.manager).action_unlock()  # no reason given

    def test_adjustment_needs_approval(self):
        Adjustment = self.env['srijon.attendance.adjustment'].with_user(self.officer)
        vals = {'employee_id': self.rahima.id, 'date': date(2026, 11, 2), 'adjustment_type': 'absent', 'reason': 'x'}
        for context, extra in (({}, {'state': 'approved'}), ({'default_state': 'approved'}, {}),
                               ({'default_approved_by_id': self.manager.id}, {})):
            request = Adjustment.with_context(**context).create({**vals, **extra})
            self.assertEqual((request.state, request.approved_by_id.id), ('draft', False))
        self._assert_forged_denied(
            lambda context: request.with_context(**context).write({'state': 'approved'}))
        self._assert_forged_denied(
            lambda context: request.with_context(**context).write({'approved_by_id': self.manager.id}))
        request.action_submit()
        request.action_approve()
        self.assertEqual((request.state, request.approved_by_id), ('approved', self.officer))
        self._assert_forged_denied(lambda context: request.with_context(**context).write({'reason': 'changed'}))

    def test_device_token_is_for_managers(self):
        device = self.env['srijon.attendance.device'].create({'name': 'Gate', 'machine_id': 'G1', 'company_id': self.company.id})
        with self.assertRaises(AccessError):
            device.with_user(self.officer).action_generate_token()
        with self.assertRaises(AccessError):
            device.with_user(self.officer).write({'api_token': 'x' * 40})
        with self.assertRaises(AccessError):
            device.with_user(self.officer).read(['api_token'])
        device.with_user(self.manager).action_generate_token()
        self.assertEqual(len(device.api_token), 43)
