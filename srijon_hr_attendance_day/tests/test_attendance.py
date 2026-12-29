import io
from datetime import date, datetime

import openpyxl

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools.binary import BinaryBytes

from .common import SrijonAttendanceCommon


@tagged('post_install', '-at_install', 'srijon')
class TestAttendance(SrijonAttendanceCommon):
    # November 2026: the 1st is a Sunday, Fridays are 6, 13, 20, 27.

    def test_punch_to_job_card_in_local_time(self):
        self._punch(('90001', '2026-11-02 07:55'), ('90001', '2026-11-02 19:05'))
        day = self._day(self.rahima, date(2026, 11, 2))
        self.assertEqual(day.status, 'present')
        self.assertEqual(day.late_minutes, 0)
        self.assertEqual(day.check_in, self._utc('2026-11-02 07:55'))
        self.assertEqual(day.worked_hours, 8.0)
        self.assertEqual(day.ot_hours, 2.0)
        self.assertFalse(day.ot_limit_breached)

    def test_resend_and_double_punch(self):
        rows = (('90001', '2026-11-02 07:55'), ('90001', '2026-11-02 07:55:30'), ('90001', '2026-11-02 17:00'))
        first, summary = self._punch(*rows)
        self.assertEqual(summary['imported'], 3)
        self.assertEqual(first.filtered(lambda p: p.state == 'duplicate').punch_datetime.second, 30)
        _again, summary = self._punch(*rows)
        self.assertEqual((summary['imported'], summary['duplicate']), (0, 3))
        self.assertEqual(self.env['hr.attendance'].search_count([('employee_id', '=', self.rahima.id)]), 1)

    def test_night_shift_belongs_to_start_date(self):
        self.rahima.default_shift_id = self.night
        self._punch(('90001', '2026-11-02 19:50'), ('90001', '2026-11-03 05:10'),
                    ('90001', '2026-11-03 19:58'), ('90001', '2026-11-04 07:05'))
        monday, tuesday = self._day(self.rahima, date(2026, 11, 2)), self._day(self.rahima, date(2026, 11, 3))
        self.assertEqual(monday.check_out, self._utc('2026-11-03 05:10'))
        self.assertEqual((monday.status, monday.worked_hours, monday.ot_hours), ('present', 8.0, 0.0))
        self.assertTrue(monday.is_night_shift_day)
        self.assertEqual(tuesday.ot_hours, 2.0)
        self.assertFalse(self._day(self.rahima, date(2026, 11, 4)))

    def _last_night(self):
        self.env['srijon.hr.roster'].create({'employee_id': self.rahima.id, 'date': date(2026, 11, 2), 'shift_id': self.night.id})

    def _assert_night_overtime(self):
        monday = self._day(self.rahima, date(2026, 11, 2))
        self.assertEqual(monday.check_out, self._utc('2026-11-03 07:10'))
        self.assertEqual((monday.status, monday.ot_hours, monday.is_incomplete), ('present', 2.0, False))
        self.assertNotEqual(self._day(self.rahima, date(2026, 11, 3)).status, 'odd_entry')
        self.assertEqual(self.env['hr.attendance'].search_count([('employee_id', '=', self.rahima.id)]), 1)

    def test_last_night_overtime_before_general_shift(self):
        self._last_night()
        self._punch(('90001', '2026-11-02 19:55'), ('90001', '2026-11-03 07:10'), ('90001', '2026-11-03 07:10:30'),
                    ('90001', '2026-11-04 07:55'), ('90001', '2026-11-04 17:00'))
        monday = self._day(self.rahima, date(2026, 11, 2))
        self.assertEqual((monday.check_out, monday.ot_hours), (self._utc('2026-11-03 07:10'), 2.0))
        self.assertEqual(self._day(self.rahima, date(2026, 11, 4)).status, 'present')

    def test_last_night_overtime_punches_one_by_one(self):
        self._last_night()
        self._punch(('90001', '2026-11-02 19:55'))
        self._punch(('90001', '2026-11-03 07:10'))
        self._assert_night_overtime()

    def test_last_night_overtime_out_gate_first(self):
        self._last_night()
        self._punch(('90001', '2026-11-03 07:10'))
        self.assertEqual(self._day(self.rahima, date(2026, 11, 3)).status, 'odd_entry')
        self._punch(('90001', '2026-11-02 19:55'))
        self._assert_night_overtime()

    def test_day_after_night_shift_is_worked(self):
        self._last_night()
        for moment in ('2026-11-02 19:55', '2026-11-03 07:55', '2026-11-03 17:00'):
            self._punch(('90001', moment))
        self.assertEqual(self._day(self.rahima, date(2026, 11, 2)).status, 'odd_entry')
        tuesday = self._day(self.rahima, date(2026, 11, 3))
        self.assertEqual((tuesday.status, tuesday.check_in, tuesday.ot_hours), ('present', self._utc('2026-11-03 07:55'), 0.0))
        self.assertFalse(self._day(self.rahima, date(2026, 11, 2)).ot_hours)

    def test_night_overtime_keeps_manual_attendance(self):
        self._last_night()
        self._punch(('90001', '2026-11-03 07:10'))
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.rahima.id)])
        attendance.check_out = self._utc('2026-11-03 16:30')
        self._punch(('90001', '2026-11-02 19:55'))
        self.assertTrue(attendance.exists())
        self.assertEqual(attendance.check_out, self._utc('2026-11-03 16:30'))

    def test_adjustment_title(self):
        adjustment = self.env['srijon.attendance.adjustment'].new({})
        self.assertEqual(adjustment.display_name, 'New')
        adjustment = self.env['srijon.attendance.adjustment'].create({
            'employee_id': self.rahima.id, 'date': date(2026, 11, 2), 'adjustment_type': 'absent', 'reason': 'x'})
        self.assertRegex(adjustment.display_name, '^Rahima - .*2026')

    def test_overtime_past_midnight_stays_on_the_day(self):
        self._punch(('90001', '2026-11-02 07:55'), ('90001', '2026-11-03 00:35'), ('90001', '2026-11-03 07:58'), ('90001', '2026-11-03 17:01'))
        monday = self._day(self.rahima, date(2026, 11, 2))
        self.assertEqual(monday.ot_hours, 7.5)
        self.assertTrue(monday.ot_limit_breached)
        self.assertEqual(self._day(self.rahima, date(2026, 11, 3)).status, 'present')

    def test_late_grace_and_limit(self):
        self._punch(('90001', '2026-11-02 08:05'), ('90001', '2026-11-02 17:00'),
                    ('90001', '2026-11-03 08:10'), ('90001', '2026-11-03 17:00'),
                    ('90001', '2026-11-04 08:20'), ('90001', '2026-11-04 17:00'))
        days = [self._day(self.rahima, date(2026, 11, d)) for d in (2, 3, 4)]
        self.assertEqual([d.status for d in days], ['present', 'late', 'late'])
        self.assertEqual([d.late_counted for d in days], [False, False, True])

    def test_unknown_card_is_picked_up_later(self):
        punches, summary = self._punch(('90777', '2026-11-02 07:55'), ('90777', '2026-11-02 17:00'))
        self.assertEqual(summary['unmatched'], 2)
        worker = self._employee('Karim', '90777')
        punches._process()
        self.assertEqual(self._day(worker, date(2026, 11, 2)).status, 'present')

    def test_missing_out_then_adjustment(self):
        self._punch(('90001', '2026-11-02 07:55'))
        day = self._day(self.rahima, date(2026, 11, 2))
        self.assertEqual((day.status, day.is_incomplete), ('odd_entry', True))
        adjustment = self.env['srijon.attendance.adjustment'].create({
            'employee_id': self.rahima.id, 'date': day.date, 'adjustment_type': 'missing_out',
            'requested_check_out': self._utc('2026-11-02 18:00'), 'reason': 'Forgot'})
        adjustment.action_submit()
        adjustment.action_approve()
        self.assertEqual((day.status, day.ot_hours, day.is_incomplete), ('present', 1.0, False))
        day.action_recompute_day()
        self.assertEqual(day.status, 'present', 'The correction survives a recompute')

    def test_lone_out_punch(self):
        self._punch(('90001', '2026-11-02 17:02'))
        day = self._day(self.rahima, date(2026, 11, 2))
        self.assertEqual((day.check_in, day.check_out, day.status), (False, self._utc('2026-11-02 17:02'), 'odd_entry'))

    def test_friday_holiday_absent(self):
        self.env['resource.calendar.leaves'].create({
            'name': 'Victory Day', 'company_id': self.company.id,
            'date_from': self._utc('2026-11-04 00:00'), 'date_to': self._utc('2026-11-04 23:59')})
        self._generate(self.rahima, date(2026, 11, 3), date(2026, 11, 6))
        self.assertEqual([self._day(self.rahima, date(2026, 11, d)).status for d in (3, 4, 5, 6)],
                         ['absent', 'holiday', 'absent', 'weekend'])

    def test_work_on_weekly_off_is_overtime(self):
        self._punch(('90001', '2026-11-06 08:00'), ('90001', '2026-11-06 17:00'))
        day = self._day(self.rahima, date(2026, 11, 6))
        self.assertEqual((day.status, day.ot_hours, day.worked_hours), ('weekend', 8.0, 0.0))

    def test_roster_decides_off_day(self):
        self.env['srijon.hr.roster'].create([
            {'employee_id': self.rahima.id, 'date': date(2026, 11, 6), 'shift_id': self.general.id},
            {'employee_id': self.rahima.id, 'date': date(2026, 11, 7), 'shift_id': self.general.id, 'is_off_day': True}])
        self._generate(self.rahima, date(2026, 11, 6), date(2026, 11, 7))
        self.assertEqual(self._day(self.rahima, date(2026, 11, 6)).status, 'absent')
        self.assertEqual(self._day(self.rahima, date(2026, 11, 7)).status, 'weekend')

    def test_only_inside_service_and_history_kept(self):
        joiner = self._employee('Joiner', '90002', contract_date_start=date(2026, 11, 3), date_version=date(2026, 11, 3))
        self._generate(joiner, date(2026, 11, 1), date(2026, 11, 4))
        self.assertFalse(self._day(joiner, date(2026, 11, 2)))
        day = self._day(joiner, date(2026, 11, 3))
        other = self.env['hr.department'].create({'name': 'Line 2', 'company_id': self.company.id})
        joiner.create_version({'date_version': date(2026, 11, 10), 'department_id': other.id})
        self._generate(joiner, date(2026, 11, 3), date(2026, 11, 10))
        self.assertEqual(day.department_id, self.line)
        self.assertEqual(self._day(joiner, date(2026, 11, 10)).department_id, other)

    def test_lock_covers_lines_and_sources(self):
        self._punch(('90001', '2026-11-02 07:55'), ('90001', '2026-11-02 17:00'))
        self._generate(self.rahima, date(2026, 11, 1), date(2026, 11, 30))
        period = self.env['srijon.attendance.period'].create({
            'name': 'Nov', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30), 'department_id': self.unit.id})
        period.action_lock()
        self.assertEqual(period.state, 'locked')
        day = self._day(self.rahima, date(2026, 11, 2))
        with self.assertRaises(UserError):
            day.late_waived = True
        with self.assertRaises(UserError):
            self.env['hr.attendance'].create({
                'employee_id': self.rahima.id, 'check_in': self._utc('2026-11-03 08:00'), 'check_out': self._utc('2026-11-03 17:00')})
        punches, _summary = self._punch(('90001', '2026-11-03 08:00'), ('90001', '2026-11-03 17:00'))
        self.assertEqual(set(punches.mapped('state')), {'matched'}, 'Punches wait for the unlock')
        with self.assertRaises(UserError):
            period.action_unlock()
        period.unlock_reason = 'Device upload was late'
        period.action_unlock()
        punches._process()
        self.assertEqual(self._day(self.rahima, date(2026, 11, 3)).status, 'present')

    def test_month_check_stops_lock(self):
        self._punch(('90001', '2026-11-02 07:55'))
        period = self.env['srijon.attendance.period'].create({
            'name': 'Nov', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30)})
        with self.assertRaises(UserError):
            period.action_lock()
        period.action_month_check()
        self.assertEqual((period.missing_card_count, period.incomplete_count), (29, 1))
        period.with_context(srijon_force_lock=True).action_lock()
        self.assertEqual(period.state, 'locked')

    def test_bulk_manual_attendance(self):
        wizard = self.env['srijon.attendance.manual.bulk'].create({'date': date(2026, 11, 2), 'department_id': self.line.id})
        wizard.action_load_employees()
        line = wizard.line_ids.filtered(lambda l: l.employee_id == self.rahima)
        self.assertEqual(line.check_in, self._utc('2026-11-02 08:00'))
        line.check_out = self._utc('2026-11-02 19:00')
        wizard.action_apply()
        day = self._day(self.rahima, date(2026, 11, 2))
        self.assertEqual((day.status, day.late_minutes, day.ot_hours), ('present', 0, 2.0))

    def test_supervisor_sees_own_line_only(self):
        user = self.env['res.users'].create({
            'name': 'Supervisor', 'login': 'srijon_sup', 'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
            'group_ids': [(6, 0, [self.env.ref('srijon_hr_base.group_srijon_line_supervisor').id])]})
        self.line.manager_id = self._employee('Boss', '90003', user_id=user.id)
        other_line = self.env['hr.department'].create({'name': 'Line 9', 'company_id': self.company.id})
        stranger = self._employee('Stranger', '90004', department_id=other_line.id)
        self.env['srijon.attendance.day']._generate(self.rahima | stranger, date(2026, 11, 2), date(2026, 11, 2))
        days = self.env['srijon.attendance.day'].with_user(user).search([('date', '=', date(2026, 11, 2))])
        self.assertIn(self.rahima.id, days.employee_id.ids)
        self.assertNotIn(stranger.id, days.employee_id.ids)
        days.read(['employee_id', 'status', 'department_id', 'employee_code'])
        Adjustment = self.env['srijon.attendance.adjustment'].with_user(user)
        request = Adjustment.create({'employee_id': self.rahima.id, 'date': date(2026, 11, 2), 'adjustment_type': 'absent', 'reason': 'x'})
        request.action_submit()
        with self.assertRaises(UserError):
            request.action_approve()
        with self.assertRaises(UserError):
            request.write({'state': 'approved'})
        with self.assertRaises(AccessError):
            Adjustment.create({'employee_id': stranger.id, 'date': date(2026, 11, 2), 'adjustment_type': 'absent', 'reason': 'x'})
        with self.assertRaises(AccessError):
            self.rahima.with_user(user).read(['gross_wage'])

    def test_reports_render(self):
        self._punch(('90001', '2026-11-02 07:55'), ('90001', '2026-11-02 20:05'))
        self._generate(self.rahima, date(2026, 11, 1), date(2026, 11, 30))
        for kind, _label in self.env['srijon.attendance.report']._fields['report_type'].selection:
            report = self.env['srijon.attendance.report'].create({
                'report_type': kind, 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30)})
            with self.subTest(kind=kind):
                html = self.env['ir.actions.report']._render_qweb_html(
                    'srijon_hr_attendance_day.report_attendance_tables', report.ids)[0]
                self.assertIn(b'Rahima', html) if kind != 'manpower' else self.assertIn(b'Line 1', html)
                self.assertTrue(report.action_export_xlsx()['url'])

    def test_file_import(self):
        book = openpyxl.Workbook()
        book.active.append(['card_id', 'time'])
        book.active.append([90001, datetime(2026, 11, 3, 7, 55)])
        book.active.append(['90001', '03/11/2026 17:00'])
        excel = io.BytesIO()
        book.save(excel)
        files = {
            'attlog.dat': b'90001\t2026-11-02 07:55:00\t1\t0\t1\t0\r\n90001\t2026-11-02 17:01:00\t1\t1\t1\t0\r\n',
            'punch.xlsx': excel.getvalue(),
            'punch.csv': b'card_id,time\n90001,2026-11-04 07:55:00\n90001,2026-11-04 17:00:00\n',
        }
        for name, content in files.items():
            self.env['srijon.attendance.punch.import'].create({'file': BinaryBytes(content), 'filename': name}).action_import()
        for number in (2, 3, 4):
            self.assertEqual(self._day(self.rahima, date(2026, 11, number)).status, 'present', number)
