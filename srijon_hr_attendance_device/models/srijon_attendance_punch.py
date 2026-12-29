from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.addons.srijon_hr_shift.tools import ShiftMap

from ..tools import SYSTEM_TOKEN

PUNCH_FORMATS = (
    '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M:%S',
    '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M', '%d-%m-%Y %H:%M:%S', '%d-%m-%Y %H:%M',
)


class SrijonAttendancePunch(models.Model):
    _name = 'srijon.attendance.punch'
    _description = 'Raw Attendance Punch Log'
    _order = 'punch_datetime desc, id desc'

    card_id = fields.Char(string='Card / Badge ID', required=True, index=True)
    machine_id = fields.Char(string='Machine ID', index=True)
    device_id = fields.Many2one('srijon.attendance.device', string='Device', ondelete='set null')
    punch_datetime = fields.Datetime(string='Punch Time', required=True, index=True)
    punch_date = fields.Date(string='Date', compute='_compute_punch_date', store=True, index=True)
    work_date = fields.Date(
        string='Work Date', index=True, readonly=True,
        help='Date the attendance belongs to. For a night shift this is the date the shift started.',
    )
    employee_id = fields.Many2one('hr.employee', string='Employee', index=True, ondelete='set null')
    state = fields.Selection(
        [
            ('raw', 'Raw'),
            ('matched', 'Matched'),
            ('unmatched', 'Unmatched'),
            ('processed', 'Processed'),
            ('duplicate', 'Duplicate'),
        ],
        default='raw',
        required=True,
        index=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
    )

    _uq_device_punch = models.Constraint(
        'UNIQUE(card_id, machine_id, punch_datetime)',
        'Duplicate punch ignored for the same card, machine, and timestamp.',
    )

    @api.depends('punch_datetime', 'company_id.tz')
    def _compute_punch_date(self):
        for rec in self:
            tz = ZoneInfo(rec.company_id.tz or 'UTC')
            rec.punch_date = rec.punch_datetime.replace(tzinfo=UTC).astimezone(tz).date() if rec.punch_datetime else False

    # ---------------------------------------------------------------- ingest
    @api.model
    def _parse_local(self, value, tz):
        """Device local time (text or datetime) to naive UTC, or False when unreadable."""
        if not isinstance(value, datetime):
            value = str(value or '').strip()
            for fmt in PUNCH_FORMATS:
                try:
                    value = datetime.strptime(value, fmt)
                    break
                except ValueError:
                    continue
            else:
                return False
        return value.replace(tzinfo=tz).astimezone(UTC).replace(tzinfo=None, microsecond=0)

    @api.model
    def _ingest(self, rows, device=None, process=True):
        """Store raw punches. ``rows``: ``(card_id, local time, machine_id or False)``.

        :return: ``(punches, summary)``
        """
        device_model = self.env['srijon.attendance.device']
        device = device or device_model
        company = device.company_id or self.env.company
        machines = {d.machine_id: d for d in device_model.sudo().search([('company_id', 'in', (company.id, False))])}
        values, invalid = {}, 0
        for card_id, moment, machine_id in rows:
            card_id = str(card_id or '').strip()
            row_device = machines.get(machine_id) or device if machine_id else device
            utc_time = self._parse_local(moment, ZoneInfo(row_device._get_tz()))
            if not card_id or not utc_time:
                invalid += 1
                continue
            machine = machine_id or device.machine_id or 'MANUAL'
            values[card_id, machine, utc_time] = {
                'card_id': card_id,
                'machine_id': machine,
                'device_id': row_device.id,
                'punch_datetime': utc_time,
                'company_id': company.id,
            }
        if values:
            moments = [key[2] for key in values]
            known = self.search_fetch([
                ('card_id', 'in', list({key[0] for key in values})),
                ('punch_datetime', '>=', min(moments)),
                ('punch_datetime', '<=', max(moments)),
            ], ['card_id', 'machine_id', 'punch_datetime'])
            for punch in known:
                values.pop((punch.card_id, punch.machine_id, punch.punch_datetime), None)
        punches = self.create(list(values.values()))
        if device:
            device.sudo().last_sync = fields.Datetime.now()
        if process:
            punches._process()
        summary = {
            'received': len(rows),
            'imported': len(punches),
            'invalid': invalid,
            'duplicate': len(rows) - invalid - len(punches),
            'unmatched': len(punches.filtered(lambda p: p.state == 'unmatched')),
        }
        return punches, summary

    # ---------------------------------------------------------------- process
    def action_match_employees(self):
        for company, punches in self.grouped('company_id').items():
            employees = self.env['hr.employee'].sudo().with_context(active_test=False).search([
                ('barcode', 'in', list(set(punches.mapped('card_id')))),
                ('company_id', '=', (company or self.env.company).id),
            ], order='active')  # active employees win when a card was re-issued
            by_card = {e.barcode: e for e in employees}
            for card_id, recs in punches.grouped('card_id').items():
                employee = by_card.get(card_id)
                if employee:
                    recs.filtered(lambda p: p.employee_id != employee or p.state in ('raw', 'unmatched')).write(
                        {'employee_id': employee.id, 'state': 'matched'})
                else:
                    recs.filtered(lambda p: p.state == 'raw').write({'state': 'unmatched'})

    @api.model
    def _is_work_date_locked(self, shift_map, employee, work_date):
        """Hook: punches of a locked date wait until the period is unlocked."""
        return False

    @api.model
    def _after_process(self, keys):
        """Hook called with the ``(employee_id, work_date)`` pairs that changed."""

    def _process(self):
        """Match cards, attribute punches to a work date and mirror them in ``hr.attendance``."""
        self.filtered(lambda p: p.state in ('raw', 'unmatched')).action_match_employees()
        todo = self.filtered(lambda p: p.state == 'matched' and p.employee_id)
        if not todo:
            return 0
        employees = todo.employee_id.sudo()
        dates = todo.mapped('punch_datetime')
        shift_map = ShiftMap(employees, min(dates).date() - timedelta(days=1), max(dates).date() + timedelta(days=1))
        keys, by_date = set(), defaultdict(lambda: self.browse())
        for punch, work_date in todo._get_work_dates(shift_map).items():
            employee, old_date = punch.employee_id, punch.work_date
            locked = self._is_work_date_locked(shift_map, employee, work_date)
            if old_date and old_date != work_date:
                if locked or self._is_work_date_locked(shift_map, employee, old_date) or not punch._release_attendance(shift_map):
                    work_date = old_date
                    locked = self._is_work_date_locked(shift_map, employee, work_date)
                else:
                    keys.add((employee.id, old_date))
            by_date[work_date] |= punch
            if not locked:
                keys.add((employee.id, work_date))
        for work_date, punches in by_date.items():
            punches.write({'work_date': work_date})
        if not keys:
            return 0
        self._sync_hr_attendance(shift_map, employees, keys)
        self._after_process(keys)
        return len(keys)

    @api.model
    def _get_duplicate_gap(self):
        return timedelta(minutes=self.env['ir.config_parameter'].sudo().get_int('srijon_hr.duplicate_punch_minutes', 1))

    def _get_work_dates(self, shift_map):
        """``{punch: work date}`` of these punches, and of earlier processed ones they move to another date.

        Punches of several gates arrive in any order, so where two shifts meet the neighbours are judged again.
        """
        result = {}
        gap, day = self._get_duplicate_gap(), timedelta(days=1)
        for employee, punches in self.grouped('employee_id').items():
            moments = punches.mapped('punch_datetime')
            dates = {shift_map.work_date(employee.id, moment) for moment in moments}
            if not any(shift_map.overlaps_previous(employee.id, date + shift) for date in dates for shift in (timedelta(), day)):
                result.update({punch: shift_map.work_date(employee.id, punch.punch_datetime) for punch in punches})
                continue
            first, last = min(moments), max(moments)
            nearby = punches | self.search([
                ('employee_id', '=', employee.id),
                ('state', 'in', ('matched', 'processed', 'duplicate')),
                ('punch_datetime', '>=', first - 2 * day),
                ('punch_datetime', '<=', last + 2 * day),
            ])
            work_dates = shift_map.work_dates(employee.id, nearby.mapped('punch_datetime'), gap)
            for punch in nearby:
                work_date = work_dates[punch.punch_datetime]
                moved = punch.work_date != work_date and first - day <= punch.punch_datetime <= last + day
                if punch in punches or (moved and punch.state != 'matched'):
                    result[punch] = work_date
        return result

    def _release_attendance(self, shift_map):
        """Remove the attendance built with this punch on its old work date; the sync builds it again.

        :return: False when someone corrected that attendance by hand, then the punch must stay
        """
        self.ensure_one()
        moment = self.punch_datetime
        attendances = self.env['hr.attendance'].sudo().with_context(srijon_skip_day_sync=SYSTEM_TOKEN, tracking_disable=True).search([
            ('employee_id', '=', self.employee_id.id), ('source_attendance_id', '=', False),
            '|', ('check_in', '=', moment), ('check_out', '=', moment),
        ]).filtered(lambda a: shift_map.work_date(a.employee_id.id, a.check_in) == self.work_date)
        times = {time for a in attendances for time in (a.check_in, a.check_out) if time}
        if times - set(self.search([('employee_id', '=', self.employee_id.id), ('punch_datetime', 'in', list(times))]).mapped('punch_datetime')):
            return False
        attendances.unlink()
        return True

    def _sync_hr_attendance(self, shift_map, employees, keys):
        gap = self._get_duplicate_gap()
        work_dates = [key[1] for key in keys]
        day_punches = self.search([
            ('employee_id', 'in', employees.ids),
            ('work_date', 'in', list(set(work_dates))),
            ('state', 'in', ('matched', 'processed', 'duplicate')),
        ], order='punch_datetime, id').grouped(lambda p: (p.employee_id.id, p.work_date))
        # skip_time_rules: overtime comes from the job card, and an old attendance without check-out
        # must not block today's punches of the whole factory.
        attendance_model = self.env['hr.attendance'].sudo().with_context(
            skip_time_rules=True, srijon_skip_day_sync=SYSTEM_TOKEN, tracking_disable=True)
        existing = defaultdict(lambda: attendance_model)
        for att in attendance_model.search([
            ('employee_id', 'in', employees.ids),
            ('source_attendance_id', '=', False),
            ('state', '!=', 'refused'),
            ('check_in', '>=', datetime.combine(min(work_dates) - timedelta(days=1), datetime.min.time())),
            ('check_in', '<=', datetime.combine(max(work_dates) + timedelta(days=2), datetime.min.time())),
        ], order='check_in'):
            existing[att.employee_id.id, shift_map.work_date(att.employee_id.id, att.check_in)] |= att

        to_create, processed, duplicate = [], self.browse(), self.browse()
        for key in keys:
            kept = self.browse()
            for punch in day_punches.get(key, self.browse()):
                if kept and punch.punch_datetime - kept[-1].punch_datetime <= gap:
                    duplicate |= punch
                else:
                    kept |= punch
            if not kept:
                continue
            processed |= kept
            check_in, check_out = self._pair_punches(shift_map, key, kept.mapped('punch_datetime'))
            attendances = existing[key]
            if attendances:
                first, last = attendances[0], attendances[-1]
                if check_in and check_in < first.check_in:
                    first.check_in = check_in
                if check_out and check_out > last.check_in and (not last.check_out or check_out > last.check_out):
                    last.check_out = check_out
            elif check_in:
                to_create.append({
                    'employee_id': key[0],
                    'check_in': check_in,
                    'check_out': check_out,
                    'state': 'validated',
                    'in_mode': 'technical',
                    'out_mode': 'technical',
                })
        attendance_model.create(to_create)
        processed.filtered(lambda p: p.state != 'processed').write({'state': 'processed'})
        duplicate.filtered(lambda p: p.state != 'duplicate').write({'state': 'duplicate'})

    @api.model
    def _pair_punches(self, shift_map, key, moments):
        """First punch is in, last is out. A single punch close to the shift end is a lone out."""
        if len(moments) > 1:
            return moments[0], moments[-1]
        bounds = shift_map.bounds(*key)
        if bounds and abs(moments[0] - bounds[1]) < abs(moments[0] - bounds[0]):
            return False, moments[0]
        return moments[0], False

    def action_process_to_attendance(self):
        self.filtered(lambda p: p.state == 'processed').write({'state': 'matched'})
        count = self._process()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Punches Processed'),
                'message': self.env._('Attendance updated for %s employee day(s).', count),
                'type': 'success',
                'sticky': False,
            },
        }

    @api.model
    def _cron_process_punches(self, limit=2000):
        """Process waiting punches, including cards assigned and periods unlocked since the import."""
        domain = [
            ('state', 'in', ('raw', 'unmatched', 'matched')),
            ('punch_datetime', '>=', fields.Datetime.now() - timedelta(days=62)),
        ]
        last_id = 0
        remaining = self.search_count(domain)
        self.env['ir.cron']._commit_progress(remaining=remaining)
        while punches := self.search(domain + [('id', '>', last_id)], order='id', limit=limit):
            last_id = punches[-1].id
            for recs in punches.grouped('company_id').values():
                recs._process()
            remaining -= len(punches)
            if not self.env['ir.cron']._commit_progress(len(punches), remaining=max(remaining, 0)):
                break
