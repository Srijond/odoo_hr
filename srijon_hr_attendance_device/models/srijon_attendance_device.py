from odoo import fields, models


class SrijonAttendanceDevice(models.Model):
    _name = 'srijon.attendance.device'
    _description = 'Attendance Punch Device'
    _order = 'name'

    name = fields.Char(required=True)
    machine_id = fields.Char(string='Machine ID', required=True, index=True)
    device_type = fields.Selection(
        [
            ('zkteco', 'ZKTeco'),
            ('anviz', 'Anviz'),
            ('generic', 'Generic / CSV'),
        ],
        string='Device Type',
        default='zkteco',
    )
    ip_address = fields.Char(string='IP Address')
    port = fields.Integer(default=4370)
    department_id = fields.Many2one('hr.department', string='Gate / Unit / Department')
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
    )
    active = fields.Boolean(default=True)
    note = fields.Text()

    _machine_id_company_unique = models.Constraint(
        'UNIQUE(machine_id, company_id)',
        'Machine ID must be unique per company.',
    )
