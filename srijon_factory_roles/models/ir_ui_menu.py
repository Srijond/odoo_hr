from odoo import models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    def _visible_menu_ids(self, debug=False):
        """Leave out the menus that are hidden for the role of the user, with their submenus."""
        visible_ids = super()._visible_menu_ids(debug)
        hidden_menus = self.env.user.sudo().factory_role_id.hidden_menu_ids
        if not hidden_menus:
            return visible_ids
        return visible_ids - set(self.sudo()._search([('id', 'child_of', hidden_menus.ids)]))
