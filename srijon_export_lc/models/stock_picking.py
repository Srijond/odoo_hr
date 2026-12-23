from odoo import fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    export_shipment_id = fields.Many2one(
        'export.shipment', string='Export Shipment', copy=False, index='btree_not_null',
        domain="[('state', 'not in', ('draft', 'cancelled')), ('company_id', '=', company_id)]",
    )
