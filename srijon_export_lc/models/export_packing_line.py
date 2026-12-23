from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ExportPackingLine(models.Model):
    """A range of identical cartons. A mixed carton has one line per item with the same carton numbers;
    enter its weight and size on the first of those lines only."""

    _name = 'export.packing.line'
    _description = 'Packing List Line'
    _order = 'carton_series, carton_from, id'

    shipment_id = fields.Many2one('export.shipment', required=True, ondelete='cascade', index=True)
    shipment_line_id = fields.Many2one(
        'export.shipment.line', string='Item', required=True, ondelete='cascade', index=True,
        domain="[('shipment_id', '=', shipment_id)]",
    )
    color = fields.Char(related='shipment_line_id.color')
    size = fields.Char(related='shipment_line_id.size')
    country_group = fields.Char(help='Destination countries of the carton, e.g. "DE,AT,IT".')
    sub_order_number = fields.Char(string='Buyer Sub-Order')
    gsp_code = fields.Char(string='GSP', help='Destination code printed on the buyer packing list.')
    carton_series = fields.Char(
        help='Cartons are numbered from 1 again in every series. Import sets the order number, so that the '
             'packing lists of two orders can both start at carton 1.',
    )
    carton_from = fields.Integer(string='Carton From', required=True, default=1)
    carton_to = fields.Integer(string='Carton To', required=True, default=1)
    carton_count = fields.Integer(string='Cartons', compute='_compute_quantities', store=True)
    qty_per_carton = fields.Float(string='Qty per Carton', digits='Product Unit', required=True)
    total_qty = fields.Float(string='Total Qty', digits='Product Unit', compute='_compute_quantities', store=True)
    net_weight = fields.Float(string='Net Wt per Carton (kg)', digits='Stock Weight')
    gross_weight = fields.Float(string='Gross Wt per Carton (kg)', digits='Stock Weight')
    length = fields.Float(string='L (cm)')
    width = fields.Float(string='W (cm)')
    height = fields.Float(string='H (cm)')
    cbm = fields.Float(string='CBM', digits=(16, 3), compute='_compute_cbm', store=True)

    _carton_range = models.Constraint(
        'CHECK(carton_from > 0 AND carton_to >= carton_from)', 'The carton range is not valid.')
    _qty_positive = models.Constraint('CHECK(qty_per_carton > 0)', 'The quantity per carton must be positive.')

    @api.depends('carton_from', 'carton_to', 'qty_per_carton')
    def _compute_quantities(self):
        for line in self:
            line.carton_count = max(line.carton_to - line.carton_from + 1, 0)
            line.total_qty = line.carton_count * line.qty_per_carton

    @api.depends('carton_from', 'carton_to', 'length', 'width', 'height')
    def _compute_cbm(self):
        for line in self:
            line.cbm = line.carton_count * line.length * line.width * line.height / 1_000_000

    @api.constrains('net_weight', 'gross_weight')
    def _check_weights(self):
        for line in self:
            if line.gross_weight and line.gross_weight < line.net_weight:
                raise ValidationError(_('The gross weight cannot be lower than the net weight.'))

    def _count_distinct_cartons(self):
        """Cartons covered by the ranges; a carton shared by several items counts once."""
        count, last_carton, last_series = 0, 0, None
        for series, carton_from, carton_to in sorted(
            (line.carton_series or '', line.carton_from, line.carton_to) for line in self
        ):
            if series != last_series:
                last_carton, last_series = 0, series
            if carton_to > last_carton:
                count += carton_to - max(carton_from, last_carton + 1) + 1
                last_carton = carton_to
        return count

    def _get_size_matrix(self):
        """Packing list as printed: one row per carton content, one column per size."""
        sizes = {}
        rows = {}
        last_range = None
        for line in self:
            item = line.shipment_line_id
            size = line.size or ''
            if size not in sizes:
                sizes[size] = item._get_size_sort_key()
            key = (
                line.carton_series, line.carton_from, line.carton_to, line.country_group, line.gsp_code,
                line.sub_order_number, item.order_id, item.product_id.product_tmpl_id, line.color,
            )
            carton_range = key[:3]
            row = rows.setdefault(key, {
                'line': line, 'is_first_of_carton': carton_range != last_range, 'quantities': {}, 'total_qty': 0.0, 'net_weight': 0.0, 'gross_weight': 0.0, 'cbm': 0.0})
            row['quantities'][size] = row['quantities'].get(size, 0.0) + line.qty_per_carton
            row['total_qty'] += line.total_qty
            row['net_weight'] += line.net_weight * line.carton_count
            row['gross_weight'] += line.gross_weight * line.carton_count
            row['cbm'] += line.cbm
            last_range = carton_range
        return {'sizes': sorted(sizes, key=sizes.get), 'rows': list(rows.values())}
