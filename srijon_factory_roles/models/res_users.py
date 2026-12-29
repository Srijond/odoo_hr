from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command

ADMIN_ONLY = 'base.group_erp_manager'


class ResUsers(models.Model):
    _inherit = 'res.users'

    factory_role_id = fields.Many2one(
        'res.groups', string='Factory Role', groups=ADMIN_ONLY,
        compute='_compute_factory_role', inverse='_inverse_factory_role_id')
    extra_group_ids = fields.Many2many(
        'res.groups', string='Rights Outside the Role', groups=ADMIN_ONLY, compute='_compute_factory_role',
        help="Rights given to this user directly, on top of the role.")
    decision_ids = fields.Many2many(
        'factory.decision', string='Can Decide', groups=ADMIN_ONLY, compute='_compute_decision_ids')
    access_line_ids = fields.One2many(
        'factory.access.line', 'user_id', string='Documents', groups=ADMIN_ONLY)
    visible_menu_ids = fields.Many2many(
        'ir.ui.menu', string='Menus', groups=ADMIN_ONLY, compute='_compute_visible_menu_ids')
    role_log_ids = fields.One2many('factory.role.log', 'user_id', string='History', groups=ADMIN_ONLY)

    @api.depends('group_ids')
    def _compute_factory_role(self):
        admin_groups = self.env.ref('base.group_system') | self.env.ref(ADMIN_ONLY)
        for user in self:
            role = user.group_ids._filter_factory_roles()[:1]
            user.factory_role_id = role
            user.extra_group_ids = (user.group_ids - role.all_implied_ids).filtered(
                lambda group: group.privilege_id or group in admin_groups)

    def _inverse_factory_role_id(self):
        for user in self:
            new_role = user.factory_role_id
            old_roles = user.group_ids._filter_factory_roles() - new_role
            user.group_ids = [
                *(Command.unlink(role.id) for role in old_roles),
                *(Command.link(role.id) for role in new_role),
            ]

    @api.depends('group_ids')
    def _compute_decision_ids(self):
        decisions = self.env['factory.decision'].search([])
        for user in self:
            user.decision_ids = decisions._filter_allowed(user.all_group_ids)

    @api.depends('group_ids')
    def _compute_visible_menu_ids(self):
        menus = self.env['ir.ui.menu'].sudo()
        for user in self:
            visible_ids = menus.with_user(user)._visible_menu_ids() if user.id else ()
            user.visible_menu_ids = menus.browse(visible_ids).filtered('action')

    @api.constrains('group_ids')
    def _check_one_factory_role(self):
        """A second role would silently add its rights to the first one."""
        for user in self:
            roles = user.group_ids._filter_factory_roles()
            if len(roles) > 1:
                raise ValidationError(_(
                    '%(user)s already has a role. A user can have only one: %(roles)s.\n'
                    'Remove the old role first, or create a role that includes the rights of both.',
                    user=user.name, roles=', '.join(roles.mapped('name'))))

    def action_keep_only_role(self):
        """Remove the rights that were given to the user outside the role."""
        self.ensure_one()
        if self == self.env.user:
            raise UserError(_("You cannot remove your own rights. Ask another administrator."))
        if not self.factory_role_id:
            raise UserError(_("Choose a factory role for %s first.", self.name))
        self.group_ids = [
            Command.link(self.env.ref('base.group_user').id),
            *(Command.unlink(group.id) for group in self.extra_group_ids),
        ]

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        log = self.env['factory.role.log']
        for user in users.sudo():
            if role := user.group_ids._filter_factory_roles():
                log._log(user, log._describe_difference(role.browse(), role))
        return users

    def _log_group_changes(self, vals, old_group_ids, editing_groups=None):
        super()._log_group_changes(vals, old_group_ids, editing_groups)
        log = self.env['factory.role.log']
        for user in self.sudo():
            if difference := log._describe_difference(
                user.group_ids.browse(old_group_ids[user.id]), user.group_ids):
                log._log(user, difference)
