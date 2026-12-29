from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

from .factory_document import AREAS

OPERATION_BY_FIELD = {'can_read': 'r', 'can_create': 'c', 'can_write': 'u', 'can_unlink': 'd'}


class FactoryAccessLine(models.Model):
    """What a role or a user can do with one document.

    There is no table behind it: the ticks are read from the access rights of Odoo (``ir.access``), so
    this screen can never disagree with what Odoo really allows. A new tick on a role is saved there too.
    """

    _name = 'factory.access.line'
    _description = 'Access of a Role or User'
    _auto = False
    _order = 'sequence, id'

    role_id = fields.Many2one('res.groups', readonly=True)
    user_id = fields.Many2one('res.users', readonly=True)
    document_id = fields.Many2one('factory.document', string='Document', readonly=True)
    area = fields.Selection(AREAS, readonly=True)
    sequence = fields.Integer(readonly=True)

    can_read = fields.Boolean(string='See', compute='_compute_rights', readonly=False)
    can_create = fields.Boolean(string='Create', compute='_compute_rights', readonly=False)
    can_write = fields.Boolean(string='Edit', compute='_compute_rights', readonly=False)
    can_unlink = fields.Boolean(string='Delete', compute='_compute_rights', readonly=False)
    is_partial = fields.Boolean(
        string='Only Some Records', compute='_compute_rights',
        help="Sees only a part of the records, for example their own.")
    included_operations = fields.Char(
        compute='_compute_rights', help="Rights that come from the included groups. They cannot be unticked here.")

    @property
    def _table_sql(self):
        return SQL(
            """(
            SELECT (role.id * 10000 + document.id) * 2 AS id,
                   role.id AS role_id, NULL::integer AS user_id,
                   document.id AS document_id, document.area, document.sequence
              FROM res_groups role
              JOIN res_groups_privilege privilege ON privilege.id = role.privilege_id
              JOIN ir_model_data data
                ON data.model = 'res.groups.privilege' AND data.res_id = privilege.id
               AND data.module = 'srijon_factory_roles' AND data.name = 'privilege_factory_role'
        CROSS JOIN factory_document document
         UNION ALL
            SELECT (users.id * 10000 + document.id) * 2 + 1 AS id,
                   NULL::integer AS role_id, users.id AS user_id,
                   document.id AS document_id, document.area, document.sequence
              FROM res_users users
        CROSS JOIN factory_document document
            )""")

    @api.depends('role_id', 'user_id', 'document_id')
    def _compute_rights(self):
        for line in self:
            groups = line.user_id.sudo().all_group_ids or line.role_id.all_implied_ids
            model = line.document_id.model
            operations = line._get_operations(model, groups)
            for field, operation in OPERATION_BY_FIELD.items():
                line[field] = operation in operations
            line.is_partial = 'r' in operations and 'r' not in line._get_operations(model, groups, partial=False)
            line.included_operations = ''.join(sorted(
                line._get_operations(model, groups, ignored_access=line._get_extra_access())))

    @api.onchange('can_read')
    def _onchange_can_read(self):
        if not self.can_read:
            self.can_create = self.can_write = self.can_unlink = False

    @api.onchange('can_create', 'can_write', 'can_unlink')
    def _onchange_can_change(self):
        if self.can_create or self.can_write or self.can_unlink:
            self.can_read = True

    @api.model
    def _get_operations(self, model, groups, partial=True, ignored_access=()):
        """Set of the letters 'crud' that the groups allow on the model.

        :param partial: also count rights on only some of the records
        :param ignored_access: ``ir.access`` records to leave out
        """
        group_ids = set(groups.ids)
        ignored_ids = set(ignored_access.ids) if ignored_access else set()
        operations = set()
        for access in self.env['ir.access']._get_all_access().get(model, ()):
            if access.group_id not in group_ids or access.id in ignored_ids:
                continue
            is_domain = not isinstance(access.domain, str)
            if is_domain and access.domain.is_false():
                continue
            if partial or (is_domain and access.domain.is_true()):
                operations.update(access.operation)
        return operations

    def _get_extra_access(self):
        """The access rights that were ticked on this screen for the role."""
        self.ensure_one()
        return self.role_id.access_ids.filtered(lambda access: (
            access.model_id.model in self.document_id._get_models()
            and not access.domain and not access.is_standard))

    def write(self, vals):
        self.check_access('write')
        ticks = {operation: vals[field] for field, operation in OPERATION_BY_FIELD.items() if field in vals}
        for line in self:
            line._set_ticks(ticks)
        return True

    def _set_ticks(self, ticks):
        """:param ticks: ``{operation: bool}``, only the changed ones"""
        self.ensure_one()
        if not self.role_id:
            raise UserError(_("Change the role of the user, not the rights of one user."))
        before = self._get_tick_names()
        included = set(self.included_operations)
        wanted = {
            operation for field, operation in OPERATION_BY_FIELD.items()
            if ticks.get(operation, self[field])
        }
        if included - wanted:
            raise UserError(_(
                "%(document)s: this right comes from the rights the role includes. "
                "Remove it under \"Includes the Rights Of\".", document=self.document_id.name))
        if wanted:
            wanted.add('r')  # nobody can change what they cannot see
        self._save_extra_operations(wanted - included)
        self.env['factory.role.log']._log(self.role_id, _(
            "%(document)s: %(before)s → %(after)s",
            document=self.document_id.name, before=before, after=self._get_tick_names()))

    def _save_extra_operations(self, operations):
        self._get_extra_access().unlink()
        if operations:
            self.env['ir.access'].create([{
                'name': f'{self.role_id.name}: {self.document_id.name}',
                'model_id': self.env['ir.model']._get_id(model),
                'group_id': self.role_id.id,
                'operation': ''.join(letter for letter in 'crud' if letter in operations),
            } for model in self.document_id._get_models()])

    def _get_tick_names(self):
        labels = self.fields_get(OPERATION_BY_FIELD, ['string'])
        return ', '.join(labels[field]['string'] for field in OPERATION_BY_FIELD if self[field]) or _("nothing")
