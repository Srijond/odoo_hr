from odoo import _, api, fields, models


class FactoryRoleLog(models.Model):
    """Who changed which role or user, and when. Nobody can edit or delete it."""

    _name = 'factory.role.log'
    _description = 'Role History'
    _order = 'id desc'
    _rec_name = 'subject'

    create_date = fields.Datetime(string='Date')
    create_uid = fields.Many2one('res.users', string='Changed By')
    user_id = fields.Many2one('res.users', string='User', ondelete='set null', index='btree_not_null')
    role_id = fields.Many2one('res.groups', string='Role', ondelete='set null', index='btree_not_null')
    subject = fields.Char(string='Changed User or Role', required=True)
    change = fields.Text(required=True)

    @api.model
    def _log(self, record, change):
        """:param record: the changed user or role"""
        owner = 'user_id' if record._name == 'res.users' else 'role_id'
        self.sudo().create({owner: record.id, 'subject': record.sudo().name, 'change': change})

    @api.model
    def _describe_difference(self, before, after):
        """Text of what was added and removed between two recordsets, empty when they are equal."""
        parts = []
        if added := after - before:
            parts.append(_("Added: %s", ', '.join(added.mapped('display_name'))))
        if removed := before - after:
            parts.append(_("Removed: %s", ', '.join(removed.mapped('display_name'))))
        return '\n'.join(parts)
