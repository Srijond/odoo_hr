import base64
import csv
import io
from datetime import datetime

from odoo import fields, models
from odoo.exceptions import UserError


class SrijonAttendancePunchImport(models.TransientModel):
    _name = 'srijon.attendance.punch.import'
    _description = 'Import Raw Attendance Punches'

    device_id = fields.Many2one('srijon.attendance.device', string='Default Device')
    file = fields.Binary(string='CSV File', help='Columns: card_id, punch_datetime (YYYY-MM-DD HH:MM:SS), [machine_id]')
    filename = fields.Char()
    raw_text = fields.Text(
        string='Or Paste Punch Lines',
        help='One punch per line: card_id,YYYY-MM-DD HH:MM:SS[,machine_id]',
    )
    auto_process = fields.Boolean(string='Auto Match & Create Attendances', default=True)

    def _parse_datetime(self, value):
        value = (value or '').strip()
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M'):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
        return False

    def action_import(self):
        self.ensure_one()
        lines = []
        if self.file:
            content = base64.b64decode(self.file).decode('utf-8-sig', errors='ignore')
            lines.extend(csv.reader(io.StringIO(content)))
        elif self.raw_text:
            lines.extend(csv.reader(io.StringIO(self.raw_text)))
        else:
            raise UserError(self.env._('Upload a CSV file or paste punch lines.'))

        punch_model = self.env['srijon.attendance.punch']
        default_machine = self.device_id.machine_id if self.device_id else 'MANUAL'
        created_ids = []
        skipped = 0

        for row in lines:
            if not row or len(row) < 2:
                continue
            card_id = row[0].strip()
            dt = self._parse_datetime(row[1])
            if not card_id or not dt:
                skipped += 1
                continue
            machine_id = row[2].strip() if len(row) >= 3 and row[2].strip() else default_machine

            exists = punch_model.search_count([
                ('card_id', '=', card_id),
                ('machine_id', '=', machine_id),
                ('punch_datetime', '=', dt),
            ])
            if exists:
                skipped += 1
                continue
            punch = punch_model.create({
                'card_id': card_id,
                'machine_id': machine_id,
                'device_id': self.device_id.id if self.device_id else False,
                'punch_datetime': dt,
            })
            created_ids.append(punch.id)

        if created_ids and self.auto_process:
            punch_model.browse(created_ids).action_process_to_attendance()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Import Complete'),
                'message': self.env._('Imported: %s punch(es), Skipped/Duplicate: %s.', len(created_ids), skipped),
                'type': 'success',
                'sticky': False,
            },
        }
