from datetime import timedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare


class ExportShipment(models.Model):
    """One export consignment: commercial invoice, packing list, EXP and transport document."""

    _name = 'export.shipment'
    _description = 'Export Shipment / Commercial Invoice'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'lc.sequence.mixin', 'lc.state.guard.mixin']
    _order = 'shipment_date desc, id desc'
    _rec_names_search = ['name', 'commercial_invoice_number', 'bl_awb_number', 'exp_number']

    _sequence_code = 'export.shipment'
    _manager_group = 'srijon_export_lc.group_export_manager'

    export_lc_id = fields.Many2one(
        'export.lc', string='Export LC', required=True, ondelete='restrict', index=True, tracking=True,
        domain="[('state', '=', 'opened')]",
    )
    company_id = fields.Many2one(related='export_lc_id.company_id', store=True, index=True)
    company_currency_id = fields.Many2one(string='Company Currency', related='company_id.currency_id')
    currency_id = fields.Many2one(related='export_lc_id.currency_id', store=True)
    partner_id = fields.Many2one(related='export_lc_id.partner_id', store=True, index=True)
    export_type = fields.Selection(related='export_lc_id.export_type', store=True)

    commercial_invoice_number = fields.Char(
        string='Commercial Invoice No.', compute='_compute_commercial_invoice_number', store=True, readonly=False,
        copy=False, index='trigram', tracking=True,
    )
    commercial_invoice_date = fields.Date(
        required=True, default=fields.Date.context_today, copy=False, tracking=True)

    # EXP form and customs
    exp_number = fields.Char(string='EXP No.', copy=False, index='trigram', tracking=True)
    exp_date = fields.Date(string='EXP Date', copy=False, tracking=True)
    shipping_bill_number = fields.Char(string='Shipping Bill No.', copy=False)
    shipping_bill_date = fields.Date(copy=False)

    # Transport
    transport_mode = fields.Selection(
        [('sea', 'Sea'), ('air', 'Air'), ('land', 'Road')], required=True, default='sea', tracking=True)
    master_bl_awb_number = fields.Char(
        string='Master B/L or AWB No.', copy=False, help='Number of the carrier, when the forwarder issued its own B/L or AWB.')
    bl_awb_number = fields.Char(string='B/L, AWB or Truck Receipt No.', copy=False, index='trigram', tracking=True)
    shipment_date = fields.Date(
        string='Shipment Date', copy=False, tracking=True, help='On board date of the B/L or AWB, or delivery date by truck.')
    vessel_flight_name = fields.Char(string='Vessel / Flight / Truck No.')
    container_number = fields.Char(string='Container / Seal No.')
    pol_id = fields.Many2one(
        'lc.port', string='Port of Loading', compute='_compute_route', store=True, readonly=False)
    pod_id = fields.Many2one(
        'lc.port', string='Port of Discharge', compute='_compute_route', store=True, readonly=False)
    final_destination = fields.Char(compute='_compute_route', store=True, readonly=False)
    etd = fields.Date(string='ETD')
    eta = fields.Date(string='ETA')
    forwarder_id = fields.Many2one('res.partner', string='Freight Forwarder')
    cnf_agent_id = fields.Many2one('res.partner', string='C&F Agent')
    # Values as printed on the documents of others, compared with the invoice, packing list and LC
    exp_amount = fields.Monetary(string='EXP Value', copy=False)
    exp_fob_amount = fields.Monetary(string='FOB Value', copy=False)
    exp_freight_amount = fields.Monetary(string='Freight', copy=False)
    exp_insurance_amount = fields.Monetary(string='Insurance', copy=False)
    exp_cmt_amount = fields.Monetary(string='CMT Value', copy=False)
    shipping_bill_amount = fields.Monetary(string='Shipping Bill Value', copy=False)
    shipping_bill_rate = fields.Float(string='Customs Exchange Rate', digits=(12, 6), copy=False)
    shipping_bill_gross_weight = fields.Float(
        string='Shipping Bill Gross Weight (kg)', digits='Stock Weight', copy=False)
    shipping_bill_ud_number = fields.Char(string='UD No. on Shipping Bill', copy=False)
    transport_consignee = fields.Char(string='Consignee', copy=False)
    transport_destination_id = fields.Many2one('lc.port', string='Destination', copy=False)
    transport_cartons = fields.Integer(string='Cartons', copy=False)
    transport_gross_weight = fields.Float(string='B/L or AWB Gross Weight (kg)', digits='Stock Weight', copy=False)
    presentation_deadline = fields.Date(
        string='Present Documents By', compute='_compute_presentation_deadline', store=True,
        help='Shipment date plus the presentation days of the LC, but never after the LC expiry.',
    )
    rex_origin_criterion = fields.Char(
        string='REX Origin Criterion', compute='_compute_rex_origin_criterion', store=True, readonly=False,
        help='P for wholly obtained goods, or W and the 4-digit HS heading for sufficiently processed goods.',
    )

    partner_shipping_id = fields.Many2one(
        'res.partner', string='Delivery Address', compute='_compute_partner_shipping_id', store=True, readonly=False,
        help='Warehouse of the buyer, taken from the Sales Order.',
    )
    buyer_shipment_number = fields.Char(string="Buyer's Shipment No.", copy=False)
    has_country_groups = fields.Boolean(compute='_compute_has_country_groups')
    is_invoice_by_country_group = fields.Boolean(
        string='Invoice Print by Country Group', default=True,
        help='Print one invoice line per country group of the packing list instead of one per colour and size.',
    )

    shipping_marks = fields.Text()
    notes = fields.Text(string='Remarks')

    line_ids = fields.One2many('export.shipment.line', 'shipment_id', string='Invoice Lines', copy=True)
    packing_line_ids = fields.One2many('export.packing.line', 'shipment_id', string='Packing List')
    document_ids = fields.One2many('export.document', 'shipment_id', string='Documents')
    picking_ids = fields.One2many('stock.picking', 'export_shipment_id', string='Deliveries')
    picking_count = fields.Integer(compute='_compute_picking_count')
    is_delivery_mismatch = fields.Boolean(compute='_compute_is_delivery_mismatch')

    total_qty = fields.Float(compute='_compute_totals', store=True, digits='Product Unit')
    amount_total = fields.Monetary(string='Invoice Value', compute='_compute_totals', store=True, tracking=True)
    total_cartons = fields.Integer(compute='_compute_packing_totals', store=True)
    total_net_weight = fields.Float(
        string='Net Weight (kg)', compute='_compute_packing_totals', store=True, digits='Stock Weight')
    total_gross_weight = fields.Float(
        string='Gross Weight (kg)', compute='_compute_packing_totals', store=True, digits='Stock Weight')
    total_cbm = fields.Float(string='CBM', compute='_compute_packing_totals', store=True, digits=(16, 3))

    # Money
    invoice_id = fields.Many2one(
        'account.move', string='Customer Invoice', readonly=True, copy=False, index='btree_not_null')
    invoice_state = fields.Selection(related='invoice_id.state', string='Invoice Status')
    payment_state = fields.Selection(related='invoice_id.payment_state')
    submission_id = fields.Many2one(
        'export.bank.submission', string='Bank Submission', copy=False, index='btree_not_null', ondelete='set null',
        tracking=True,
    )
    realized_amount = fields.Monetary(string='Realized', compute='_compute_realization', store=True)
    outstanding_amount = fields.Monetary(string='Outstanding', compute='_compute_realization', store=True)
    realization_due_date = fields.Date(
        compute='_compute_realization_due_date', store=True,
        help='Last date to receive the proceeds under the exchange control rules.',
    )

    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('confirmed', 'Confirmed'),
            ('shipped', 'Shipped'),
            ('submitted', 'Documents at Bank'),
            ('realized', 'Realized'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status', default='draft', required=True, copy=False, index=True, tracking=True,
    )

    # ------------------------------------------------------------------ compute
    @api.depends('name', 'commercial_invoice_number')
    def _compute_display_name(self):
        for shipment in self:
            shipment.display_name = shipment.commercial_invoice_number or shipment.name

    @api.depends('name')
    def _compute_commercial_invoice_number(self):
        for shipment in self:
            shipment.commercial_invoice_number = shipment.commercial_invoice_number or shipment.name

    @api.depends('export_lc_id')
    def _compute_route(self):
        for shipment in self:
            shipment.pol_id = shipment.export_lc_id.pol_id
            shipment.pod_id = shipment.export_lc_id.pod_id
            shipment.final_destination = shipment.export_lc_id.final_destination

    @api.depends('line_ids.order_id')
    def _compute_partner_shipping_id(self):
        for shipment in self:
            addresses = shipment.line_ids.order_id.partner_shipping_id
            if len(addresses) == 1 or not shipment.partner_shipping_id:
                shipment.partner_shipping_id = addresses[:1]

    @api.depends('packing_line_ids.country_group')
    def _compute_has_country_groups(self):
        for shipment in self:
            shipment.has_country_groups = any(shipment.packing_line_ids.mapped('country_group'))

    @api.depends('line_ids.product_qty', 'line_ids.price_subtotal')
    def _compute_totals(self):
        for shipment in self:
            shipment.total_qty = sum(shipment.line_ids.mapped('product_qty'))
            shipment.amount_total = sum(shipment.line_ids.mapped('price_subtotal'))

    @api.depends(
        'packing_line_ids.carton_from', 'packing_line_ids.carton_to', 'packing_line_ids.carton_count',
        'packing_line_ids.net_weight', 'packing_line_ids.gross_weight', 'packing_line_ids.cbm',
    )
    def _compute_packing_totals(self):
        for shipment in self:
            lines = shipment.packing_line_ids
            shipment.total_cartons = lines._count_distinct_cartons()
            shipment.total_net_weight = sum(line.net_weight * line.carton_count for line in lines)
            shipment.total_gross_weight = sum(line.gross_weight * line.carton_count for line in lines)
            shipment.total_cbm = sum(lines.mapped('cbm'))

    @api.depends('picking_ids')
    def _compute_picking_count(self):
        for shipment in self:
            shipment.picking_count = len(shipment.picking_ids)

    @api.depends('line_ids.product_qty', 'line_ids.delivered_qty', 'state')
    def _compute_is_delivery_mismatch(self):
        for shipment in self:
            shipment.is_delivery_mismatch = shipment.state not in ('draft', 'cancelled') and any(
                line.product_id.type == 'consu' and line.uom_id.compare(line.product_qty, line.delivered_qty)
                for line in shipment.line_ids
            )

    @api.depends('amount_total', 'state', 'invoice_id.state', 'invoice_id.amount_total', 'invoice_id.amount_residual')
    def _compute_realization(self):
        for shipment in self:
            invoice = shipment.invoice_id
            if invoice.state == 'posted':
                shipment.realized_amount = invoice.amount_total - invoice.amount_residual
                shipment.outstanding_amount = invoice.amount_residual
            else:
                shipment.realized_amount = 0.0
                shipment.outstanding_amount = (
                    shipment.amount_total if shipment.state in ('shipped', 'submitted') else 0.0)

    @api.depends('shipment_date', 'company_id.export_realization_days')
    def _compute_realization_due_date(self):
        for shipment in self:
            shipment.realization_due_date = shipment.shipment_date and (
                shipment.shipment_date + timedelta(days=shipment.company_id.export_realization_days))

    @api.depends('shipment_date', 'export_lc_id.presentation_days', 'export_lc_id.expiry_date')
    def _compute_presentation_deadline(self):
        for shipment in self:
            lc = shipment.export_lc_id
            deadline = shipment.shipment_date and shipment.shipment_date + timedelta(days=lc.presentation_days)
            shipment.presentation_deadline = deadline and min(deadline, lc.expiry_date or deadline)

    @api.depends('line_ids.hs_code', 'export_lc_id.is_rex_declaration')
    def _compute_rex_origin_criterion(self):
        for shipment in self:
            headings = {
                ''.join(char for char in code if char.isdigit())[:4]
                for code in shipment.line_ids.mapped('hs_code') if code
            } if shipment.export_lc_id.is_rex_declaration else ()
            shipment.rex_origin_criterion = ', '.join(f'W {heading}' for heading in sorted(headings) if heading)

    # ------------------------------------------------------------------ constraints
    @api.constrains('commercial_invoice_number', 'company_id')
    def _check_unique_commercial_invoice_number(self):
        for shipment in self:
            if shipment.commercial_invoice_number and self.search_count([
                ('id', '!=', shipment.id),
                ('company_id', '=', shipment.company_id.id),
                ('commercial_invoice_number', '=', shipment.commercial_invoice_number),
            ], limit=1):
                raise ValidationError(_('Commercial Invoice No. %s already exists.', shipment.commercial_invoice_number))

    @api.constrains('shipment_date', 'export_lc_id')
    def _check_latest_shipment_date(self):
        for shipment in self:
            latest_date = shipment.export_lc_id.latest_shipment_date
            if shipment.shipment_date and latest_date and shipment.shipment_date > latest_date:
                raise ValidationError(_(
                    'The shipment date %(date)s is after the latest shipment date %(latest)s of %(lc)s. '
                    'Ask the buyer for an amendment first.',
                    date=shipment.shipment_date, latest=latest_date, lc=shipment.export_lc_id.display_name,
                ))

    def _check_packing_quantities(self):
        """When a packing list exists, it must pack exactly what is invoiced."""
        for shipment in self.filtered('packing_line_ids'):
            packed_qty = {}
            for packing_line in shipment.packing_line_ids:
                line = packing_line.shipment_line_id
                packed_qty[line] = packed_qty.get(line, 0.0) + packing_line.total_qty
            for line in shipment.line_ids:
                if line.uom_id.compare(line.product_qty, packed_qty.get(line, 0.0)):
                    raise UserError(_(
                        '%(product)s: %(packed)s packed but %(invoiced)s invoiced. Correct the packing list first.',
                        product=line.product_id.display_name,
                        packed=packed_qty.get(line, 0.0), invoiced=line.product_qty,
                    ))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft_or_cancelled(self):
        self._ensure_state(('draft', 'cancelled'), _('delete'))

    # ------------------------------------------------------------------ workflow
    def action_confirm(self):
        """Reserve the LC amount, prepare the document checklist and the draft customer invoice."""
        self._ensure_state('draft', _('confirm'))
        self.export_lc_id._ensure_active()
        for shipment in self:
            if not shipment.line_ids:
                raise UserError(_('Add at least one invoice line first.'))
            siblings = shipment.export_lc_id.shipment_ids.filtered(lambda s: s.state not in ('draft', 'cancelled'))
            shipment._check_partial_shipment(siblings)
        self._set_state('confirmed')
        self.export_lc_id._check_shipped_amount()
        self.line_ids._check_ordered_qty()
        self._create_document_checklist()
        for shipment in self:
            shipment._create_customer_invoice()

    def _check_partial_shipment(self, other_shipments):
        """Respect the partial shipment condition (field 43P) of the LC."""
        self.ensure_one()
        lc = self.export_lc_id
        if lc.partial_shipment == 'not_allowed' and other_shipments:
            raise UserError(_('%s does not allow partial shipments.', lc.display_name))
        if lc.partial_shipment == 'per_order':
            split_orders = self.line_ids.order_id & other_shipments.line_ids.order_id
            if split_orders:
                raise UserError(_(
                    '%(orders)s already left with another shipment. %(lc)s allows partial shipments, '
                    'but not within one order. Remove the order here or ask the buyer for an amendment.',
                    orders=', '.join(order.client_order_ref or order.name for order in split_orders),
                    lc=lc.display_name,
                ))

    def action_mark_shipped(self):
        """Goods are on board: fix the shipment date and post the customer invoice."""
        self._ensure_state('confirmed', _('mark as shipped'))
        self._check_packing_quantities()
        for shipment in self:
            if not (shipment.bl_awb_number and shipment.shipment_date):
                raise UserError(_('Enter the B/L, AWB or Truck Receipt No. and the Shipment Date first.'))
            if shipment.export_type == 'direct' and not shipment.exp_number:
                raise UserError(_('Enter the EXP No. first. It is mandatory for direct export.'))
        self._link_deliveries()
        self._set_state('shipped')
        for shipment in self:
            shipment.invoice_id.sudo().write(shipment._prepare_invoice_dates())
        if self.env.user.has_group('account.group_account_invoice'):
            self.action_post_invoice()

    def action_post_invoice(self):
        """Post the customer invoices; done automatically at shipment when the user has accounting rights."""
        self._check_user_group('account.group_account_invoice')
        self.invoice_id.filtered(lambda invoice: invoice.state == 'draft').action_post()

    def action_cancel(self):
        self._ensure_state(('draft', 'confirmed'), _('cancel'))
        self._delete_draft_invoice()
        self._set_state('cancelled')

    def action_reset_to_draft(self):
        self._ensure_state(('confirmed', 'cancelled'), _('reset to draft'))
        self._delete_draft_invoice()
        self._set_state('draft')

    # ------------------------------------------------------------------ customer invoice
    def _create_customer_invoice(self):
        self.ensure_one()
        self.invoice_id = self.env['account.move'].sudo().create(self._prepare_invoice_vals())

    def _prepare_invoice_vals(self):
        """Values from the standard Sales Order invoice, with the quantities and prices of this shipment."""
        self.ensure_one()
        orders = self.line_ids.sale_line_id.order_id
        return {
            **orders[0]._prepare_invoice(),
            'partner_id': self.partner_id.id,
            'ref': self.commercial_invoice_number,
            'currency_id': self.currency_id.id,
            'invoice_origin': ', '.join(orders.mapped('name')),
            'invoice_incoterm_id': self.export_lc_id.incoterm_id.id,
            'invoice_line_ids': [Command.create(line._prepare_invoice_line_vals()) for line in self.line_ids],
            **self._prepare_invoice_dates(),
        }

    def _prepare_invoice_dates(self):
        self.ensure_one()
        invoice_date = self.shipment_date or self.commercial_invoice_date
        usance_days = self.export_lc_id.usance_days if self.export_lc_id.payment_timing != 'sight' else 0
        return {
            'invoice_date': invoice_date,
            'invoice_payment_term_id': False,
            'invoice_date_due': invoice_date + timedelta(days=usance_days),
        }

    def _delete_draft_invoice(self):
        invoices = self.invoice_id.sudo()
        if any(invoice.state == 'posted' for invoice in invoices):
            raise UserError(_('The customer invoice is posted. Reverse it in Accounting first.'))
        invoices.unlink()

    # ------------------------------------------------------------------ documents and stock
    def _create_document_checklist(self):
        """The document list of the LC comes first; without one, use the standard checklist."""
        templates = self.env['export.document.template'].search([
            ('export_type', 'in', self.mapped('export_type')),
        ])
        vals_list = []
        for shipment in self.filtered(lambda s: not s.document_ids):
            requirements = shipment.export_lc_id.document_requirement_ids
            vals_list += [
                {
                    'shipment_id': shipment.id,
                    'sequence': requirement.sequence,
                    'name': requirement.name,
                    'original_count': requirement.original_count,
                    'copy_count': requirement.copy_count,
                    'is_required': requirement.is_required,
                    'clause': requirement.clause,
                }
                for requirement in requirements
            ]
            vals_list += [
                {'shipment_id': shipment.id, **template._prepare_document_vals()}
                for template in templates
                if template.export_type == shipment.export_type and (template.is_always_included or not requirements)
            ]
        self.env['export.document'].create(vals_list)

    def _link_deliveries(self):
        """Take the validated deliveries of the orders, when no other open shipment could own them."""
        for shipment in self.filtered(lambda s: not s.picking_ids):
            orders = shipment.line_ids.sale_line_id.order_id
            other_shipments = self.env['export.shipment.line'].search_count([
                ('order_id', 'in', orders.ids),
                ('shipment_id', '!=', shipment.id),
                ('shipment_id.state', 'in', ('draft', 'confirmed')),
            ], limit=1)
            if not other_shipments:
                orders.sudo().picking_ids.filtered(
                    lambda p: p.state == 'done' and p.picking_type_code == 'outgoing' and not p.export_shipment_id
                ).export_shipment_id = shipment

    def action_generate_packing_list(self):
        """Number the cartons line by line from Pcs per Carton; the last carton takes the rest."""
        self.ensure_one()
        self._ensure_state(('draft', 'confirmed'), _('generate the packing list'))
        packing_vals, next_carton = [], 1
        for line in self.line_ids:
            if line.pcs_per_carton <= 0:
                raise UserError(_('Enter Pcs per Carton for %s first.', line.product_id.display_name))
            full_cartons, rest = divmod(line.product_qty, line.pcs_per_carton)
            for carton_count, qty in ((int(full_cartons), line.pcs_per_carton), (1 if rest else 0, rest)):
                if carton_count:
                    packing_vals.append({
                        'shipment_id': self.id,
                        'shipment_line_id': line.id,
                        'carton_from': next_carton,
                        'carton_to': next_carton + carton_count - 1,
                        'qty_per_carton': qty,
                    })
                    next_carton += carton_count
        self.packing_line_ids.unlink()
        self.env['export.packing.line'].create(packing_vals)

    def action_import_packing_list(self):
        self.ensure_one()
        self._ensure_state(('draft', 'confirmed'), _('import the packing list'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Import Packing List'),
            'res_model': 'export.packing.import',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_shipment_id': self.id},
        }

    def _get_country_group_summary(self):
        """Invoice rows by country group, or [] when the packing list does not cover the whole invoice."""
        self.ensure_one()
        packing_lines = self.packing_line_ids
        if (
            not self.is_invoice_by_country_group
            or not packing_lines
            or not all(packing_lines.mapped('country_group'))
            or float_compare(sum(packing_lines.mapped('total_qty')), self.total_qty, precision_digits=3)
        ):
            return []
        rows = {}
        for packing_line in packing_lines:
            line = packing_line.shipment_line_id
            key = (line.order_id, line.product_id.product_tmpl_id, packing_line.country_group, line.price_unit)
            row = rows.setdefault(key, {
                'order': line.order_id, 'product': line.product_id.product_tmpl_id, 'uom': line.uom_id,
                'country_group': packing_line.country_group, 'hs_code': line.hs_code, 'price_unit': line.price_unit,
                'quantity': 0.0,
            })
            row['quantity'] += packing_line.total_qty
        rows = list(rows.values())
        for row in rows:
            row['amount'] = self.currency_id.round(row['quantity'] * row['price_unit'])
        # Rounding of many small rows must not change the invoice value.
        rows[-1]['amount'] += self.currency_id.round(self.amount_total - sum(row['amount'] for row in rows))
        return rows

    # ------------------------------------------------------------------ navigation
    def action_submit_to_bank(self):
        """Open a new bank submission for the selected shipments."""
        self._ensure_state('shipped', _('submit to the bank'))
        if len(self.export_lc_id) != 1:
            raise UserError(_('Select shipments of one Export LC only.'))
        if self.submission_id:
            raise UserError(_('Some shipments already belong to a bank submission.'))
        submission = self.env['export.bank.submission'].create({
            'export_lc_id': self.export_lc_id.id,
            'shipment_ids': [Command.set(self.ids)],
        })
        return submission._get_records_action(name=_('Bank Submission'))

    def action_view_invoice(self):
        self.ensure_one()
        return self.invoice_id._get_records_action(name=_('Customer Invoice'))

    def action_view_deliveries(self):
        self.ensure_one()
        return self.picking_ids._get_records_action(name=_('Deliveries'))

    def _get_amount_in_words(self):
        self.ensure_one()
        return _('%s Only', self.currency_id.amount_to_text(self.amount_total).title())
