from datetime import timedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class ExportCashIncentive(models.Model):
    """Cash incentive claimed on realized export proceeds."""

    _name = 'export.cash.incentive'
    _description = 'Export Cash Incentive'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'lc.sequence.mixin', 'lc.state.guard.mixin']
    _order = 'claim_deadline, id desc'

    _sequence_code = 'export.cash.incentive'
    _manager_group = 'srijon_export_lc.group_export_manager'
    _workflow_fields = frozenset({'state', 'approval_move_id', 'receipt_move_id'})

    realization_id = fields.Many2one(
        'export.proceeds.realization', string='Realization', required=True, ondelete='restrict', index=True,
        domain="[('state', '=', 'posted')]", tracking=True,
    )
    export_lc_id = fields.Many2one(related='realization_id.export_lc_id', store=True, index=True)
    company_id = fields.Many2one(related='realization_id.company_id', store=True, index=True)
    company_currency_id = fields.Many2one(string='Company Currency', related='company_id.currency_id')
    currency_id = fields.Many2one(related='realization_id.currency_id', store=True)
    partner_id = fields.Many2one(related='realization_id.partner_id', store=True)
    bank_id = fields.Many2one(related='realization_id.submission_id.bank_id')
    scheme_id = fields.Many2one('export.incentive.scheme', string='Scheme', required=True, tracking=True)
    rate_percent = fields.Float(
        string='Rate (%)', compute='_compute_rate_percent', precompute=True, store=True, readonly=False, tracking=True)
    base_amount = fields.Monetary(
        string='Eligible FOB Value', compute='_compute_base', precompute=True, store=True, readonly=False,
        help='Net realized FOB value; deduct freight, insurance and imported yarn or fabric when the scheme says so.',
    )
    exchange_rate = fields.Float(
        digits=(12, 6), compute='_compute_base', precompute=True, store=True, readonly=False)
    claim_amount = fields.Monetary(
        string='Claimed', compute='_compute_claim_amount', store=True, currency_field='company_currency_id')
    claim_deadline = fields.Date(compute='_compute_claim_deadline', store=True)
    claim_date = fields.Date(copy=False, tracking=True)
    auditor_id = fields.Many2one('res.partner', string='Audit Firm')
    audit_certificate_number = fields.Char(string='Audit Certificate No.', copy=False)
    approved_amount = fields.Monetary(
        string='Approved', copy=False, currency_field='company_currency_id', tracking=True)
    approval_date = fields.Date(copy=False)
    tax_amount = fields.Monetary(string='Source Tax Deducted', copy=False, currency_field='company_currency_id')
    received_date = fields.Date(copy=False)
    journal_id = fields.Many2one(
        'account.journal', string='Received In', domain="[('type', '=', 'bank'), ('company_id', '=', company_id)]")
    approval_move_id = fields.Many2one('account.move', string='Approval Entry', readonly=True, copy=False)
    receipt_move_id = fields.Many2one('account.move', string='Receipt Entry', readonly=True, copy=False)
    notes = fields.Text()
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('claimed', 'Claimed'),
            ('approved', 'Approved'),
            ('received', 'Received'),
            ('rejected', 'Rejected'),
        ],
        string='Status', default='draft', required=True, copy=False, index=True, tracking=True,
    )

    @api.depends('scheme_id')
    def _compute_rate_percent(self):
        for incentive in self:
            incentive.rate_percent = incentive.scheme_id.rate_percent

    @api.depends('realization_id')
    def _compute_base(self):
        for incentive in self:
            incentive.base_amount = incentive.realization_id.net_realized_amount
            incentive.exchange_rate = incentive.realization_id.exchange_rate

    @api.depends('base_amount', 'exchange_rate', 'rate_percent')
    def _compute_claim_amount(self):
        for incentive in self:
            incentive.claim_amount = incentive.base_amount * incentive.exchange_rate * incentive.rate_percent / 100

    @api.depends('realization_id.realization_date', 'company_id.export_incentive_claim_days')
    def _compute_claim_deadline(self):
        for incentive in self:
            realization_date = incentive.realization_id.realization_date
            incentive.claim_deadline = realization_date and (
                realization_date + timedelta(days=incentive.company_id.export_incentive_claim_days))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft_or_rejected(self):
        self._ensure_state(('draft', 'rejected'), _('delete'))

    # ------------------------------------------------------------------ workflow
    def action_claim(self):
        self._ensure_state('draft', _('claim'))
        for incentive in self:
            if incentive.currency_id.compare_amounts(
                    incentive.base_amount, incentive.realization_id.net_realized_amount) > 0:
                raise UserError(_('The eligible value cannot exceed the net realized amount.'))
            if incentive.claim_amount <= 0:
                raise UserError(_('There is nothing to claim.'))
            incentive.claim_date = incentive.claim_date or fields.Date.context_today(incentive)
            if incentive.claim_date > incentive.claim_deadline:
                raise UserError(_('The claim deadline was %s.', incentive.claim_deadline))
        self._set_state('claimed')

    def action_approve(self):
        """Dr incentive receivable, Cr incentive income."""
        self._check_user_group('account.group_account_invoice')
        self._ensure_state('claimed', _('approve'))
        for incentive in self:
            company = incentive.company_id
            amount = incentive.approved_amount or incentive.claim_amount
            if incentive.company_currency_id.compare_amounts(amount, incentive.claim_amount) > 0:
                raise UserError(_('The approved amount cannot exceed the claim.'))
            incentive.write({
                'approved_amount': amount,
                'approval_date': incentive.approval_date or fields.Date.context_today(incentive),
            })
            move = incentive._post_entry(incentive.approval_date, [
                (company.export_incentive_receivable_account_id, amount),
                (company.export_incentive_income_account_id, -amount),
            ])
            incentive._write_workflow({'approval_move_id': move.id})
        self._set_state('approved')

    def action_receive(self):
        """Dr bank and source tax, Cr incentive receivable."""
        self._check_user_group('account.group_account_invoice')
        self._ensure_state('approved', _('receive'))
        for incentive in self:
            if not incentive.journal_id.default_account_id:
                raise UserError(_('Select the bank journal that received the incentive.'))
            tax = incentive.tax_amount or incentive.approved_amount * incentive.scheme_id.tax_percent / 100
            tax = incentive.company_currency_id.round(tax)
            if not 0 <= tax < incentive.approved_amount:
                raise UserError(_('The source tax must be lower than the approved amount.'))
            incentive.write({
                'tax_amount': tax,
                'received_date': incentive.received_date or fields.Date.context_today(incentive),
            })
            company = incentive.company_id
            move = incentive._post_entry(incentive.received_date, [
                (incentive.journal_id.default_account_id, incentive.approved_amount - tax),
                (company.lc_ait_receivable_account_id, tax),
                (company.export_incentive_receivable_account_id, -incentive.approved_amount),
            ])
            incentive._write_workflow({'receipt_move_id': move.id})
        self._set_state('received')

    def action_reject(self):
        self._ensure_state(('draft', 'claimed'), _('reject'))
        self._set_state('rejected')

    def action_reset_to_draft(self):
        self._ensure_state(('claimed', 'rejected'), _('reset to draft'))
        self._set_state('draft')

    def _post_entry(self, date, amounts):
        """Post one entry from (account, balance) pairs; zero amounts are skipped."""
        self.ensure_one()
        currency = self.company_currency_id
        amounts = [(account, currency.round(balance)) for account, balance in amounts if not currency.is_zero(balance)]
        if not all(account for account, __ in amounts):
            raise UserError(_('Set the cash incentive and AIT accounts in Settings first (Auto-Setup LC Accounts).'))
        label = _('Cash Incentive %s', self.name)
        move = self.env['account.move'].create({
            'move_type': 'entry',
            'date': date,
            'journal_id': self.realization_id._get_journal().id,
            'ref': label,
            'line_ids': [
                Command.create({'name': label, 'account_id': account.id, 'balance': balance})
                for account, balance in amounts
            ],
        })
        move.action_post()
        return move
