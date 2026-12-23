import re

from odoo import Command, _, api, fields, models
from odoo.exceptions import ValidationError

COLOR_ATTRIBUTE = re.compile(r'colou?r', re.IGNORECASE)
SIZE_ATTRIBUTE = re.compile(r'size', re.IGNORECASE)


class ExportShipmentLine(models.Model):
    _name = 'export.shipment.line'
    _description = 'Export Shipment Line'
    _order = 'sequence, id'

    shipment_id = fields.Many2one('export.shipment', required=True, ondelete='cascade', index=True)
    export_lc_id = fields.Many2one(related='shipment_id.export_lc_id')
    currency_id = fields.Many2one(related='shipment_id.currency_id')
    sequence = fields.Integer(default=10)
    sale_line_id = fields.Many2one(
        'sale.order.line', string='Order Line', required=True, ondelete='restrict', index=True,
        domain="[('order_id.export_lc_id', '=', export_lc_id), ('order_id.state', '=', 'sale'),"
               " ('display_type', '=', False), ('is_downpayment', '=', False)]",
    )
    order_id = fields.Many2one(related='sale_line_id.order_id', store=True, index=True)
    buyer_order_number = fields.Char(string='Buyer PO', related='order_id.client_order_ref')
    product_id = fields.Many2one(related='sale_line_id.product_id', store=True)
    uom_id = fields.Many2one(related='sale_line_id.product_uom_id')
    color = fields.Char(compute='_compute_color_and_size')
    size = fields.Char(compute='_compute_color_and_size')
    hs_code = fields.Char(string='HS Code')
    ordered_qty = fields.Float(related='sale_line_id.product_uom_qty', string='Ordered')
    delivered_qty = fields.Float(
        string='Delivered', digits='Product Unit', compute='_compute_delivered_qty',
        help='Validated quantity on the deliveries linked to this shipment.',
    )
    product_qty = fields.Float(string='Quantity', digits='Product Unit', required=True)
    price_unit = fields.Float(
        string='Unit Price', digits='Product Price', compute='_compute_price_unit', precompute=True, store=True,
        readonly=False,
    )
    price_subtotal = fields.Monetary(string='Amount', compute='_compute_price_subtotal', store=True)
    pcs_per_carton = fields.Float(string='Pcs per Carton', digits='Product Unit')

    _product_qty_positive = models.Constraint('CHECK(product_qty > 0)', 'The shipped quantity must be positive.')
    _price_unit_not_negative = models.Constraint('CHECK(price_unit >= 0)', 'The unit price cannot be negative.')

    @api.depends('product_id')
    def _compute_display_name(self):
        for line in self:
            line.display_name = line.product_id.display_name

    @api.depends('product_id')
    def _compute_color_and_size(self):
        for line in self:
            values = line.product_id.product_template_attribute_value_ids
            line.color = ', '.join(
                value.name for value in values if COLOR_ATTRIBUTE.search(value.attribute_id.name or ''))
            line.size = ', '.join(
                value.name for value in values if SIZE_ATTRIBUTE.search(value.attribute_id.name or ''))

    def _get_size_sort_key(self):
        """Sizes in the order of the product attribute (XS, S, M...), not alphabetically."""
        self.ensure_one()
        values = self.product_id.product_template_attribute_value_ids.product_attribute_value_id
        return [(value.sequence, value.id) for value in values if SIZE_ATTRIBUTE.search(value.attribute_id.name or '')]

    @api.depends('sale_line_id')
    def _compute_price_unit(self):
        for line in self:
            sale_line = line.sale_line_id
            line.price_unit = sale_line.price_unit * (1 - sale_line.discount / 100)

    @api.depends('product_qty', 'price_unit', 'currency_id')
    def _compute_price_subtotal(self):
        for line in self:
            amount = line.product_qty * line.price_unit
            line.price_subtotal = line.currency_id.round(amount) if line.currency_id else amount

    @api.depends('shipment_id.picking_ids.state')
    def _compute_delivered_qty(self):
        delivered = {}
        pickings = self.shipment_id.picking_ids
        if pickings:
            for picking, sale_line, qty in self.env['stock.move'].sudo()._read_group(
                [('picking_id', 'in', pickings.ids), ('state', '=', 'done'), ('sale_line_id', '!=', False)],
                groupby=['picking_id', 'sale_line_id'],
                aggregates=['quantity_product_uom:sum'],
            ):
                key = (picking.export_shipment_id.id, sale_line.id)
                sign = -1 if picking.picking_type_code == 'incoming' else 1
                delivered[key] = delivered.get(key, 0.0) + sign * qty
        for line in self:
            qty = delivered.get((line.shipment_id._origin.id, line.sale_line_id._origin.id), 0.0)
            line.delivered_qty = line.product_id.uom_id._compute_quantity(qty, line.uom_id) if qty else 0.0

    @api.constrains('sale_line_id', 'shipment_id')
    def _check_sale_line_lc(self):
        for line in self:
            if line.order_id.export_lc_id != line.shipment_id.export_lc_id:
                raise ValidationError(_(
                    'Order %(order)s is not linked to %(lc)s.',
                    order=line.order_id.name, lc=line.shipment_id.export_lc_id.display_name,
                ))

    @api.model
    def _get_shipped_qty(self, sale_lines):
        """Quantity on confirmed shipments, by sales order line."""
        return dict(self._read_group(
            [('sale_line_id', 'in', sale_lines.ids), ('shipment_id.state', 'not in', ('draft', 'cancelled'))],
            groupby=['sale_line_id'],
            aggregates=['product_qty:sum'],
        ))

    def _check_ordered_qty(self):
        """The shipped quantity may exceed the order only within the LC tolerance."""
        shipped_qty = self._get_shipped_qty(self.sale_line_id)
        for line in self:
            limit = line.ordered_qty * (1 + line.export_lc_id.tolerance_percent / 100)
            if line.uom_id.compare(shipped_qty.get(line.sale_line_id, 0.0), limit) > 0:
                raise ValidationError(_(
                    '%(product)s (%(order)s): %(shipped)s shipped in total, but only %(limit)s allowed '
                    '(order quantity plus LC tolerance).',
                    product=line.product_id.display_name, order=line.order_id.name,
                    shipped=shipped_qty[line.sale_line_id], limit=limit,
                ))

    def _prepare_invoice_line_vals(self):
        self.ensure_one()
        return {
            **self.sale_line_id._prepare_invoice_line(quantity=self.product_qty),
            'price_unit': self.price_unit,
            'discount': 0.0,
            'sale_line_ids': [Command.set(self.sale_line_id.ids)],
        }
