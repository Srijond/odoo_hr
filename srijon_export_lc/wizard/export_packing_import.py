import re
from collections import defaultdict

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_round

from odoo.addons.lc_flow.doc_extract import ExtractError, extract_packing_list


def _normalize(text):
    return re.sub(r'\W+', '', text or '').lower()


class ExportPackingImport(models.TransientModel):
    """Read the size-wise packing list of an order and match it with the invoice lines before saving."""

    _name = 'export.packing.import'
    _description = 'Import Packing List'

    shipment_id = fields.Many2one('export.shipment', required=True, readonly=True)
    shipment_state = fields.Selection(related='shipment_id.state')
    available_order_ids = fields.Many2many('sale.order', compute='_compute_available_order_ids')
    order_id = fields.Many2one(
        'sale.order', string='Order of This Packing List', domain="[('id', 'in', available_order_ids)]",
        compute='_compute_order_id', store=True, readonly=False)
    packing_file = fields.Binary(string='Packing List File', attachment=False)
    packing_filename = fields.Char()
    is_read = fields.Boolean()
    warning_text = fields.Text(readonly=True)

    total_cartons = fields.Integer(string='Cartons', readonly=True)
    total_qty = fields.Float(string='Packed Quantity', digits='Product Unit', readonly=True)
    total_net_weight = fields.Float(string='Net Weight (kg)', digits='Stock Weight')
    total_gross_weight = fields.Float(string='Gross Weight (kg)', digits='Stock Weight')
    length = fields.Float(string='Carton Length (cm)')
    width = fields.Float(string='Carton Width (cm)')
    height = fields.Float(string='Carton Height (cm)')

    item_ids = fields.One2many('export.packing.import.item', 'import_id', string='Items')
    has_difference = fields.Boolean(compute='_compute_has_difference')
    is_update_invoice_qty = fields.Boolean(string='Change the Invoice to the Packed Quantities')

    @api.depends('shipment_id')
    def _compute_available_order_ids(self):
        for wizard in self:
            wizard.available_order_ids = wizard.shipment_id.line_ids.order_id

    @api.depends('shipment_id')
    def _compute_order_id(self):
        for wizard in self:
            orders = wizard.shipment_id.line_ids.order_id
            wizard.order_id = orders if len(orders) == 1 else False

    @api.depends('item_ids.packed_qty', 'item_ids.shipment_line_id', 'order_id')
    def _compute_has_difference(self):
        for wizard in self:
            packed_qty = wizard._get_packed_qty()
            wizard.has_difference = any(
                line.uom_id.compare(line.product_qty, packed_qty.get(line, 0.0))
                for line in wizard._get_order_lines())

    # ------------------------------------------------------------------ reading
    @api.onchange('packing_file')
    def _onchange_packing_file(self):
        self.is_read = False
        self.warning_text = False
        self.item_ids = [Command.clear()]
        if not self.packing_file:
            return
        try:
            result = self._read_file()
        except ExtractError as error:
            self.warning_text = str(error)
            return
        if not result['rows']:
            self.warning_text = _(
                'No carton table was found. The file needs one row per carton, a column per size and a Total column.')
            return
        self.order_id = self.order_id or self._find_order(result['text'])
        dimensions = result['dimensions'] or (0.0, 0.0, 0.0)
        self.update({
            'is_read': True,
            'warning_text': '\n'.join(result['warnings']) or False,
            'total_cartons': self._count_cartons(result['rows']),
            'total_qty': sum(
                quantity * self._get_carton_count(row) for row in result['rows'] for quantity in row['sizes'].values()),
            'total_net_weight': result['net_weight'],
            'total_gross_weight': result['gross_weight'],
            'length': dimensions[0], 'width': dimensions[1], 'height': dimensions[2],
            'item_ids': [Command.create(vals) for vals in self._prepare_items(result)],
        })
        self._match_items()

    @api.onchange('order_id')
    def _onchange_order_id(self):
        self._match_items()

    def _read_file(self):
        return extract_packing_list(self.packing_file.content, self.packing_filename or 'packing.pdf')

    def _find_order(self, text):
        """The only order of the shipment whose PO number is printed on the packing list."""
        words = set(re.findall(r'\w+', text))
        orders = self.shipment_id.line_ids.order_id.filtered(lambda order: order.client_order_ref in words)
        return orders if len(orders) == 1 else self.env['sale.order']

    @api.model
    def _get_carton_count(self, row):
        return row['carton_to'] - row['carton_from'] + 1

    @api.model
    def _count_cartons(self, rows):
        return len({carton for row in rows for carton in range(row['carton_from'], row['carton_to'] + 1)})

    @api.model
    def _prepare_items(self, result):
        """One item per colour and size, in the order of the size columns."""
        quantities = defaultdict(float)
        for row in result['rows']:
            for size, quantity in row['sizes'].items():
                quantities[row['color'], size] += quantity * self._get_carton_count(row)
        return [
            {'color': color, 'size': size, 'packed_qty': quantity}
            for (color, size), quantity in sorted(
                quantities.items(), key=lambda item: (item[0][0], result['sizes'].index(item[0][1])))
        ]

    # ------------------------------------------------------------------ matching with the invoice lines
    def _get_order_lines(self):
        self.ensure_one()
        return self.shipment_id.line_ids.filtered(lambda line: line.order_id == self.order_id)

    def _match_items(self):
        lines = self._get_order_lines()
        for item in self.item_ids:
            item.shipment_line_id = self._find_shipment_line(lines, item.color, item.size)

    @api.model
    def _find_shipment_line(self, lines, color, size):
        """The single line with this size and colour; an ambiguous match is left to the user."""
        if any(lines.mapped('size')):
            lines = lines.filtered(lambda line: _normalize(line.size) == _normalize(size))
        if len(lines) > 1 and color:
            lines = lines.filtered(lambda line: _normalize(color) in _normalize(line.color))
        return lines if len(lines) == 1 else lines.browse()

    def _get_packed_qty(self):
        packed_qty = defaultdict(float)
        for item in self.item_ids:
            packed_qty[item.shipment_line_id._origin] += item.packed_qty
        return packed_qty

    # ------------------------------------------------------------------ result
    def action_apply(self):
        """Replace the packing list of this order; packing lists of other orders stay."""
        self.ensure_one()
        shipment = self.shipment_id
        shipment._ensure_state(('draft', 'confirmed'), _('import the packing list'))
        missing = self.item_ids.filtered(lambda item: not item.shipment_line_id)
        if missing:
            raise UserError(_(
                'Select the invoice line of: %s', ', '.join(
                    ' '.join(filter(None, (item.color, item.size))) for item in missing)))
        if self.is_update_invoice_qty:
            self._update_invoice_quantities()
        shipment.packing_line_ids.filtered(
            lambda line: line.shipment_line_id.order_id == self.order_id).unlink()
        self.env['export.packing.line'].create(self._prepare_packing_lines())
        shipment.message_post(
            body=_('Packing list imported.'),
            attachments=[(self.packing_filename or 'packing.pdf', self.packing_file.content)],
        )
        return {'type': 'ir.actions.act_window_close'}

    def _update_invoice_quantities(self):
        self.shipment_id._ensure_state('draft', _('change the invoice quantities'))
        packed_qty = self._get_packed_qty()
        for line in self._get_order_lines():
            if packed_qty.get(line):
                line.product_qty = packed_qty[line]
            else:
                line.unlink()

    def _prepare_packing_lines(self):
        """One line per item of a carton range. Weights and size go on the first line of a carton only."""
        lines_by_item = {(item.color or '', item.size): item.shipment_line_id for item in self.item_ids}
        ranges = self._merge_identical_cartons(self._read_file()['rows'])
        weights = self._spread_weights(ranges)
        vals_list = []
        for (carton_from, carton_to, rows), (net_weight, gross_weight) in zip(ranges, weights):
            carton_vals = {
                'net_weight': net_weight, 'gross_weight': gross_weight,
                'length': self.length, 'width': self.width, 'height': self.height,
            }
            for row in rows:
                for size, quantity in row['sizes'].items():
                    vals_list.append({
                        'shipment_id': self.shipment_id.id,
                        'shipment_line_id': lines_by_item[row['color'], size].id,
                        'carton_series': self.order_id.client_order_ref or self.order_id.name,
                        'carton_from': carton_from,
                        'carton_to': carton_to,
                        'country_group': row['country_group'],
                        'sub_order_number': row['sub_order'],
                        'gsp_code': row['gsp'],
                        'qty_per_carton': quantity,
                        **carton_vals,
                    })
                    carton_vals = {}
        return vals_list

    @api.model
    def _merge_identical_cartons(self, rows):
        """[(carton_from, carton_to, rows)]: consecutive cartons with the same content share one range.

        The last carton stays alone, so that it can take the rounding of the weights.
        """
        cartons = defaultdict(list)
        for row in rows:
            for carton in range(row['carton_from'], row['carton_to'] + 1):
                cartons[carton].append(row)
        ranges, last_carton, last_content = [], max(cartons), None
        for carton, content_rows in sorted(cartons.items()):
            content = [
                (row['country_group'], row['color'], row['gsp'], row['sub_order'], row['sizes'])
                for row in content_rows]
            if ranges and carton != last_carton and ranges[-1][1] == carton - 1 and content == last_content:
                ranges[-1] = (ranges[-1][0], carton, ranges[-1][2])
            else:
                ranges.append((carton, carton, content_rows))
            last_content = content
        return ranges

    def _spread_weights(self, ranges):
        """The file shows only total weights: every carton gets the average, the last one the rest."""
        digits = self.env['decimal.precision'].precision_get('Stock Weight')
        count = sum(carton_to - carton_from + 1 for carton_from, carton_to, _rows in ranges)
        spread = []
        for total in (self.total_net_weight, self.total_gross_weight):
            average = float_round(total / count, precision_digits=digits)
            rest = float_round(total - average * (count - 1), precision_digits=digits)
            spread.append([average] * (len(ranges) - 1) + [rest])
        if float_compare(spread[1][-1], spread[0][-1], precision_digits=digits) < 0 and self.total_gross_weight:
            raise UserError(_('The gross weight cannot be lower than the net weight.'))
        return list(zip(*spread))


class ExportPackingImportItem(models.TransientModel):
    _name = 'export.packing.import.item'
    _description = 'Item Read from Packing List'

    import_id = fields.Many2one('export.packing.import', required=True, ondelete='cascade')
    shipment_id = fields.Many2one(related='import_id.shipment_id')
    order_id = fields.Many2one(related='import_id.order_id')
    color = fields.Char(string='Colour in File', readonly=True)
    size = fields.Char(string='Size in File', readonly=True)
    packed_qty = fields.Float(string='Packed', digits='Product Unit', readonly=True)
    shipment_line_id = fields.Many2one(
        'export.shipment.line', string='Invoice Line',
        domain="[('shipment_id', '=', shipment_id), ('order_id', '=', order_id)]")
    invoiced_qty = fields.Float(related='shipment_line_id.product_qty', string='Invoiced')
    difference_qty = fields.Float(string='Difference', digits='Product Unit', compute='_compute_difference_qty')

    @api.depends('packed_qty', 'invoiced_qty', 'shipment_line_id')
    def _compute_difference_qty(self):
        for item in self:
            item.difference_qty = item.packed_qty - item.invoiced_qty if item.shipment_line_id else 0.0
