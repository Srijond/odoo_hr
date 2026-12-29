from odoo import _, api, fields, models

LOGGED_FIELDS = ('implied_ids', 'hidden_menu_ids')


class ResGroups(models.Model):
    _inherit = 'res.groups'

    access_line_ids = fields.One2many('factory.access.line', 'role_id', string='Rights')
    decision_ids = fields.Many2many('factory.decision', string='Can Decide', compute='_compute_decision_ids')
    hidden_menu_ids = fields.Many2many(
        'ir.ui.menu', 'factory_role_hidden_menu_rel', 'role_id', 'menu_id', string='Hidden Menus',
        help="Users with this role do not see these menus and their submenus.")
    role_log_ids = fields.One2many('factory.role.log', 'role_id', string='History')

    @api.depends('implied_ids')
    def _compute_decision_ids(self):
        decisions = self.env['factory.decision'].search([])
        for group in self:
            group.decision_ids = decisions._filter_allowed(group.all_implied_ids)

    @api.constrains('user_ids', 'privilege_id')
    def _check_one_factory_role(self):
        self.user_ids._check_one_factory_role()

    def _filter_factory_roles(self):
        factory_role = self.env.ref('srijon_factory_roles.privilege_factory_role', raise_if_not_found=False)
        return self.filtered(lambda group: factory_role and group.privilege_id == factory_role)

    @api.model_create_multi
    def create(self, vals_list):
        groups = super().create(vals_list)
        for role in groups._filter_factory_roles():
            self.env['factory.role.log']._log(role, _("Role created"))
        return groups

    def write(self, vals):
        roles = self._filter_factory_roles()
        logged_fields = [name for name in LOGGED_FIELDS if name in vals]
        before = {(role, name): role[name] for role in roles for name in logged_fields}
        result = super().write(vals)
        log = self.env['factory.role.log']
        for (role, name), old_value in before.items():
            if difference := log._describe_difference(old_value, role[name]):
                log._log(role, f'{self._fields[name]._description_string(self.env)}\n{difference}')
        if roles and logged_fields:
            self.env.invalidate_all()
            self.env.transaction.invalidate_ormcache()  # the menus are cached per user
        return result

    @api.ondelete(at_uninstall=False)
    def _log_deleted_role(self):
        for role in self._filter_factory_roles():
            self.env['factory.role.log']._log(role, _("Role deleted"))

    def copy_data(self, default=None):
        """A copied role starts without users: they already have the original."""
        vals_list = super().copy_data(default)
        for group, vals in zip(self, vals_list):
            if group._filter_factory_roles():
                vals.pop('user_ids', None)
                vals['name'] = (default or {}).get('name') or _("%s (copy)", group.name)
        return vals_list
