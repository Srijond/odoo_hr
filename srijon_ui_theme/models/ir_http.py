from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        info = super().session_info()
        params = self.env['ir.config_parameter'].sudo()
        info['srijon_ui_config'] = {
            'menu_layout': params.get_str('srijon_hr.menu_layout', 'left_drawer'),
            'chatter_default_hidden': params.get_bool('srijon_hr.chatter_default_hidden', True),
        }
        return info
