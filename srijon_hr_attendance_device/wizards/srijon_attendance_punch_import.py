import csv
import io

from odoo import fields, models
from odoo.exceptions import UserError


class SrijonAttendancePunchImport(models.TransientModel):
    _name = 'srijon.attendance.punch.import'
    _description = 'Import Raw Attendance Punches'

    device_id = fields.Many2one('srijon.attendance.device', string='Default Device')
    file = fields.Binary(
        string='CSV / Excel / DAT File',
        help='Columns: card_id, punch time (device local time), [machine_id]. '
             'ZKTeco attlog.dat files (tab separated) are accepted.',
    )
    filename = fields.Char()
    raw_text = fields.Text(
        string='Or Paste Punch Lines',
        help='One punch per line: card_id,YYYY-MM-DD HH:MM:SS[,machine_id]',
    )
    auto_process = fields.Boolean(string='Auto Match & Create Attendances', default=True)

    def _read_rows(self):
        self.ensure_one()
        if not self.file:
            if not self.raw_text:
                raise UserError(self.env._('Upload a file or paste punch lines.'))
            return self._read_text(self.raw_text)
        content = self.file.content
        if content[:2] == b'PK':
            import openpyxl  # noqa: PLC0415
            sheet = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True).active
            rows = []
            for row in sheet.iter_rows(values_only=True):
                if len(row) >= 2 and row[0] not in (None, ''):
                    card = str(int(row[0])) if isinstance(row[0], float) and row[0].is_integer() else str(row[0])
                    rows.append((card, row[1], str(row[2]).strip() if len(row) > 2 and row[2] else False))
            return rows
        return self._read_text(content.decode('utf-8-sig', errors='ignore'))

    def _read_text(self, text):
        """CSV lines, or ZKTeco attlog lines (card TAB time TAB machine no. TAB status ...)."""
        rows = []
        for line in text.splitlines():
            if not line.strip():
                continue
            if '\t' in line:
                # The third attlog column is a verify/status code, not our machine id.
                parts = line.strip().split('\t')
                machine = False
            else:
                parts = next(csv.reader([line]))
                machine = parts[2].strip() if len(parts) > 2 and parts[2].strip() else False
            if len(parts) >= 2:
                rows.append((parts[0].strip(), parts[1].strip(), machine))
        return rows

    def action_import(self):
        self.ensure_one()
        _punches, summary = self.env['srijon.attendance.punch']._ingest(
            self._read_rows(), self.device_id, process=self.auto_process)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Import Complete'),
                'message': self.env._(
                    'Imported: %(imported)s, duplicate: %(duplicate)s, unreadable: %(invalid)s, unknown card: %(unmatched)s.',
                    **summary),
                'type': 'warning' if summary['invalid'] or summary['unmatched'] else 'success',
                'sticky': bool(summary['invalid'] or summary['unmatched']),
            },
        }
