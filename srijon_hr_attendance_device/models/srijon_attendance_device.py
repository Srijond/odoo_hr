import secrets

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.addons.base.models.res_partner import _tz_get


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
    tz = fields.Selection(
        _tz_get,
        string='Device Time Zone',
        help='Time zone of the clock in the device. Empty: the company time zone.',
    )
    api_token = fields.Char(
        string='API Token', copy=False, readonly=True, index=True, groups='hr.group_hr_manager',
        help='Sent by the device gateway in the X-Device-Token header.',
    )
    last_sync = fields.Datetime(string='Last Punch Received', readonly=True, copy=False)
    note = fields.Text()

    _machine_id_company_unique = models.Constraint(
        'UNIQUE(machine_id, company_id)',
        'Machine ID must be unique per company.',
    )

    def _get_tz(self):
        return (self and self.tz) or self.company_id.tz or self.env.company.tz or 'UTC'

    def action_generate_token(self):
        if not self.env.su and not self.env.user.has_group('hr.group_hr_manager'):
            raise AccessError(self.env._('Only HR Managers can create a device token.'))
        for device in self:
            device.api_token = secrets.token_urlsafe(32)

    @api.model
    def _find_by_token(self, token):
        if not token or len(token) < 32:
            return self.browse()
        return self.search([('api_token', '=', token)], limit=1)
