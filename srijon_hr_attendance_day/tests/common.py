from datetime import date, datetime, timedelta

from odoo.tests.common import TransactionCase


class SrijonAttendanceCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz='Asia/Dhaka'))
        cls.company = cls.env['res.company'].create({
            'name': 'Test Factory', 'country_id': cls.env.ref('base.bd').id, 'tz': 'Asia/Dhaka'})
        cls.env.user.write({
            'company_ids': [(4, cls.company.id)], 'company_id': cls.company.id,
            'group_ids': [(4, cls.env.ref('hr.group_hr_manager').id), (4, cls.env.ref('hr_holidays.group_hr_holidays_manager').id)],
        })
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Friday Off', 'company_id': cls.company.id,
            'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'dayofweek': day, 'hour_from': start, 'hour_to': end})
                for day in ('5', '6', '0', '1', '2', '3') for start, end in ((8.0, 13.0), (14.0, 17.0))],
        })
        cls.company.resource_calendar_id = cls.calendar
        Shift = cls.env['srijon.hr.shift']
        common = {'break_hours': 1.0, 'grace_minutes': 5, 'late_limit_minutes': 15, 'ot_rounding_minutes': 30, 'max_daily_ot_hours': 2.0}
        cls.general = Shift.create({'name': 'Gen', 'code': 'TGEN', 'start_hour': 8.0, 'end_hour': 17.0, **common})
        cls.night = Shift.create({'name': 'Night', 'code': 'TNIGHT', 'start_hour': 20.0, 'end_hour': 5.0, **common})
        cls.unit = cls.env['hr.department'].create({'name': 'Unit 1', 'company_id': cls.company.id})
        cls.line = cls.env['hr.department'].create({'name': 'Line 1', 'parent_id': cls.unit.id, 'company_id': cls.company.id})
        cls.rahima = cls._employee('Rahima', '90001')

    @classmethod
    def _employee(cls, name, card, **vals):
        return cls.env['hr.employee'].create({
            'name': name, 'barcode': card, 'company_id': cls.company.id, 'department_id': cls.line.id,
            'resource_calendar_id': cls.calendar.id, 'default_shift_id': cls.general.id, 'tz': 'Asia/Dhaka',
            'date_version': date(2024, 1, 1), 'contract_date_start': date(2024, 1, 1), **vals})

    def _punch(self, *rows):
        """``(card, 'YYYY-MM-DD HH:MM')`` in Dhaka time, as a device sends them."""
        return self.env['srijon.attendance.punch']._ingest([(card, moment, False) for card, moment in rows])

    def _day(self, employee, day):
        return self.env['srijon.attendance.day'].search([
            ('employee_id', '=', employee.id), ('date', '=', day)])

    def _generate(self, employee, date_from, date_to=None):
        self.env['srijon.attendance.day']._generate(employee, date_from, date_to or date_from)
        return self._day(employee, date_from)

    def _utc(self, text):
        return datetime.strptime(text, '%Y-%m-%d %H:%M') - timedelta(hours=6)
