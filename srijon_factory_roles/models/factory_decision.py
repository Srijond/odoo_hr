from odoo import fields, models

from .factory_document import AREAS


class FactoryDecision(models.Model):
    """A step that needs more than edit rights, e.g. opening an LC or posting its entries."""

    _name = 'factory.decision'
    _description = 'Factory Decision'
    _order = 'sequence, id'

    sequence = fields.Integer()
    area = fields.Selection(AREAS, required=True)
    name = fields.Char(required=True, translate=True)
    group_id = fields.Many2one('res.groups', required=True, ondelete='cascade')
    document_id = fields.Many2one(
        'factory.document', ondelete='cascade', help="The decision also needs the right to edit this document.")

    def _filter_allowed(self, groups):
        """The decisions that a member of all these groups can take."""
        access = self.env['factory.access.line']
        return self.filtered(lambda decision: decision.group_id in groups and (
            not decision.document_id
            or 'u' in access._get_operations(decision.document_id.model, groups)))
