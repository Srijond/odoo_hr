from collections import defaultdict

from odoo import api, fields, models


class SrijonAttendancePunch(models.Model):
    _name = 'srijon.attendance.punch'
    _description = 'Raw Attendance Punch Log'
    _order = 'punch_datetime desc, id desc'

    card_id = fields.Char(string='Card / Badge ID', required=True, index=True)
    machine_id = fields.Char(string='Machine ID', index=True)
    device_id = fields.Many2one('srijon.attendance.device', string='Device', ondelete='set null')
    punch_datetime = fields.Datetime(string='Punch Time', required=True, index=True)
    punch_date = fields.Date(string='Date', compute='_compute_punch_date', store=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', index=True, ondelete='set null')
    state = fields.Selection(
        [
            ('raw', 'Raw'),
            ('matched', 'Matched'),
            ('unmatched', 'Unmatched'),
            ('processed', 'Processed'),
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

    @api.depends('punch_datetime')
    def _compute_punch_date(self):
        for rec in self:
            rec.punch_date = fields.Datetime.context_timestamp(rec, rec.punch_datetime).date() if rec.punch_datetime else False

    def action_match_employees(self):
        card_ids = list({p.card_id for p in self if p.card_id})
        employees = self.env['hr.employee'].search([('barcode', 'in', card_ids)])
        emp_by_card = {e.barcode: e for e in employees if e.barcode}

        machine_ids = list({p.machine_id for p in self if p.machine_id})
        devices = self.env['srijon.attendance.device'].search([('machine_id', 'in', machine_ids)])
        dev_by_machine = {d.machine_id: d for d in devices if d.machine_id}

        for punch in self:
            vals = {}
            if punch.machine_id and not punch.device_id and punch.machine_id in dev_by_machine:
                vals['device_id'] = dev_by_machine[punch.machine_id].id
            emp = emp_by_card.get(punch.card_id)
            if emp:
                vals['employee_id'] = emp.id
                if punch.state in ('raw', 'unmatched'):
                    vals['state'] = 'matched'
            else:
                if punch.state == 'raw':
                    vals['state'] = 'unmatched'
            if vals:
                punch.write(vals)

    def action_process_to_attendance(self):
        """Convert matched punches into hr.attendance records (first=in, last=out per employee/date)."""
        self.action_match_employees()
        matched = self.filtered(lambda p: p.employee_id and p.state in ('matched', 'raw'))
        grouped = defaultdict(list)
        for punch in matched:
            grouped[(punch.employee_id.id, punch.punch_date)].append(punch)

        attendance_model = self.env['hr.attendance']
        created_count = 0
        for (emp_id, _pdate), punches in grouped.items():
            punches_sorted = sorted(punches, key=lambda p: p.punch_datetime)
            first_dt = punches_sorted[0].punch_datetime
            last_dt = punches_sorted[-1].punch_datetime if len(punches_sorted) > 1 else False
            if last_dt and last_dt == first_dt:
                last_dt = False

            existing = attendance_model.search([
                ('employee_id', '=', emp_id),
                ('check_in', '<=', last_dt or first_dt),
                ('check_in', '>=', first_dt.replace(hour=0, minute=0, second=0)),
            ], limit=1)
            if existing:
                vals = {}
                if first_dt < existing.check_in:
                    vals['check_in'] = first_dt
                if last_dt and (not existing.check_out or last_dt > existing.check_out):
                    vals['check_out'] = last_dt
                if vals:
                    existing.write(vals)
            else:
                attendance_model.create({
                    'employee_id': emp_id,
                    'check_in': first_dt,
                    'check_out': last_dt,
                })
                created_count += 1
            self.browse([p.id for p in punches_sorted]).write({'state': 'processed'})

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Punches Processed'),
                'message': self.env._('Created %s attendance record(s).', created_count),
                'type': 'success',
                'sticky': False,
            },
        }
