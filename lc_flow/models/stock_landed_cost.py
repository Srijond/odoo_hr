from odoo import Command, _, api, fields, models


class StockLandedCost(models.Model):
    """Extend stock.landed.cost to link directly to Import LC and Shipment."""

    _inherit = 'stock.landed.cost'

    lc_id = fields.Many2one(
        'lc.application',
        string='Letter of Credit',
        index=True,
        tracking=True,
    )
    lc_shipment_id = fields.Many2one(
        'lc.shipment',
        string='Import Shipment',
        index=True,
        tracking=True,
        domain="[('lc_id', '=?', lc_id)]",
    )
    customs_clearance_id = fields.Many2one(
        'lc.customs.clearance',
        string='Customs Clearance (B/E)',
        index=True,
        tracking=True,
    )

    @api.onchange('lc_shipment_id')
    def _onchange_lc_shipment_id(self):
        for rec in self:
            if rec.lc_shipment_id:
                rec.lc_id = rec.lc_shipment_id.lc_id
                pickings = rec.lc_shipment_id._get_landed_cost_pickings()
                if pickings:
                    rec.picking_ids = [Command.set(pickings.ids)]


class StockLandedCostLine(models.Model):
    _inherit = 'stock.landed.cost.lines'

    vendor_bill_line_id = fields.Many2one(
        'account.move.line',
        string='Source Vendor Bill Line',
        index='btree_not_null',
        readonly=True,
        copy=False,
        ondelete='set null',
        help='Vendor bill line this cost comes from, so that it is never added to the stock value twice.',
    )
    customs_clearance_id = fields.Many2one(
        'lc.customs.clearance',
        string='Source Customs Clearance',
        index='btree_not_null',
        readonly=True,
        copy=False,
        ondelete='set null',
    )

    @api.onchange('product_id')
    def onchange_product_id(self):
        res = super().onchange_product_id()
        for line in self:
            company = line.cost_id.company_id or self.env.company
            if line.product_id and company.lc_clearing_account_id and (line.cost_id.lc_id or line.cost_id.lc_shipment_id):
                line.account_id = company.lc_clearing_account_id
        return res
