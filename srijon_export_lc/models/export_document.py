from odoo import fields, models


class ExportLcDocument(models.Model):
    """Document demanded by an Export LC (field 46A); copied to the checklist of its shipments."""

    _name = 'export.lc.document'
    _description = 'Document Required by Export LC'
    _order = 'sequence, id'

    export_lc_id = fields.Many2one('export.lc', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Document', required=True)
    original_count = fields.Integer(string='Originals', default=1)
    copy_count = fields.Integer(string='Copies')
    is_required = fields.Boolean(string='Required', default=True)
    clause = fields.Text(string='LC Wording')


class ExportDocument(models.Model):
    """Document of a shipment to be presented to the bank."""

    _name = 'export.document'
    _description = 'Export Document'
    _order = 'sequence, id'

    shipment_id = fields.Many2one('export.shipment', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Document', required=True)
    document_number = fields.Char(string='Number')
    document_date = fields.Date(string='Date')
    original_count = fields.Integer(string='Originals', default=1)
    copy_count = fields.Integer(string='Copies')
    is_required = fields.Boolean(string='Required', default=True)
    clause = fields.Text(string='LC Wording', readonly=True)
    is_ready = fields.Boolean(string='Ready')
    attachment_ids = fields.Many2many('ir.attachment', string='Files', bypass_search_access=True)
