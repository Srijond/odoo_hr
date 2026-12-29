from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .export_config import EXPORT_TYPES


class ExportLc(models.Model):
    """Sales Contract or Export (Master) LC received from the buyer."""

    _name = 'export.lc'
    _description = 'Export LC / Sales Contract'
    _inherit = [
        'mail.thread',
        'mail.activity.mixin',
        'lc.sequence.mixin',
        'lc.company.currency.mixin',
        'lc.state.guard.mixin',
    ]
    _order = 'issue_date desc, id desc'
    _rec_names_search = ['name', 'lc_number', 'contract_number']

    _sequence_code = 'export.lc'
    _manager_group = 'srijon_export_lc.group_export_manager'
    _workflow_fields = frozenset({'state', 'is_btb_over_limit_approved'})
    _locked_terms = frozenset({
        'lc_amount', 'currency_id', 'tolerance_percent', 'issue_date', 'latest_shipment_date', 'expiry_date',
        'btb_limit_percent',
    })

    document_type = fields.Selection(
        [('export_lc', 'Export / Master LC'), ('sales_contract', 'Sales Contract')],
        required=True,
        default='export_lc',
        tracking=True,
    )
    export_type = fields.Selection(EXPORT_TYPES, required=True, default='direct', tracking=True)
    lc_number = fields.Char(string='Export LC No.', copy=False, index='trigram', tracking=True)
    contract_number = fields.Char(string='Sales Contract No.', copy=False, index='trigram', tracking=True)
    partner_id = fields.Many2one('res.partner', string='Buyer', required=True, index=True, tracking=True)
    notify_party_id = fields.Many2one('res.partner', string='Notify Party')
    issuing_bank_id = fields.Many2one('res.partner', string="Buyer's Bank (Issuing)", tracking=True)
    advising_bank_id = fields.Many2one('res.partner', string='Advising Bank')
    lien_bank_id = fields.Many2one(
        'res.partner',
        string='Our Bank (Lien / Negotiating)',
        tracking=True,
        help='Bank that holds the LC in lien, opens the back-to-back LCs and receives the documents.',
    )
    lc_type_id = fields.Many2one('lc.type', string='LC Type', required=True, tracking=True)
    payment_timing = fields.Selection(related='lc_type_id.payment_timing')
    usance_days = fields.Integer(compute='_compute_usance_days', store=True, readonly=False, tracking=True)

    issue_date = fields.Date(tracking=True)
    latest_shipment_date = fields.Date(tracking=True)
    expiry_date = fields.Date(tracking=True)
    lc_amount = fields.Monetary(string='Amount', required=True, currency_field='currency_id', tracking=True)
    lc_amount_company = fields.Monetary(
        string='Amount (Company Currency)',
        compute='_compute_lc_amount_company',
        store=True,
        currency_field='company_currency_id',
    )
    tolerance_percent = fields.Float(string='Tolerance (%)', tracking=True)
    partial_shipment = fields.Selection(
        [
            ('allowed', 'Allowed'),
            ('per_order', 'Allowed, but Not Within One Order'),
            ('not_allowed', 'Not Allowed'),
        ],
        string='Partial Shipment', required=True, default='allowed', tracking=True,
    )
    allow_transshipment = fields.Boolean(default=True, tracking=True)
    incoterm_id = fields.Many2one('account.incoterms', string='Incoterm')
    pol_id = fields.Many2one('lc.port', string='Port of Loading')
    pod_id = fields.Many2one('lc.port', string='Port of Discharge')
    final_destination = fields.Char()
    notes = fields.Text(string='Terms & Conditions')

    # Presentation of documents
    presentation_days = fields.Integer(
        string='Present Documents Within (Days)', default=21, tracking=True,
        help='Days after shipment to present the documents (LC field 48). UCP 600 uses 21 days when the LC is silent.',
    )
    document_requirement_ids = fields.One2many(
        'export.lc.document', 'export_lc_id', string='Required Documents', copy=True)
    transport_issuer = fields.Char(
        string='B/L or AWB Issued By', help='Forwarder or carrier named by the LC. Leave empty when any is accepted.')
    transport_consignee = fields.Char(string='Consignee on B/L or AWB', help='Consignee exactly as the LC asks for it.')
    is_rex_declaration = fields.Boolean(
        string='REX Declaration on Invoice', help='Print the EU GSP origin declaration on the commercial invoice.')
    company_partner_id = fields.Many2one(related='company_id.partner_id')
    bank_account_id = fields.Many2one(
        'res.partner.bank', string='Our Bank Account on Invoice', domain="[('partner_id', '=', company_partner_id)]")

    # Deemed export: references of the garments factory we sell to
    customer_export_lc_number = fields.Char(string="Customer's Export LC No.")
    customer_ud_number = fields.Char(string="Customer's UD No.")

    sale_order_ids = fields.One2many('sale.order', 'export_lc_id', string='Sales Orders')
    order_amount = fields.Monetary(
        string='Ordered', compute='_compute_order_amount', currency_field='currency_id')
    order_count = fields.Integer(compute='_compute_order_amount')

    import_lc_ids = fields.One2many('lc.application', 'export_lc_id', string='Back-to-Back LCs')
    import_lc_count = fields.Integer(compute='_compute_counts')
    btb_limit_percent = fields.Float(
        string='BTB Limit (%)',
        default=lambda self: self.env.company.export_btb_limit_percent,
        tracking=True,
    )
    is_btb_over_limit_approved = fields.Boolean(
        string='BTB Over Limit Approved', copy=False, readonly=True, tracking=True)
    btb_limit_amount = fields.Monetary(
        string='BTB Limit', compute='_compute_btb_amounts', store=True, currency_field='currency_id')
    btb_used_amount = fields.Monetary(
        string='BTB Opened', compute='_compute_btb_amounts', store=True, currency_field='currency_id')
    btb_available_amount = fields.Monetary(
        string='BTB Available', compute='_compute_btb_amounts', store=True, currency_field='currency_id')

    ud_ids = fields.One2many('export.utilization.declaration', 'export_lc_id', string='Utilization Declarations')
    amendment_ids = fields.One2many('export.lc.amendment', 'lc_id', string='Amendments')
    shipment_ids = fields.One2many('export.shipment', 'export_lc_id', string='Shipments')
    shipment_count = fields.Integer(compute='_compute_counts')
    submission_ids = fields.One2many('export.bank.submission', 'export_lc_id', string='Bank Submissions')
    submission_count = fields.Integer(compute='_compute_counts')

    shipped_amount = fields.Monetary(
        string='Shipped', compute='_compute_shipment_amounts', store=True, currency_field='currency_id')
    remaining_amount = fields.Monetary(
        string='To Ship', compute='_compute_shipment_amounts', store=True, currency_field='currency_id')
    realized_amount = fields.Monetary(
        string='Realized', compute='_compute_shipment_amounts', store=True, currency_field='currency_id')
    outstanding_amount = fields.Monetary(
        string='Outstanding', compute='_compute_shipment_amounts', store=True, currency_field='currency_id')

    state = fields.Selection(
        [('draft', 'Draft'), ('opened', 'Active'), ('closed', 'Closed'), ('cancelled', 'Cancelled')],
        string='Status', default='draft', required=True, copy=False, index=True, tracking=True,
    )

    # ------------------------------------------------------------------ compute
    @api.depends('name', 'lc_number', 'contract_number', 'document_type')
    def _compute_display_name(self):
        for lc in self:
            number = lc.contract_number if lc.document_type == 'sales_contract' else lc.lc_number
            lc.display_name = number or lc.name

    @api.depends('lc_type_id')
    def _compute_usance_days(self):
        for lc in self:
            lc.usance_days = lc.lc_type_id.default_usance_days

    @api.depends('lc_amount', 'currency_id', 'company_id', 'issue_date')
    def _compute_lc_amount_company(self):
        for lc in self:
            lc.lc_amount_company = lc._convert_to_company_currency(lc.lc_amount, date=lc.issue_date)

    @api.depends('sale_order_ids.amount_total', 'sale_order_ids.state')
    def _compute_order_amount(self):
        for lc in self:
            orders = lc.sale_order_ids.filtered(lambda order: order.state != 'cancel')
            lc.order_count = len(orders)
            lc.order_amount = sum(orders.mapped('amount_total'))

    @api.depends('import_lc_ids', 'shipment_ids', 'submission_ids')
    def _compute_counts(self):
        for lc in self:
            lc.import_lc_count = len(lc.import_lc_ids)
            lc.shipment_count = len(lc.shipment_ids)
            lc.submission_count = len(lc.submission_ids)

    @api.depends(
        'lc_amount', 'btb_limit_percent', 'currency_id', 'issue_date',
        'import_lc_ids.lc_amount', 'import_lc_ids.currency_id', 'import_lc_ids.state',
        'import_lc_ids.shipped_amount', 'import_lc_ids.issue_date',
    )
    def _compute_btb_amounts(self):
        for lc in self:
            lc.btb_limit_amount = lc.lc_amount * lc.btb_limit_percent / 100
            lc.btb_used_amount = sum(import_lc._get_btb_amount(lc.currency_id) for import_lc in lc.import_lc_ids)
            lc.btb_available_amount = lc.btb_limit_amount - lc.btb_used_amount

    @api.depends(
        'lc_amount', 'shipment_ids.state', 'shipment_ids.amount_total',
        'shipment_ids.realized_amount', 'shipment_ids.outstanding_amount',
    )
    def _compute_shipment_amounts(self):
        for lc in self:
            shipments = lc.shipment_ids.filtered(lambda shipment: shipment.state not in ('draft', 'cancelled'))
            lc.shipped_amount = sum(shipments.mapped('amount_total'))
            lc.remaining_amount = max(lc.lc_amount - lc.shipped_amount, 0.0)
            lc.realized_amount = sum(shipments.mapped('realized_amount'))
            lc.outstanding_amount = sum(shipments.mapped('outstanding_amount'))

    # ------------------------------------------------------------------ constraints
    @api.constrains('lc_amount', 'tolerance_percent', 'btb_limit_percent')
    def _check_amounts(self):
        for lc in self:
            if lc.lc_amount <= 0:
                raise ValidationError(_('The LC amount must be greater than zero.'))
            if not 0 <= lc.tolerance_percent <= 25:
                raise ValidationError(_('The tolerance must be between 0 and 25%.'))
            if not 0 <= lc.btb_limit_percent <= 100:
                raise ValidationError(_('The BTB limit must be between 0 and 100%.'))
        self._check_shipped_amount()
        self._check_btb_limit()

    @api.constrains('presentation_days')
    def _check_presentation_days(self):
        for lc in self:
            if lc.presentation_days <= 0:
                raise ValidationError(_('Enter the number of days to present the documents, e.g. 21.'))

    @api.constrains('issue_date', 'latest_shipment_date', 'expiry_date')
    def _check_dates(self):
        for lc in self:
            dates = [date for date in (lc.issue_date, lc.latest_shipment_date, lc.expiry_date) if date]
            if dates != sorted(dates):
                raise ValidationError(_('The dates must follow this order: issue, latest shipment, expiry.'))

    @api.constrains('lc_number', 'contract_number', 'company_id')
    def _check_unique_number(self):
        for lc in self:
            for field_name in ('lc_number', 'contract_number'):
                if lc[field_name] and self.search_count([
                    ('id', '!=', lc.id),
                    ('company_id', '=', lc.company_id.id),
                    ('partner_id', '=', lc.partner_id.id),
                    (field_name, '=', lc[field_name]),
                ], limit=1):
                    raise ValidationError(_('"%s" already exists for this buyer.', lc[field_name]))

    def _check_shipped_amount(self):
        """Shipments may exceed the LC amount only within its tolerance."""
        for lc in self:
            limit = lc.lc_amount * (1 + lc.tolerance_percent / 100)
            if lc.currency_id.compare_amounts(lc.shipped_amount, limit) > 0:
                raise ValidationError(_(
                    '%(lc)s: shipped value %(shipped)s exceeds the LC limit %(limit)s (tolerance included).',
                    lc=lc.display_name,
                    shipped=lc.currency_id.format(lc.shipped_amount),
                    limit=lc.currency_id.format(limit),
                ))

    def _check_btb_limit(self):
        """Back-to-back LCs must stay within the limit unless a manager approved the excess."""
        for lc in self:
            if (
                not lc.is_btb_over_limit_approved
                and lc.currency_id.compare_amounts(lc.btb_used_amount, lc.btb_limit_amount) > 0
            ):
                raise ValidationError(_(
                    '%(lc)s: back-to-back LCs of %(used)s exceed the limit of %(limit)s (%(percent)s%%). '
                    'A manager can approve the excess on the Export LC.',
                    lc=lc.display_name,
                    used=lc.currency_id.format(lc.btb_used_amount),
                    limit=lc.currency_id.format(lc.btb_limit_amount),
                    percent=lc.btb_limit_percent,
                ))

    def _ensure_active(self):
        for lc in self:
            if lc.state != 'opened':
                raise UserError(_('%s must be active for this step.', lc.display_name))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft_or_cancelled(self):
        self._ensure_state(('draft', 'cancelled'), _('delete'))

    # ------------------------------------------------------------------ workflow
    def action_activate(self):
        self._check_user_group()
        self._ensure_state('draft', _('activate'))
        for lc in self:
            if lc.document_type == 'export_lc' and not lc.lc_number:
                raise UserError(_('Enter the Export LC No. first.'))
            if lc.document_type == 'sales_contract' and not lc.contract_number:
                raise UserError(_('Enter the Sales Contract No. first.'))
            if not (lc.issue_date and lc.latest_shipment_date and lc.expiry_date):
                raise UserError(_('Enter the issue, latest shipment and expiry dates first.'))
        self._set_state('opened')

    def action_convert_to_lc(self):
        """The buyer replaced the Sales Contract with an LC; orders, BTB LCs and shipments stay linked."""
        self.ensure_one()
        self._ensure_active()
        if not self.lc_number:
            raise UserError(_('Enter the Export LC No. that replaces this Sales Contract first.'))
        self.document_type = 'export_lc'

    def action_approve_btb_over_limit(self):
        self._check_user_group()
        self._write_workflow({'is_btb_over_limit_approved': True})

    def action_close(self):
        self._check_user_group()
        self._ensure_state('opened', _('close'))
        self._set_state('closed')

    def action_reopen(self):
        self._check_user_group()
        self._ensure_state('closed', _('reopen'))
        self._set_state('opened')

    def action_cancel(self):
        self._check_user_group()
        self._ensure_state(('draft', 'opened'), _('cancel'))
        for lc in self:
            if lc._has_active_transactions():
                raise UserError(_('Cancel the shipments and back-to-back LCs of %s first.', lc.display_name))
        self._set_state('cancelled')

    def action_reset_to_draft(self):
        self._ensure_state('cancelled', _('reset to draft'))
        self._set_state('draft')

    def _has_active_transactions(self):
        self.ensure_one()
        return any(shipment.state != 'cancelled' for shipment in self.shipment_ids) or any(
            import_lc.state != 'cancelled' for import_lc in self.import_lc_ids)

    def action_create_shipment(self):
        """Create a draft shipment with everything that is ordered and not shipped yet."""
        self.ensure_one()
        self._ensure_active()
        if self.partial_shipment == 'not_allowed' and self.shipment_ids.filtered(lambda s: s.state != 'cancelled'):
            raise UserError(_('%s does not allow partial shipments.', self.display_name))
        order_lines = self.sale_order_ids.filtered(lambda order: order.state == 'sale').order_line.filtered(
            lambda line: not line.display_type and not line.is_downpayment)
        if not order_lines:
            raise UserError(_('Link at least one confirmed Sales Order to %s first.', self.display_name))
        shipped_qty = self.env['export.shipment.line']._get_shipped_qty(order_lines)
        if self.partial_shipment == 'per_order':
            shipped_orders = self.env['sale.order.line'].union(shipped_qty).order_id
            order_lines = order_lines.filtered(lambda line: line.order_id not in shipped_orders)
            if not order_lines:
                raise UserError(_(
                    'Every order of %s already has a shipment, and the LC does not allow to split an order.',
                    self.display_name))
        shipment = self.env['export.shipment'].create({
            'export_lc_id': self.id,
            'line_ids': [
                Command.create({
                    'sale_line_id': line.id,
                    'product_qty': line.product_uom_qty - shipped_qty.get(line, 0.0),
                })
                for line in order_lines
                if line.product_uom_id.compare(line.product_uom_qty, shipped_qty.get(line, 0.0)) > 0
            ],
        })
        return shipment._get_records_action(name=_('Export Shipment'))

    def action_load_standard_documents(self):
        """Start the document list of the LC from the standard checklist."""
        self.ensure_one()
        templates = self.env['export.document.template'].search([('export_type', '=', self.export_type)])
        self.document_requirement_ids = [
            Command.create(template._prepare_document_vals())
            for template in templates if not template.is_always_included
        ]

    def action_import_lc_file(self):
        self.ensure_one()
        self._ensure_state('draft', _('fill from the LC file'))
        return {
            **self._open_new_form(_('Fill from LC File'), 'export.lc.import', {'default_export_lc_id': self.id}),
            'target': 'new',
        }

    def action_create_amendment(self):
        self.ensure_one()
        self._ensure_active()
        return self._open_new_form(_('New Amendment'), 'export.lc.amendment', {'default_lc_id': self.id})

    def action_create_utilization_declaration(self):
        self.ensure_one()
        self._ensure_active()
        return self._open_new_form(
            _('New Utilization Declaration'), 'export.utilization.declaration', {'default_export_lc_id': self.id})

    # ------------------------------------------------------------------ navigation
    def _open_new_form(self, name, model, context):
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': model,
            'view_mode': 'form',
            'context': context,
        }

    def _open_related(self, name, model, extra_context=None):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': model,
            'view_mode': 'list,form',
            'domain': [('export_lc_id', '=', self.id)],
            'context': {'default_export_lc_id': self.id, **(extra_context or {})},
        }

    def action_view_sale_orders(self):
        return self._open_related(_('Sales Orders'), 'sale.order', {
            'default_partner_id': self.partner_id.id,
        })

    def action_view_import_lcs(self):
        return self._open_related(_('Back-to-Back LCs'), 'lc.application', {
            'default_issuing_bank_id': self.lien_bank_id.id,
            'default_currency_id': self.currency_id.id,
        })

    def action_view_shipments(self):
        return self._open_related(_('Export Shipments'), 'export.shipment', {'create': False})

    def action_view_submissions(self):
        return self._open_related(_('Bank Submissions'), 'export.bank.submission')
