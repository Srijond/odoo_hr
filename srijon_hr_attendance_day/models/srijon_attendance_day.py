from collections import defaultdict
from datetime import UTC, datetime, time, timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare
from odoo.addons.srijon_hr_attendance_device.tools import SYSTEM_TOKEN
from odoo.addons.srijon_hr_shift.tools import ShiftMap

MANUAL_FIELDS = {
    'manual_check_in', 'manual_check_out', 'manual_status', 'late_waived', 'early_waived', 'ot_override', 'manual_ot_hours',
}


class SrijonAttendanceDay(models.Model):
    _name = 'srijon.attendance.day'
    _description = 'Daily Job Card'
    _order = 'date desc, employee_id'

    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True, ondelete='cascade')
    employee_code = fields.Char(related='employee_id.employee_code', string='Code')
    department_id = fields.Many2one(
        'hr.department', string='Department / Line', index=True,
        compute='_compute_department_id', store=True, readonly=False,
        help='Department on that date, so moving the employee later does not change old reports.',
    )
    date = fields.Date(string='Date', required=True, index=True)
    shift_id = fields.Many2one('srijon.hr.shift', string='Shift')
    period_id = fields.Many2one('srijon.attendance.period', string='Period', ondelete='set null')
    check_in = fields.Datetime(string='Check In')
    check_out = fields.Datetime(string='Check Out')
    worked_hours = fields.Float(string='Worked Hours', help='Hours inside the shift, break deducted.')
    late_minutes = fields.Integer(string='Late (Min)')
    late_counted = fields.Boolean(string='Late Counted', help='Late beyond the shift late limit: counts for policy and bonus.')
    early_out_minutes = fields.Integer(string='Early Out (Min)')
    ot_hours = fields.Float(string='OT Hours')
    ot_limit_breached = fields.Boolean(string='OT Limit Breached', default=False)
    is_night_shift_day = fields.Boolean(string='Night Shift Day', default=False)
    is_incomplete = fields.Boolean(string='Incomplete Punch', index=True)
    leave_type_id = fields.Many2one('hr.work.entry.type', string='Leave Type')
    leave_days = fields.Float(string='Leave Days')
    status = fields.Selection(
        [
            ('present', 'Present'),
            ('late', 'Late'),
            ('absent', 'Absent'),
            ('leave', 'Leave'),
            ('holiday', 'Public Holiday'),
            ('weekend', 'Weekend / Off'),
            ('odd_entry', 'Odd Entry'),
        ],
        string='Status',
        default='absent',
        required=True,
        index=True,
    )
    note = fields.Char()
    company_id = fields.Many2one('res.company', related='employee_id.company_id', store=True)

    # Corrections. They survive every recompute; the raw punches are never changed.
    manual_check_in = fields.Datetime(string='Corrected Check In', copy=False)
    manual_check_out = fields.Datetime(string='Corrected Check Out', copy=False)
    manual_status = fields.Selection(
        [
            ('present', 'Present'),
            ('absent', 'Absent'),
            ('weekend', 'Weekend / Off'),
        ],
        string='Forced Status', copy=False,
    )
    late_waived = fields.Boolean(string='Late Waived', copy=False)
    early_waived = fields.Boolean(string='Early Out Waived', copy=False)
    ot_override = fields.Boolean(string='OT Set Manually', copy=False)
    manual_ot_hours = fields.Float(string='Manual OT Hours', copy=False)

    _employee_date_unique = models.Constraint(
        'UNIQUE(employee_id, date)',
        'Only one Daily Job Card is allowed per employee and date.',
    )

    @api.depends('employee_id', 'date')
    def _compute_department_id(self):
        for day in self:
            employee = day.employee_id.sudo()
            version = employee._get_version(day.date) if employee and day.date else False
            day.department_id = version.department_id if version else employee.department_id

    # ---------------------------------------------------------------- locking
    def _is_engine(self):
        return self.env.context.get('srijon_day_engine') is SYSTEM_TOKEN

    def _check_not_locked(self):
        if not self or self._is_engine():
            return
        dates = self.mapped('date')
        locks = self.env['srijon.attendance.period']._get_locks(min(dates), max(dates))
        for day in self:
            if locks.is_locked(day.department_id, day.company_id, day.date):
                raise UserError(self.env._('Attendance period for %s is locked. Unlock it first.', day.date))

    @api.model_create_multi
    def create(self, vals_list):
        days = super().create(vals_list)
        days._check_not_locked()
        return days

    def write(self, vals):
        self._check_not_locked()
        result = super().write(vals)
        if {'employee_id', 'date', 'department_id'} & vals.keys():
            self._check_not_locked()  # the card may have moved into a locked month
        if MANUAL_FIELDS & vals.keys() and not self._is_engine() \
                and not self.env.context.get('srijon_skip_recompute'):
            self._recompute()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_locked(self):
        self._check_not_locked()

    # ---------------------------------------------------------------- actions
    def action_recompute_day(self):
        self._check_not_locked()
        self._recompute()

    def _compute_from_attendance(self):
        self._recompute()

    def _recompute(self):
        if self:
            self._generate(
                self.employee_id, min(self.mapped('date')), max(self.mapped('date')),
                only={(d.employee_id.id, d.date) for d in self})

    def action_request_adjustment(self):
        self.ensure_one()
        kind = 'absent'
        if self.is_incomplete:
            kind = 'missing_out' if self.check_in else 'missing_in'
        elif self.late_minutes:
            kind = 'late'
        elif self.early_out_minutes:
            kind = 'early_out'
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Request Adjustment'),
            'res_model': 'srijon.attendance.adjustment',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_employee_id': self.employee_id.id,
                'default_date': self.date,
                'default_adjustment_type': kind,
            },
        }

    # ---------------------------------------------------------------- engine
    @api.model
    def _generate(self, employees, date_from, date_to, only=None):
        """Create or refresh the job cards of ``employees``. Idempotent; locked days are skipped.

        :param set only: restrict to these ``(employee_id, date)`` pairs
        :return: number of job cards created or changed
        """
        today = max(datetime.now(UTC).date(), fields.Date.context_today(self)) + timedelta(days=1)
        date_to = min(date_to, today)
        if not employees or date_from > date_to:
            return 0
        engine = self.sudo().with_context(srijon_day_engine=SYSTEM_TOKEN, tracking_disable=True)
        data = engine._load(employees.sudo(), date_from, date_to)
        now = fields.Datetime.now()
        to_create, changed = [], 0
        for employee in data['employees']:
            for offset in range((date_to - date_from).days + 1):
                day_date = date_from + timedelta(days=offset)
                key = (employee.id, day_date)
                if only is not None and key not in only:
                    continue
                version = data['shift_map'].timeline.at(*key)
                existing = data['days'].get(key)
                if data['locks'].is_locked(
                        existing.department_id if existing else version.department_id, employee.company_id, day_date):
                    continue
                if not data['shift_map'].timeline.employed_on(*key):
                    if existing:
                        existing.unlink()
                        changed += 1
                    continue
                vals = engine._compute_day(employee, version, day_date, existing or engine.browse(), data, now)
                if vals is None:
                    if existing and not any(existing[name] for name in MANUAL_FIELDS):
                        existing.unlink()
                        changed += 1
                    continue
                if not existing:
                    to_create.append({**vals, 'employee_id': employee.id, 'date': day_date, 'department_id': version.department_id.id})
                    continue
                diff = {name: value for name, value in vals.items() if engine._differs(existing, name, value)}
                if diff:
                    existing.write(diff)
                    changed += 1
        engine.create(to_create)
        return changed + len(to_create)

    @api.model
    def _differs(self, day, name, value):
        field, current = self._fields[name], day[name]
        if field.type == 'many2one':
            return current.id != (value or False)
        if field.type == 'float':
            return float_compare(current, value, precision_digits=4) != 0
        return (current or False) != (value or False)

    @api.model
    def _load(self, employees, date_from, date_to):
        employees = employees.with_context(active_test=False)
        ids = employees.ids
        shift_map = ShiftMap(employees, date_from, date_to)
        range_start = datetime.combine(date_from - timedelta(days=1), time.min)
        range_end = datetime.combine(date_to + timedelta(days=2), time.max)

        spans = defaultdict(list)
        for att in self.env['hr.attendance'].search([
            ('employee_id', 'in', ids),
            ('check_in', '>=', range_start),
            ('check_in', '<=', range_end),
            ('state', '!=', 'refused'),
            ('source_attendance_id', '=', False),
        ], order='check_in'):
            spans[att.employee_id.id, shift_map.work_date(att.employee_id.id, att.check_in)].append((att.check_in, att.check_out))

        punches = defaultdict(list)
        for punch in self.env['srijon.attendance.punch'].search([
            ('employee_id', 'in', ids),
            ('work_date', '>=', date_from),
            ('work_date', '<=', date_to),
            ('state', '=', 'processed'),
        ], order='punch_datetime'):
            punches[punch.employee_id.id, punch.work_date].append(punch.punch_datetime)

        leaves = defaultdict(list)
        for leave in self.env['hr.leave'].search([
            ('employee_id', 'in', ids),
            ('state', '=', 'validate'),
            ('request_date_from', '<=', date_to),
            ('request_date_to', '>=', date_from),
        ]):
            leaves[leave.employee_id.id].append(leave)

        return {
            'employees': employees,
            'shift_map': shift_map,
            'locks': self.env['srijon.attendance.period']._get_locks(date_from, date_to),
            'spans': spans,
            'punches': punches,
            'leaves': leaves,
            'holidays': self._load_holidays(employees, date_from, date_to),
            'working_days': {},
            'range': (date_from, date_to),
            'days': {(d.employee_id.id, d.date): d for d in self.search([
                ('employee_id', 'in', ids), ('date', '>=', date_from), ('date', '<=', date_to)])},
            'policies': {},
        }

    @api.model
    def _load_holidays(self, employees, date_from, date_to):
        """``{(company_id, calendar_id or False, date): name}`` from Odoo public holidays."""
        holidays = {}
        for company in employees.company_id:
            tz = fields.Datetime.context_timestamp(self.with_context(tz=company.tz or 'UTC'), fields.Datetime.now()).tzinfo
            for leave in self.env['resource.calendar.leaves'].search([
                ('resource_id', '=', False),
                ('company_id', 'in', (company.id, False)),
                ('count_as', '=', 'absence'),
                ('date_from', '<=', datetime.combine(date_to + timedelta(days=1), time.max)),
                ('date_to', '>=', datetime.combine(date_from - timedelta(days=1), time.min)),
            ]):
                first = leave.date_from.replace(tzinfo=UTC).astimezone(tz).date()
                last = (leave.date_to - timedelta(seconds=1)).replace(tzinfo=UTC).astimezone(tz).date()
                for offset in range((last - first).days + 1):
                    holidays[company.id, leave.calendar_id.id, first + timedelta(days=offset)] = leave.name or self.env._('Public Holiday')
        return holidays

    @api.model
    def _is_weekly_off(self, calendar, day_date, data):
        """Weekly off comes from the Odoo working schedule: a day without working hours."""
        if not calendar or calendar._is_flexible():
            return False
        if calendar.id not in data['working_days']:
            attendances = calendar._get_attendances_by_date(*data['range'])
            data['working_days'][calendar.id] = {
                d for d, recs in attendances.items() if any(a._is_work_period() for a in recs)}
        return day_date not in data['working_days'][calendar.id]

    @api.model
    def _get_leave_on(self, employee, day_date, data):
        for leave in data['leaves'].get(employee.id, ()):
            if leave.request_date_from <= day_date <= leave.request_date_to:
                half = False
                if leave.work_entry_type_request_unit == 'half_day':
                    half = (
                        (day_date == leave.request_date_from and leave.request_date_from_period == 'pm')
                        or (day_date == leave.request_date_to and leave.request_date_to_period == 'am'))
                return leave.work_entry_type_id, 0.5 if half else 1.0
        return None, 0.0

    @api.model
    def _get_ot_limit(self, version, shift):
        """Hook: daily overtime limit in hours."""
        return shift.max_daily_ot_hours if shift else 0.0

    @api.model
    def _get_policy(self, version, employee, data):
        key = (version.department_id.id, employee.company_id.id)
        if key not in data['policies']:
            data['policies'][key] = self.env['srijon.attendance.policy']._get_for(version.department_id, employee.company_id)
        return data['policies'][key]

    @api.model
    def _get_times(self, key, existing, data):
        spans = data['spans'].get(key)
        check_in = check_out = False
        if spans:
            check_in = spans[0][0]
            check_out = spans[-1][1] and max(out for _in, out in spans if out)
        elif data['punches'].get(key):
            check_in, check_out = self.env['srijon.attendance.punch']._pair_punches(
                data['shift_map'], key, data['punches'][key])
        return existing.manual_check_in or check_in, existing.manual_check_out or check_out

    @api.model
    def _compute_day(self, employee, version, day_date, existing, data, now):
        """Values of one job card, or None when it is too early to judge the day."""
        key = (employee.id, day_date)
        shift_map = data['shift_map']
        shift, roster_off = shift_map.shift_on(*key)
        bounds = shift_map.bounds(*key)
        check_in, check_out = self._get_times(key, existing, data)
        vals = {
            'shift_id': shift.id,
            'check_in': check_in,
            'check_out': check_out,
            'worked_hours': 0.0,
            'late_minutes': 0,
            'late_counted': False,
            'early_out_minutes': 0,
            'ot_hours': 0.0,
            'ot_limit_breached': False,
            'is_night_shift_day': False,
            'is_incomplete': False,
            'leave_type_id': False,
            'leave_days': 0.0,
            'note': False,
        }
        company_id, calendar = employee.company_id.id, version.resource_calendar_id
        holiday = (data['holidays'].get((company_id, calendar.id, day_date))
                   or data['holidays'].get((company_id, False, day_date)))
        weekly_off = roster_off if roster_off is not None else self._is_weekly_off(calendar, day_date, data)
        leave_type, leave_days = self._get_leave_on(employee, day_date, data)
        working_leave = leave_type and leave_type.count_as == 'working_time'  # e.g. outdoor duty, work from home
        if existing.manual_status == 'weekend':
            weekly_off = True
        elif existing.manual_status:
            weekly_off, holiday = False, False

        if existing.manual_status == 'absent':
            return {**vals, 'status': 'absent', 'check_in': False, 'check_out': False}

        if leave_type and not working_leave and existing.manual_status != 'present':
            if leave_days == 1.0 and (leave_type.srijon_include_off_days or not (weekly_off or holiday)):
                return {**vals, 'status': 'leave', 'leave_type_id': leave_type.id, 'leave_days': 1.0,
                        'note': self.env._('Punched during leave') if check_in or check_out else leave_type.name}
            if leave_days == 0.5 and not (weekly_off or holiday):
                vals.update(leave_type_id=leave_type.id, leave_days=0.5, note=leave_type.name)

        if weekly_off or holiday:
            vals.update(status='holiday' if holiday else 'weekend', note=holiday or False)
            if check_in and check_out and check_out > check_in:
                self._compute_off_day_work(vals, version, shift, employee, existing, data)
            elif check_in or check_out:
                window = shift_map.window(*key)
                vals['is_incomplete'] = not (check_in and window and now <= window[1])
            return vals

        if not check_in and not check_out:
            if existing.manual_status == 'present' or working_leave or (employee.attendance_exempt and not vals['leave_days']):
                if bounds and now < bounds[0]:
                    return None
                planned = shift.planned_hours if shift else (calendar.hours_per_day or 8.0)
                return {**vals, 'status': 'present', 'worked_hours': planned,
                        'is_night_shift_day': bool(shift.is_night_shift),
                        'note': leave_type.name if working_leave else vals['note']}
            deadline = bounds[0] + timedelta(minutes=shift.late_limit_minutes) if bounds else \
                shift_map.to_utc(employee.id, day_date, 23.99)
            if now < deadline:
                return None
            return {**vals, 'status': 'leave' if vals['leave_days'] else 'absent'}

        if bounds and check_in and not vals['leave_days']:
            late = int((check_in - bounds[0]).total_seconds() // 60)
            if late > shift.grace_minutes and not existing.late_waived:
                vals.update(late_minutes=late, late_counted=late > shift.late_limit_minutes)
        vals['status'] = 'late' if vals['late_minutes'] else 'present'
        vals['is_night_shift_day'] = bool(shift.is_night_shift)

        if not (check_in and check_out) or check_out <= check_in:
            window = shift_map.window(*key)
            if check_in and not check_out and window and now <= window[1]:
                return vals  # still at work
            return {**vals, 'status': 'odd_entry', 'is_incomplete': True, 'late_minutes': 0, 'late_counted': False}

        if bounds:
            start, end = bounds
            inside = max((min(check_out, end) - max(check_in, start)).total_seconds(), 0.0) / 3600.0
            half_shift = (end - start).total_seconds() / 7200.0
            if inside > half_shift:
                inside -= shift.break_hours
            vals['worked_hours'] = round(max(min(inside, shift.planned_hours), 0.0), 2)
            early = int((end - check_out).total_seconds() // 60)
            if early > shift.early_out_limit_minutes and not existing.early_waived and not vals['leave_days']:
                vals['early_out_minutes'] = early
            extra = int((check_out - max(end, check_in)).total_seconds() // 60) - shift.ot_start_after_minutes
            vals['ot_hours'] = existing.manual_ot_hours if existing.ot_override else shift.round_ot_hours(extra)
        else:
            vals['worked_hours'] = round((check_out - check_in).total_seconds() / 3600.0, 2)
            vals['ot_hours'] = existing.manual_ot_hours if existing.ot_override else 0.0
            vals['note'] = vals['note'] or self.env._('No shift assigned')
        limit = self._get_ot_limit(version, shift)
        vals['ot_limit_breached'] = bool(limit) and vals['ot_hours'] > limit
        return vals

    @api.model
    def _compute_off_day_work(self, vals, version, shift, employee, existing, data):
        minutes = int((vals['check_out'] - vals['check_in']).total_seconds() // 60)
        planned = shift.planned_hours if shift else 8.0
        if shift and minutes > (planned + shift.break_hours) * 30:
            minutes -= int(shift.break_hours * 60)
        vals['is_night_shift_day'] = bool(shift.is_night_shift)
        if self._get_policy(version, employee, data).off_day_work == 'regular':
            vals['worked_hours'] = round(minutes / 60.0, 2)
        else:
            vals['ot_hours'] = shift.round_ot_hours(minutes) if shift else round(minutes / 60.0, 2)
        if existing.ot_override:
            vals['ot_hours'] = existing.manual_ot_hours
        limit = self._get_ot_limit(version, shift)
        vals['ot_limit_breached'] = bool(limit) and vals['ot_hours'] > planned + limit

    @api.model
    def _count_missing(self, employees, date_from, date_to):
        """Days of service in the period without a job card."""
        if not employees:
            return 0
        from odoo.addons.srijon_hr_base.tools import VersionTimeline  # noqa: PLC0415
        timeline = VersionTimeline(employees)
        dates = [date_from + timedelta(days=i) for i in range((date_to - date_from).days + 1)]
        expected = sum(timeline.employed_on(employee.id, d) for employee in employees for d in dates)
        actual = self.search_count([
            ('employee_id', 'in', employees.ids), ('date', '>=', date_from), ('date', '<=', date_to)])
        return max(expected - actual, 0)

    # ---------------------------------------------------------------- cron
    @api.model
    def _cron_generate_days(self, days_back=3, batch=250):
        """Nightly job cards. A few days back, for night shifts and late device uploads."""
        today = fields.Date.context_today(self)
        date_from = today - timedelta(days=days_back)
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search([
            '|', ('active', '=', True), ('departure_date', '>=', date_from)], order='id')
        cron = self.env['ir.cron']
        cron._commit_progress(remaining=len(employees))
        for start in range(0, len(employees), batch):
            chunk = employees[start:start + batch]
            self._generate(chunk, date_from, today)
            if not cron._commit_progress(len(chunk)):
                break
        self.env['hr.leave.allocation']._srijon_sync_allocations()
