from datetime import timedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class ExportBankSubmission(models.Model):
    """Export documents presented to the bank, from collection (FDBC) or purchase (FDBP) to realization."""

    _name = 'export.bank.submission'
    _description = 'Export Bank Submission'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'lc.sequence.mixin', 'lc.state.guard.mixin']
    _order = 'submission_date desc, id desc'
    _rec_names_search = ['name', 'bank_reference']

    _sequence_code = 'export.bank.submission'
    _manager_group = 'srijon_export_lc.group_export_manager'
    _workflow_fields = frozenset({
        'state',
        'purchase_move_id',
        'review_state',
        'prepared_by_id',
        'prepared_date',
        'checked_by_id',
        'checked_date',
    })

    export_lc_id = fields.Many2one(
        'export.lc', string='Export LC', required=True, ondelete='restrict', index=True, tracking=True)
    company_id = fields.Many2one(related='export_lc_id.company_id', store=True, index=True)
    company_currency_id = fields.Many2one(string='Company Currency', related='company_id.currency_id')
    currency_id = fields.Many2one(related='export_lc_id.currency_id', store=True)
    partner_id = fields.Many2one(related='export_lc_id.partner_id', store=True)
    bank_id = fields.Many2one(
        'res.partner', string='Bank', compute='_compute_bank_id', precompute=True, store=True, readonly=False,
        tracking=True,
    )
    submission_date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    bank_reference = fields.Char(string='FDBC / FDBP No.', copy=False, index='trigram', tracking=True)
    shipment_ids = fields.One2many(
        'export.shipment', 'submission_id', string='Shipments',
        domain="[('export_lc_id', '=', export_lc_id), ('state', '=', 'shipped')]",
    )
    amount_total = fields.Monetary(string='Document Value', compute='_compute_amounts', store=True)
    realized_amount = fields.Monetary(string='Realized', compute='_compute_amounts', store=True)
    outstanding_amount = fields.Monetary(string='Outstanding', compute='_compute_amounts', store=True)

    acceptance_date = fields.Date(tracking=True, copy=False)
    maturity_date = fields.Date(
        compute='_compute_maturity_date', store=True, readonly=False, tracking=True,
        help='Sight: submission date. Usance: acceptance (or submission) date plus usance days.',
    )
    realization_due_date = fields.Date(compute='_compute_realization_due_date', store=True)
    presentation_deadline = fields.Date(
        string='Present Documents By', compute='_compute_presentation_deadline', store=True)
    discrepancy_count = fields.Integer(compute='_compute_discrepancy_count')
    is_discrepancy_accepted = fields.Boolean(
        string='Submit with Discrepancies', copy=False, tracking=True,
        help='Tick when the buyer or the bank agreed to accept the documents as they are.',
    )
    discrepancy_note = fields.Text(tracking=True)

    # Maker–Checker (double check) for sensitive buyers
    require_double_check = fields.Boolean(
        string='Double Check Required',
        related='partner_id.export_require_double_check',
        store=True,
    )
    review_state = fields.Selection(
        [
            ('draft', 'Not Sent'),
            ('pending', 'Waiting for Check'),
            ('approved', 'Approved'),
        ],
        string='Review Status',
        default='draft',
        required=True,
        copy=False,
        readonly=True,
        tracking=True,
    )
    prepared_by_id = fields.Many2one('res.users', string='Prepared By (Maker)', readonly=True, copy=False, tracking=True)
    prepared_date = fields.Datetime(string='Sent for Check On', readonly=True, copy=False)
    checked_by_id = fields.Many2one('res.users', string='Checked By (Checker)', readonly=True, copy=False, tracking=True)
    checked_date = fields.Datetime(string='Checked On', readonly=True, copy=False)

    # Bill purchase (FDBP): the bank advances money against the documents
    purchase_date = fields.Date(copy=False, tracking=True)
    purchase_amount = fields.Monetary(string='Purchased Amount', copy=False, tracking=True)
    purchase_rate = fields.Float(string='Purchase Rate', digits=(12, 6), copy=False)
    purchase_charge = fields.Monetary(
        string='Interest & Charges Deducted', currency_field='company_currency_id', copy=False)
    purchase_journal_id = fields.Many2one(
        'account.journal', string='Credited To', copy=False,
        domain="[('type', '=', 'bank'), ('company_id', '=', company_id)]",
    )
    purchase_move_id = fields.Many2one('account.move', string='Bill Purchase Entry', readonly=True, copy=False)
    purchase_outstanding_amount = fields.Monetary(
        string='Purchase to Repay', compute='_compute_purchase_outstanding_amount')

    realization_ids = fields.One2many('export.proceeds.realization', 'submission_id', string='Realizations')
    realization_count = fields.Integer(compute='_compute_realization_count')

    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('submitted', 'Submitted'),
            ('accepted', 'Accepted'),
            ('partially_realized', 'Partially Realized'),
            ('realized', 'Realized'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status', default='draft', required=True, copy=False, index=True, tracking=True,
    )

    # ------------------------------------------------------------------ compute
    @api.depends('name', 'bank_reference')
    def _compute_display_name(self):
        for submission in self:
            submission.display_name = submission.bank_reference or submission.name

    @api.depends('export_lc_id')
    def _compute_bank_id(self):
        for submission in self:
            submission.bank_id = submission.export_lc_id.lien_bank_id

    @api.depends('shipment_ids.amount_total', 'shipment_ids.realized_amount', 'shipment_ids.outstanding_amount')
    def _compute_amounts(self):
        for submission in self:
            submission.amount_total = sum(submission.shipment_ids.mapped('amount_total'))
            submission.realized_amount = sum(submission.shipment_ids.mapped('realized_amount'))
            submission.outstanding_amount = sum(submission.shipment_ids.mapped('outstanding_amount'))

    @api.depends('submission_date', 'acceptance_date', 'export_lc_id.usance_days', 'export_lc_id.lc_type_id')
    def _compute_maturity_date(self):
        for submission in self:
            start_date = submission.acceptance_date or submission.submission_date
            if submission.export_lc_id.payment_timing == 'sight' or not start_date:
                submission.maturity_date = submission.submission_date
            else:
                submission.maturity_date = start_date + timedelta(days=submission.export_lc_id.usance_days)

    @api.depends('shipment_ids.realization_due_date')
    def _compute_realization_due_date(self):
        for submission in self:
            submission.realization_due_date = min(
                (date for date in submission.shipment_ids.mapped('realization_due_date') if date), default=False)

    @api.depends('shipment_ids.presentation_deadline')
    def _compute_presentation_deadline(self):
        for submission in self:
            submission.presentation_deadline = min(
                (date for date in submission.shipment_ids.mapped('presentation_deadline') if date), default=False)

    @api.depends('shipment_ids.discrepancy_count', 'submission_date')
    def _compute_discrepancy_count(self):
        for submission in self:
            submission.discrepancy_count = sum(submission.shipment_ids.mapped('discrepancy_count'))

    @api.depends('purchase_move_id.state', 'purchase_amount', 'realization_ids.state')
    def _compute_purchase_outstanding_amount(self):
        for submission in self:
            repaid = sum(
                submission.realization_ids.filtered(lambda r: r.state == 'posted').line_ids.filtered(
                    lambda line: line.kind == 'bill_purchase').mapped('amount_currency'))
            purchased = submission.purchase_amount if submission.purchase_move_id.state == 'posted' else 0.0
            submission.purchase_outstanding_amount = purchased - repaid

    @api.depends('realization_ids')
    def _compute_realization_count(self):
        for submission in self:
            submission.realization_count = len(submission.realization_ids)

    # ------------------------------------------------------------------ constraints
    @api.constrains('shipment_ids', 'export_lc_id')
    def _check_shipments_lc(self):
        for submission in self:
            if submission.shipment_ids.export_lc_id - submission.export_lc_id:
                raise ValidationError(_('A bank submission can only hold shipments of its own Export LC.'))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft_or_cancelled(self):
        self._ensure_state(('draft', 'cancelled'), _('delete'))

    # ------------------------------------------------------------------ workflow
    def action_send_for_check(self):
        """Send a draft bank submission to a second user for double-checking."""
        self._ensure_state('draft', _('send for check'))
        now = fields.Datetime.now()
        for submission in self:
            if not submission.shipment_ids:
                raise UserError(_('Add at least one shipment before sending for check.'))
            if submission.review_state != 'draft':
                raise UserError(_('%s is already sent for check or approved.', submission.display_name))
            submission._write_workflow({
                'review_state': 'pending',
                'prepared_by_id': self.env.user.id,
                'prepared_date': now,
                'checked_by_id': False,
                'checked_date': False,
            })
            submission.message_post(body=_('Sent for double check by %s.', self.env.user.name))

    def action_approve_check(self):
        """Approve a double-check request. The checker must be different from the maker."""
        self._ensure_state('draft', _('approve the check'))
        now = fields.Datetime.now()
        for submission in self:
            if submission.review_state != 'pending':
                raise UserError(_('Send %s for check first.', submission.display_name))
            if submission.prepared_by_id == self.env.user:
                raise UserError(_(
                    'You cannot check a submission you prepared yourself. '
                    'Ask another user to review and approve %s.',
                    submission.display_name,
                ))
            submission._write_workflow({
                'review_state': 'approved',
                'checked_by_id': self.env.user.id,
                'checked_date': now,
            })
            submission.message_post(body=_('Double-checked and approved by %s.', self.env.user.name))

    def action_return_for_correction(self):
        """Reset review status so the maker can correct documents and resubmit for check."""
        self._ensure_state('draft', _('return for correction'))
        for submission in self:
            if submission.review_state == 'draft':
                continue
            submission._write_workflow({
                'review_state': 'draft',
                'checked_by_id': False,
                'checked_date': False,
            })
            submission.message_post(body=_('Returned for correction by %s.', self.env.user.name))

    def action_submit(self):
        self._ensure_state('draft', _('submit'))
        for submission in self:
            submission._check_ready_to_submit()
        self._set_state('submitted')
        self.shipment_ids._set_state('submitted')

    def _check_ready_to_submit(self):
        self.ensure_one()
        if not self.shipment_ids:
            raise UserError(_('Add at least one shipment first.'))
        self.shipment_ids._ensure_state('shipped', _('submit'))
        expiry_date = self.export_lc_id.expiry_date
        if expiry_date and self.submission_date > expiry_date:
            raise UserError(_('%(lc)s expired on %(date)s. Ask the buyer for an amendment first.',
                              lc=self.export_lc_id.display_name, date=expiry_date))
        missing = self.shipment_ids.document_ids.filtered(lambda document: document.is_required and not document.is_ready)
        if missing:
            raise UserError(_('These required documents are not ready:\n%s', '\n'.join(
                f'- {document.shipment_id.display_name}: {document.name}' for document in missing)))
        discrepancies = self.shipment_ids._get_discrepancy_messages()
        if discrepancies and not self.is_discrepancy_accepted:
            raise UserError(_(
                'The documents do not match:\n%s\n\n'
                'Correct them, or tick "Submit with Discrepancies" when the buyer or the bank agreed to accept them.',
                '\n'.join(f'- {message}' for message in discrepancies)))
        not_posted = self.shipment_ids.filtered(lambda shipment: shipment.sudo().invoice_id.state != 'posted')
        if not_posted:
            raise UserError(_('Accounting must post the customer invoice of %s first.',
                              ', '.join(not_posted.mapped('display_name'))))
        if self.require_double_check:
            if self.review_state != 'approved' or not self.checked_by_id:
                raise UserError(_(
                    'This buyer requires double checking (Maker–Checker). '
                    'Click "Send for Check" and have another user approve %s before submitting to the bank.',
                    self.display_name,
                ))
            if self.checked_by_id == self.prepared_by_id:
                raise UserError(_(
                    'The person who prepared %s cannot also be the checker. Ask another user to approve it.',
                    self.display_name,
                ))

    def action_mark_accepted(self):
        self._ensure_state('submitted', _('mark as accepted'))
        for submission in self:
            submission.acceptance_date = submission.acceptance_date or fields.Date.context_today(submission)
        self._set_state('accepted')

    def action_cancel(self):
        self._check_user_group()
        self._ensure_state(('draft', 'submitted', 'accepted'), _('cancel'))
        for submission in self:
            if not submission.currency_id.is_zero(submission.purchase_outstanding_amount):
                raise UserError(_('Reverse the bill purchase of %s first.', submission.display_name))
        shipments = self.shipment_ids
        shipments.filtered(lambda shipment: shipment.state == 'submitted')._set_state('shipped')
        shipments.submission_id = False
        self._set_state('cancelled')

    def action_reset_to_draft(self):
        self._ensure_state('cancelled', _('reset to draft'))
        self._write_workflow({
            'state': 'draft',
            'review_state': 'draft',
            'prepared_by_id': False,
            'prepared_date': False,
            'checked_by_id': False,
            'checked_date': False,
        })

    # ------------------------------------------------------------------ bill purchase
    def action_post_bill_purchase(self):
        """Dr bank (net) and charges, Cr bill purchase loan."""
        self._check_user_group('account.group_account_invoice')
        self.ensure_one()
        self._ensure_state(('submitted', 'accepted'), _('purchase the bill'))
        company, currency = self.company_id, self.company_currency_id
        if self.purchase_move_id.state == 'posted':
            raise UserError(_('The bill purchase is already posted.'))
        if self.purchase_amount <= 0 or self.purchase_rate <= 0:
            raise UserError(_('Enter the Purchased Amount and the Purchase Rate first.'))
        if self.currency_id.compare_amounts(self.purchase_amount, self.outstanding_amount) > 0:
            raise UserError(_('The bank cannot purchase more than the outstanding amount.'))
        if not self.purchase_journal_id.default_account_id:
            raise UserError(_('Select the bank journal that received the money.'))
        if not company.export_bill_purchase_account_id or not company.lc_bank_charges_account_id:
            raise UserError(_('Set the Bill Purchase and Bank Charges accounts in Settings first (Auto-Setup LC Accounts).'))
        gross = currency.round(self.purchase_amount * self.purchase_rate)
        charge = currency.round(self.purchase_charge)
        if not 0 <= charge < gross:
            raise UserError(_('The charges must be lower than the purchased amount.'))
        label = _('Bill Purchase %s', self.display_name)
        lines = [
            (self.purchase_journal_id.default_account_id, gross - charge),
            (company.lc_bank_charges_account_id, charge),
            (company.export_bill_purchase_account_id, -gross),
        ]
        self.purchase_date = self.purchase_date or fields.Date.context_today(self)
        move = self.env['account.move'].create({
            'move_type': 'entry',
            'date': self.purchase_date,
            'journal_id': (company.lc_default_journal_id or self.purchase_journal_id).id,
            'ref': label,
            'line_ids': [
                Command.create({
                    'name': label,
                    'account_id': account.id,
                    'partner_id': self.bank_id.id,
                    'balance': balance,
                })
                for account, balance in lines if not currency.is_zero(balance)
            ],
        })
        move.action_post()
        self._write_workflow({'purchase_move_id': move.id})

    # ------------------------------------------------------------------ realization
    def action_create_realization(self):
        self._check_user_group('account.group_account_invoice')
        self.ensure_one()
        self._ensure_state(('submitted', 'accepted', 'partially_realized'), _('realize'))
        realization = self.realization_ids.filtered(lambda r: r.state == 'draft')[:1]
        if not realization:
            realization = self.env['export.proceeds.realization'].create({
                'submission_id': self.id,
                'amount_currency': self.outstanding_amount,
            })
            realization.action_distribute()
        return realization._get_records_action(name=_('Proceeds Realization'))

    def action_view_realizations(self):
        self.ensure_one()
        return self.realization_ids._get_records_action(name=_('Proceeds Realizations'))

    def _get_open_receivable_lines(self):
        """Unpaid receivable lines of the customer invoices, oldest first."""
        return self.shipment_ids.invoice_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable'
            and line.parent_state == 'posted' and not line.reconciled
        ).sorted(lambda line: (line.date, line.id))

    def _update_realization_state(self):
        """Status after a realization was posted or cancelled."""
        for submission in self:
            for shipment in submission.shipment_ids:
                is_realized = shipment.currency_id.is_zero(shipment.outstanding_amount)
                shipment._set_state('realized' if is_realized else 'submitted')
            if submission.currency_id.is_zero(submission.outstanding_amount):
                submission._set_state('realized')
            elif submission.realization_ids.filtered(lambda r: r.state == 'posted'):
                submission._set_state('partially_realized')
            else:
                submission._set_state('accepted' if submission.acceptance_date else 'submitted')

    def _get_document_summary(self):
        """Documents of all shipments with their total originals and copies, for the forwarding letter."""
        self.ensure_one()
        summary = {}
        for document in self.shipment_ids.document_ids.filtered('is_ready'):
            originals, copies = summary.get(document.name, (0, 0))
            summary[document.name] = (originals + document.original_count, copies + document.copy_count)
        return [(name, *counts) for name, counts in summary.items()]
