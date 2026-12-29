from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class LcCustomsClearance(models.Model):
    """Bangladesh Customs Clearance and Bill of Entry (B/E) Assessment."""

    _name = 'lc.customs.clearance'
    _description = 'Customs Clearance & Bill of Entry'
    _inherit = [
        'mail.thread',
        'mail.activity.mixin',
        'lc.sequence.mixin',
        'lc.state.guard.mixin',
    ]
    _order = 'be_date desc, id desc'

    _sequence_code = 'lc.customs'
    _workflow_fields = frozenset({'state', 'vat_ait_move_id', 'duty_move_id', 'duty_posted_amount'})

    shipment_id = fields.Many2one(
        'lc.shipment',
        string='Shipment',
        required=True,
        index=True,
        tracking=True,
        ondelete='restrict',
    )
    lc_id = fields.Many2one(
        'lc.application',
        string='Letter of Credit',
        related='shipment_id.lc_id',
        store=True,
        readonly=True,
        index=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        related='shipment_id.company_id',
        store=True,
        readonly=True,
    )
    cnf_agent_id = fields.Many2one(
        'res.partner',
        string='C&F Agent',
        required=True,
        tracking=True,
    )
    customs_house_id = fields.Many2one(
        'lc.port',
        string='Customs House / Port',
        related='shipment_id.pod_id',
        readonly=True,
    )
    transport_mode = fields.Selection(
        [
            ('sea', 'By Sea'),
            ('air', 'By Air'),
            ('land', 'By Road'),
        ],
        string='Transport Mode',
        compute='_compute_transport_mode',
        store=True,
        readonly=False,
        tracking=True,
        help='Mode of arrival for this shipment (By Sea, By Air, or By Road).',
    )

    # Manifest and Bill of Entry Info
    igm_number = fields.Char(string='IGM Number', tracking=True)
    igm_date = fields.Date(string='IGM Date', tracking=True)
    igm_item_no = fields.Char(string='Line / Item No')

    be_number = fields.Char(
        string='Bill of Entry (B/E) No.',
        required=True,
        index='trigram',
        tracking=True,
    )
    be_date = fields.Date(
        string='Bill of Entry Date',
        required=True,
        default=fields.Date.context_today,
        tracking=True,
    )

    # Assessment & Financials
    currency_id = fields.Many2one(
        'res.currency',
        string='Duty Currency',
        default=lambda self: self.env.company.currency_id,
        required=True,
    )
    assessable_value_bdt = fields.Monetary(
        string='Assessable Value (BDT)',
        currency_field='currency_id',
        tracking=True,
        help='Total customs assessment value in BDT.',
    )

    @api.onchange('shipment_id')
    def _onchange_shipment_id_assessable_value(self):
        for rec in self:
            if rec.shipment_id:
                if not rec.customs_house_id and rec.shipment_id.pod_id:
                    rec.customs_house_id = rec.shipment_id.pod_id
                if not rec.assessable_value_bdt:
                    rec.assessable_value_bdt = rec.shipment_id.amount_total_company

    duty_line_ids = fields.One2many(
        'lc.customs.duty.line',
        'clearance_id',
        string='Duty & Tax Breakdown',
        copy=True,
    )
    total_duty_amount = fields.Monetary(
        string='Total Duty & Taxes',
        compute='_compute_total_duty',
        store=True,
        currency_field='currency_id',
        tracking=True,
    )
    non_recoverable_duty_amount = fields.Monetary(
        string='Non-Recoverable Duty (Cost)',
        compute='_compute_total_duty',
        store=True,
        currency_field='currency_id',
        help='CD, RD, SD and other non-recoverable duties added to Inventory Landed Cost.',
    )
    recoverable_vat_amount = fields.Monetary(
        string='Recoverable VAT / AT (Asset)',
        compute='_compute_total_duty',
        store=True,
        currency_field='currency_id',
        help='Input VAT / Advance Tax posted to VAT Receivable (excluded from inventory cost).',
    )
    recoverable_ait_amount = fields.Monetary(
        string='Recoverable AIT (Asset)',
        compute='_compute_total_duty',
        store=True,
        currency_field='currency_id',
        help='Advance Income Tax posted to AIT Receivable (excluded from inventory cost).',
    )
    bank_journal_id = fields.Many2one(
        'account.journal',
        string='Duty Payment Bank Journal',
        domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', company_id)]",
    )
    vat_ait_move_id = fields.Many2one(
        'account.move',
        string='VAT & AIT Journal Entry',
        readonly=True,
        copy=False,
    )

    is_duty_billed_by_agent = fields.Boolean(
        string='Duty Billed by C&F Agent',
        tracking=True,
        help='The C&F agent paid the duty and charges it on a vendor bill, so no duty payment is posted from here.',
    )
    duty_move_id = fields.Many2one(
        'account.move',
        string='Customs Duty Journal Entry',
        readonly=True,
        copy=False,
    )
    duty_posted_amount = fields.Monetary(
        string='Duty Posted to Clearing',
        currency_field='currency_id',
        readonly=True,
        copy=False,
    )
    is_payment_entry_pending = fields.Boolean(compute='_compute_is_payment_entry_pending')

    # Payment & Release Milestones
    duty_payment_ref = fields.Char(string='Challan / Payment Ref', tracking=True)
    duty_payment_date = fields.Date(string='Duty Payment Date', tracking=True)
    release_order_number = fields.Char(string='Release Order (RO) No', tracking=True)
    release_date = fields.Date(string='Customs Release Date', tracking=True)
    delivery_date = fields.Date(string='Port Out / Delivery Date', tracking=True)

    notes = fields.Text(string='Customs Assessment Remarks')

    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('be_submitted', 'B/E Submitted'),
            ('assessed', 'Assessed'),
            ('duty_paid', 'Duty Paid'),
            ('released', 'Customs Released'),
            ('delivered', 'Delivered to Warehouse'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='draft',
        required=True,
        copy=False,
        tracking=True,
    )

    @api.depends('shipment_id.transport_mode')
    def _compute_transport_mode(self):
        for rec in self:
            if rec.shipment_id and rec.shipment_id.transport_mode:
                rec.transport_mode = rec.shipment_id.transport_mode
            elif not rec.transport_mode:
                rec.transport_mode = 'sea'

    @api.depends('duty_line_ids.amount', 'duty_line_ids.is_recoverable', 'duty_line_ids.duty_type')
    def _compute_total_duty(self):
        for rec in self:
            lines = rec.duty_line_ids
            rec.total_duty_amount = sum(lines.mapped('amount'))
            rec.non_recoverable_duty_amount = sum(lines.filtered(lambda l: not l.is_recoverable).mapped('amount'))
            rec.recoverable_ait_amount = sum(
                lines.filtered(lambda l: l.is_recoverable and l.duty_type == 'ait').mapped('amount')
            )
            rec.recoverable_vat_amount = sum(
                lines.filtered(lambda l: l.is_recoverable and l.duty_type != 'ait').mapped('amount')
            )

    @api.constrains('shipment_id')
    def _check_shipment_single_clearance(self):
        for rec in self:
            if rec.shipment_id and rec.state != 'cancelled':
                duplicate = self.search_count([
                    ('id', '!=', rec.id),
                    ('shipment_id', '=', rec.shipment_id.id),
                    ('state', '!=', 'cancelled'),
                ])
                if duplicate:
                    raise ValidationError(
                        _('A customs clearance record already exists for shipment %s.') % rec.shipment_id.display_name
                    )

    def action_submit_be(self):
        self._ensure_state('draft', _('submit Bill of Entry'))
        for rec in self:
            if not rec.be_number or not rec.be_date:
                raise UserError(_('Please specify both B/E Number and B/E Date.'))
        self._set_state('be_submitted')

    def action_mark_assessed(self):
        self._ensure_state(('draft', 'be_submitted'), _('mark assessed'))
        for rec in self:
            if not rec.duty_line_ids and not rec.total_duty_amount:
                # Add default duty categories if empty for convenience
                default_duties = [
                    ('cd', 'Customs Duty (CD)'),
                    ('rd', 'Regulatory Duty (RD)'),
                    ('sd', 'Supplementary Duty (SD)'),
                    ('vat', 'Value Added Tax (VAT)'),
                    ('ait', 'Advance Income Tax (AIT)'),
                    ('at', 'Advance Tax (AT)'),
                ]
                rec.write({
                    'duty_line_ids': [
                        Command.create({
                            'duty_type': dtype,
                            'name': dname,
                            'amount': 0.0,
                            'is_recoverable': dtype in ('vat', 'ait', 'at'),
                        })
                        for dtype, dname in default_duties
                    ]
                })
        self._set_state('assessed')

    def action_mark_duty_paid(self):
        self._ensure_state('assessed', _('mark duty paid'))
        for rec in self:
            if not rec.duty_payment_ref:
                raise UserError(_('Please record the Duty Payment Challan / Reference.'))
            if not rec.duty_payment_date:
                rec.duty_payment_date = fields.Date.context_today(rec)
        self._set_state('duty_paid')

    def action_release(self):
        self._ensure_state('duty_paid', _('mark released'))
        for rec in self:
            vals = {}
            if not rec.release_date:
                vals['release_date'] = fields.Date.context_today(rec)
            rec._set_state('released', **vals)
            # Notify / progress shipment
            if rec.shipment_id.state in ('arrived', 'in_transit'):
                rec.shipment_id._set_state('cleared')

    def action_deliver(self):
        self._ensure_state('released', _('mark delivered'))
        for rec in self:
            vals = {}
            if not rec.delivery_date:
                vals['delivery_date'] = fields.Date.context_today(rec)
            rec._set_state('delivered', **vals)

    def action_cancel(self):
        self._ensure_state(('draft', 'be_submitted', 'assessed'), _('cancel'))
        self._set_state('cancelled')

    def action_reset_draft(self):
        self._ensure_state('cancelled', _('reset to draft'))
        self._set_state('draft')

    def _get_duty_payment_components(self):
        """Amounts paid at customs that still need a journal entry: [(kind, account field, label, amount)]."""
        self.ensure_one()
        components = []
        if self.vat_ait_move_id.state != 'posted':
            components += [
                ('vat', 'lc_vat_receivable_account_id', _('Import Input VAT'), self.recoverable_vat_amount),
                ('ait', 'lc_ait_receivable_account_id', _('Import Advance Income Tax / AIT'), self.recoverable_ait_amount),
            ]
        if self.duty_move_id.state != 'posted' and not self.is_duty_billed_by_agent:
            duty = self.non_recoverable_duty_amount - self.shipment_id._get_billed_duty_amount()
            components.append(('duty', 'lc_clearing_account_id', _('Customs Duty'), duty))
        return [component for component in components if self.currency_id.compare_amounts(component[3], 0.0) > 0]

    @api.depends(
        'state', 'recoverable_vat_amount', 'recoverable_ait_amount', 'non_recoverable_duty_amount',
        'is_duty_billed_by_agent', 'vat_ait_move_id.state', 'duty_move_id.state',
        'shipment_id.vendor_bill_ids.state',
    )
    def _compute_is_payment_entry_pending(self):
        for rec in self:
            rec.is_payment_entry_pending = (
                rec.state not in ('draft', 'cancelled') and bool(rec._get_duty_payment_components())
            )

    def action_post_vat_ait_entry(self):
        """Post the customs payment: VAT and AIT as assets, non-recoverable duty to the landed cost clearing account."""
        self._check_user_group('account.group_account_invoice')
        self.ensure_one()
        components = self._get_duty_payment_components()
        if not components:
            raise UserError(_('The duty, VAT and AIT of this Customs Clearance are already posted, or there is nothing to post.'))

        company = self.company_id or self.env.company
        for __, account_field, label, __ in components:
            if not company[account_field]:
                raise UserError(
                    _('Please configure the account for "%s" in Import & LC Settings (or click Auto-Setup LC Accounts).') % label
                )
        bank_journal = self.bank_journal_id or self.env['account.journal'].search(
            [('company_id', '=', company.id), ('type', '=', 'bank')], limit=1
        )
        if not bank_journal.default_account_id:
            raise UserError(_('Please select a Duty Payment Bank Journal with a default account.'))

        be_ref = self.be_number or self.name
        round_amount = self.currency_id.round
        line_vals = [
            Command.create({
                'name': f'{label} (B/E {be_ref})',
                'account_id': company[account_field].id,
                'debit': round_amount(amount),
            })
            for __, account_field, label, amount in components
        ]
        line_vals.append(Command.create({
            'name': _('Customs Payment (Challan %s)') % (self.duty_payment_ref or be_ref),
            'account_id': bank_journal.default_account_id.id,
            'credit': sum(round_amount(component[3]) for component in components),
        }))
        move = self.env['account.move'].create({
            'move_type': 'entry',
            'date': self.duty_payment_date or self.be_date or fields.Date.context_today(self),
            'journal_id': (company.lc_default_journal_id or bank_journal).id,
            'ref': _('Customs Duty, VAT & AIT - B/E %s') % be_ref,
            'lc_id': self.lc_id.id,
            'lc_shipment_id': self.shipment_id.id,
            'import_cost_type': 'duty',
            'line_ids': line_vals,
        })
        move.action_post()

        amounts = {kind: amount for kind, __, __, amount in components}
        if 'vat' in amounts or 'ait' in amounts:
            self._write_workflow({'vat_ait_move_id': move.id})
        if 'duty' in amounts:
            self._write_workflow({'duty_move_id': move.id, 'duty_posted_amount': round_amount(amounts['duty'])})
        self.message_post(
            body=_('Posted Customs Payment %(entry)s (Duty: %(duty)s, VAT: %(vat)s, AIT: %(ait)s).')
            % {
                'entry': move.name,
                'duty': amounts.get('duty', 0.0),
                'vat': amounts.get('vat', 0.0),
                'ait': amounts.get('ait', 0.0),
            }
        )
        return True


class LcCustomsDutyLine(models.Model):
    """Line items for Customs duty, taxes and surcharges."""

    _name = 'lc.customs.duty.line'
    _description = 'Customs Duty & Tax Line'
    _order = 'sequence, id'

    clearance_id = fields.Many2one(
        'lc.customs.clearance',
        string='Customs Clearance',
        required=True,
        ondelete='cascade',
        index=True,
    )
    sequence = fields.Integer(default=10)
    duty_type = fields.Selection(
        [
            ('cd', 'Customs Duty (CD)'),
            ('rd', 'Regulatory Duty (RD)'),
            ('sd', 'Supplementary Duty (SD)'),
            ('vat', 'VAT'),
            ('ait', 'Advance Income Tax (AIT)'),
            ('at', 'Advance Tax (AT)'),
            ('dfat', 'DFAT / Surcharge'),
            ('fine', 'Customs Fine / Penalty'),
            ('other', 'Other Port / Customs Charge'),
        ],
        string='Duty / Tax Type',
        required=True,
        default='cd',
    )
    name = fields.Char(string='Description', required=True)
    rate_percent = fields.Float(string='Rate (%)')
    amount = fields.Monetary(
        string='Assessed Amount',
        required=True,
        currency_field='currency_id',
    )
    currency_id = fields.Many2one(
        'res.currency',
        related='clearance_id.currency_id',
        readonly=True,
    )
    is_recoverable = fields.Boolean(
        string='Recoverable VAT/AIT',
        help='Check if this tax component can be adjusted in VAT returns (e.g., Input VAT, AIT).',
    )

    @api.onchange('duty_type')
    def _onchange_duty_type(self):
        for line in self:
            if line.duty_type and not line.name:
                type_labels = dict(line._fields['duty_type'].selection)
                line.name = type_labels.get(line.duty_type)
            if line.duty_type in ('vat', 'ait', 'at'):
                line.is_recoverable = True
