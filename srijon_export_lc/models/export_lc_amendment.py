from odoo import fields, models


class ExportLcAmendment(models.Model):
    """Amendment of an Export LC; the whole workflow comes from the import LC amendment."""

    _name = 'export.lc.amendment'
    _description = 'Export LC Amendment'
    _inherit = ['lc.amendment']

    _sequence_code = 'export.lc.amendment'
    _manager_group = 'srijon_export_lc.group_export_manager'

    lc_id = fields.Many2one(
        'export.lc', string='Export LC', required=True, ondelete='cascade', index=True, tracking=True)

    def _get_amendable_lc_states(self):
        return ('opened',)

    def _sync_lc_after_amendment(self):
        """The status of an Export LC does not depend on its shipped amount."""
