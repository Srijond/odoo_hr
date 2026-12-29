from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo.addons.srijon_hr_base.tools import VersionTimeline


class ShiftMap:
    """Shift of every employee on every date, and the work date a punch belongs to.

    Rule: attendance belongs to the date on which the shift STARTS, so a night-shift out punch at
    05:10 is the previous day's out. Shift hours are in the company time zone, results are naive UTC.
    """

    def __init__(self, employees, date_from, date_to):
        self.env = employees.env
        self.timeline = VersionTimeline(employees)
        self._tz = {e.id: ZoneInfo(e.company_id.tz or 'UTC') for e in self.timeline.employees}
        rosters = self.env['srijon.hr.roster'].sudo().search([
            ('employee_id', 'in', employees.ids),
            ('date', '>=', date_from - timedelta(days=2)),
            ('date', '<=', date_to + timedelta(days=2)),
        ])
        self._rosters = {(r.employee_id.id, r.date): (r.shift_id, r.is_off_day) for r in rosters}
        self._bounds = {}

    def tz(self, employee_id):
        return self._tz[employee_id]

    def local_date(self, employee_id, dt):
        return dt.replace(tzinfo=UTC).astimezone(self._tz[employee_id]).date()

    def to_utc(self, employee_id, date, hour_float):
        minutes = int(round(hour_float * 60))
        local = datetime.combine(date, time.min) + timedelta(minutes=minutes)
        return local.replace(tzinfo=self._tz[employee_id]).astimezone(UTC).replace(tzinfo=None)

    def shift_on(self, employee_id, date):
        """``(shift, is_off)`` where ``is_off`` is None when no roster decides it."""
        roster = self._rosters.get((employee_id, date))
        if roster:
            return roster
        return self.timeline.at(employee_id, date).default_shift_id, None

    def bounds(self, employee_id, date, shift=None):
        """Shift start and end in naive UTC, or None without a shift."""
        shift = shift or self.shift_on(employee_id, date)[0]
        if not shift:
            return None
        key = (self._tz[employee_id], shift.id, date)
        if key not in self._bounds:
            end_date = date + timedelta(days=1) if shift.is_night_shift else date
            self._bounds[key] = (
                self.to_utc(employee_id, date, shift.start_hour),
                self.to_utc(employee_id, end_date, shift.end_hour),
            )
        return self._bounds[key]

    def window(self, employee_id, date):
        shift = self.shift_on(employee_id, date)[0]
        bounds = self.bounds(employee_id, date)
        if not bounds:
            return None
        return (
            bounds[0] - timedelta(hours=shift.in_window_before_hours),
            bounds[1] + timedelta(hours=shift.out_window_after_hours),
        )

    def work_date(self, employee_id, dt):
        local = self.local_date(employee_id, dt)
        inside, started = [], []
        for date in (local - timedelta(days=1), local, local + timedelta(days=1)):
            window = self.window(employee_id, date)
            if not window:
                continue
            if window[0] <= dt <= window[1]:
                start, end = self.bounds(employee_id, date)
                inside.append((min(abs(dt - start), abs(dt - end)), date))
            if window[0] <= dt:
                started.append(date)
        if inside:
            return min(inside)[1]
        # Outside every window (e.g. overtime past midnight): the last shift that had started.
        return max(started) if started else local

    def overlaps_previous(self, employee_id, date):
        """Whether the out window of the day before still runs when the shift of ``date`` opens."""
        previous, window = self.window(employee_id, date - timedelta(days=1)), self.window(employee_id, date)
        return bool(previous and window and previous[1] >= window[0])

    def work_dates(self, employee_id, moments, gap):
        """``{moment: work date}`` of all punches of one employee.

        After the last night shift of a roster, an overtime out at 07:10 is closer to the start of the
        next general shift than to the end of the night. It is the missing out of the night when the
        night has no out and the next day has no other punch.
        """
        moments = sorted(set(moments))
        dates = {moment: self.work_date(employee_id, moment) for moment in moments}
        for date in sorted(set(dates.values())):
            if not self.overlaps_previous(employee_id, date):
                continue
            previous = date - timedelta(days=1)
            own = [m for m in moments if dates[m] == date]
            before = [m for m in moments if dates[m] == previous]
            if not before or own[0] > self.window(employee_id, previous)[1] or own[-1] - own[0] > gap:
                continue
            start, end = self.bounds(employee_id, previous)
            if abs(before[-1] - start) < abs(before[-1] - end):
                dates.update(dict.fromkeys(own, previous))
        return dates
