from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class ExportProceedsRealization(models.Model):
    """Export proceeds received by the bank and how they were distributed (PRC)."""

    _name = 'export.proceeds.realization'
    _description = 'Export Proceeds Realization'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'lc.sequence.mixin', 'lc.state.guard.mixin']
    _order = 'realization_date desc, id desc'
    _rec_names_search = ['name', 'prc_number']

    _sequence_code = 'export.proceeds.realization'
    _manager_group = 'srijon_export_lc.group_export_manager'
    _workflow_fields = frozenset({'state', 'move_id', 'exchange_difference'})

    submission_id = fields.Many2one(
        'export.bank.submission', string='Bank Submission', required=True, ondelete='restrict', index=True)
    export_lc_id = fields.Many2one(related='submission_id.export_lc_id', store=True, index=True)
    company_id = fields.Many2one(related='submission_id.company_id', store=True, index=True)
    company_currency_id = fields.Many2one(string='Company Currency', related='company_id.currency_id')
    currency_id = fields.Many2one(related='submission_id.currency_id', store=True)
    partner_id = fields.Many2one(related='submission_id.partner_id', store=True)
    realization_date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    amount_currency = fields.Monetary(
        string='Amount Settled', required=True, tracking=True,
        help='Part of the document value settled now, short payment and deductions included.',
    )
    exchange_rate = fields.Float(
        digits=(12, 6), compute='_compute_exchange_rate', store=True, readonly=False,
        help='Bank buying rate of the encashed part.',
    )
    prc_number = fields.Char(string='PRC No.', copy=False, index='trigram', tracking=True)
    prc_date = fields.Date(string='PRC Date', copy=False, tracking=True)

    line_ids = fields.One2many('export.proceeds.realization.line', 'realization_id', string='Distribution', copy=True)
    distributed_amount = fields.Monetary(compute='_compute_amounts', store=True)
    net_realized_amount = fields.Monetary(
        string='Net Realized', compute='_compute_amounts', store=True, help='Amount settled without the short payment.')
    amount_company = fields.Monetary(
        string='Total (Company Currency)', compute='_compute_amounts', store=True, currency_field='company_currency_id')
    exchange_difference = fields.Monetary(
        string='Exchange Gain / (Loss)', readonly=True, copy=False, currency_field='company_currency_id')
    move_id = fields.Many2one('account.move', string='Journal Entry', readonly=True, copy=False, index='btree_not_null')
    incentive_ids = fields.One2many('export.cash.incentive', 'realization_id', string='Cash Incentives')
    state = fields.Selection(
        [('draft', 'Draft'), ('posted', 'Posted'), ('cancelled', 'Cancelled')],
        string='Status', default='draft', required=True, copy=False, index=True, tracking=True,
    )

    _amount_positive = models.Constraint('CHECK(amount_currency > 0)', 'The settled amount must be positive.')

    @api.depends('realization_date', 'currency_id', 'company_id')
    def _compute_exchange_rate(self):
        for realization in self:
            if realization.currency_id and realization.company_id:
                realization.exchange_rate = self.env['res.currency']._get_conversion_rate(
                    realization.currency_id, realization.company_currency_id, realization.company_id,
                    realization.realization_date or fields.Date.context_today(realization),
                )
            else:
                realization.exchange_rate = 1.0

    @api.depends('line_ids.amount_currency', 'line_ids.amount_company', 'line_ids.kind')
    def _compute_amounts(self):
        for realization in self:
            lines = realization.line_ids
            realization.distributed_amount = sum(lines.mapped('amount_currency'))
            realization.net_realized_amount = sum(
                lines.filtered(lambda line: line.kind != 'short').mapped('amount_currency'))
            realization.amount_company = sum(lines.mapped('amount_company'))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft_or_cancelled(self):
        self._ensure_state(('draft', 'cancelled'), _('delete'))

    # ------------------------------------------------------------------ distribution
    def action_distribute(self):
        """Propose the distribution: bill purchase first, then the default shares, the rest to the BDT account."""
        heads = self.env['export.realization.head'].search([])
        for realization in self:
            realization._ensure_state('draft', _('distribute'))
            amounts, remaining = {}, realization.amount_currency
            for head in heads.sorted(lambda head: head.kind != 'bill_purchase'):
                if head.kind == 'bill_purchase':
                    amount = realization.submission_id.purchase_outstanding_amount
                else:
                    amount = realization.amount_currency * head.default_percent / 100
                amount = min(realization.currency_id.round(amount), remaining)
                if amount > 0 and not head.is_remainder:
                    amounts[head] = amount
                    remaining -= amount
            remainder_head = heads.filtered('is_remainder')[:1]
            if remainder_head and not realization.currency_id.is_zero(remaining):
                amounts[remainder_head] = remaining
            realization.line_ids = [Command.clear()] + [
                Command.create({'head_id': head.id, 'amount_currency': amounts[head]}) for head in heads if head in amounts
            ]

    # ------------------------------------------------------------------ posting
    def action_post(self):
        """Post the distribution, match the customer invoices and book the exchange difference."""
        self._check_user_group('account.group_account_invoice')
        for realization in self:
            realization._ensure_state('draft', _('post'))
            realization._check_before_posting()
            receivable_vals, invoice_lines, booked = realization._prepare_receivable_lines()
            difference = realization.company_currency_id.round(realization.amount_company - booked)
            move = self.env['account.move'].create({
                'move_type': 'entry',
                'date': realization.realization_date,
                'journal_id': realization._get_journal().id,
                'ref': _('Export Realization %s', realization.submission_id.display_name),
                'line_ids': [
                    Command.create(vals) for vals in (
                        receivable_vals
                        + [line._prepare_move_line_vals() for line in realization.line_ids]
                        + realization._prepare_exchange_line(difference)
                    )
                ],
            })
            move.action_post()
            # One by one: Odoo would otherwise spread the amount over the invoices in its own order.
            for invoice_line, payment_line in zip(invoice_lines, move.line_ids.sorted('id')):
                (invoice_line + payment_line).reconcile()
            realization._set_state('posted', move_id=move.id, exchange_difference=difference)
            realization.submission_id._update_realization_state()

    def _check_before_posting(self):
        self.ensure_one()
        submission, currency = self.submission_id, self.currency_id
        submission._ensure_state(('submitted', 'accepted', 'partially_realized'), _('realize'))
        if currency.compare_amounts(self.amount_currency, submission.outstanding_amount) > 0:
            raise UserError(_('Only %s is outstanding on this bank submission.',
                              currency.format(submission.outstanding_amount)))
        if currency.compare_amounts(self.distributed_amount, self.amount_currency):
            raise UserError(_('The distribution (%(distributed)s) must equal the amount settled (%(settled)s).',
                              distributed=currency.format(self.distributed_amount),
                              settled=currency.format(self.amount_currency)))
        purchase_repaid = sum(
            self.line_ids.filtered(lambda line: line.kind == 'bill_purchase').mapped('amount_currency'))
        if currency.compare_amounts(purchase_repaid, submission.purchase_outstanding_amount) > 0:
            raise UserError(_('The bill purchase to repay is only %s.',
                              currency.format(submission.purchase_outstanding_amount)))
        for line in self.line_ids:
            if not line.account_id:
                raise UserError(_('Set an account for "%s" (Configuration > Realization Heads).', line.head_id.name))

    def _get_journal(self):
        self.ensure_one()
        journal = self.company_id.lc_default_journal_id or self.env['account.journal'].search(
            [('type', '=', 'general'), ('company_id', '=', self.company_id.id)], limit=1)
        if not journal:
            raise UserError(_('Set the LC Miscellaneous Journal in Settings first.'))
        return journal

    def _prepare_receivable_lines(self):
        """Credit the invoices at their own booked rate, oldest first.

        :return: journal item values, invoice receivable lines to reconcile, booked company amount
        """
        self.ensure_one()
        vals_list, booked, remaining = [], 0.0, self.amount_currency
        used_lines = self.env['account.move.line']
        for line in self.submission_id._get_open_receivable_lines():
            if self.currency_id.compare_amounts(remaining, 0.0) <= 0:
                break
            amount = min(line.amount_residual_currency, remaining)
            balance = self.company_currency_id.round(line.amount_residual * amount / line.amount_residual_currency)
            vals_list.append({
                'name': _('Export Proceeds %s', line.move_id.name),
                'account_id': line.account_id.id,
                'partner_id': line.partner_id.id,
                'currency_id': self.currency_id.id,
                'amount_currency': -amount,
                'balance': -balance,
            })
            used_lines += line
            booked += balance
            remaining -= amount
        return vals_list, used_lines, booked

    def _prepare_exchange_line(self, difference):
        self.ensure_one()
        if self.company_currency_id.is_zero(difference):
            return []
        account = (
            self.company_id.income_currency_exchange_account_id if difference > 0
            else self.company_id.expense_currency_exchange_account_id
        )
        if not account:
            raise UserError(_('Set the exchange gain and loss accounts in Accounting Settings first.'))
        return [{'name': _('Exchange Difference'), 'account_id': account.id, 'balance': -difference}]

    def action_cancel(self):
        """Undo a posted realization; the customer invoices become open again."""
        self._check_user_group('account.group_account_invoice')
        self._ensure_state(('draft', 'posted'), _('cancel'))
        if self.incentive_ids.filtered(lambda incentive: incentive.state not in ('draft', 'rejected')):
            raise UserError(_('A cash incentive was already claimed on this realization.'))
        moves = self.move_id.filtered(lambda move: move.state == 'posted')
        moves.button_draft()
        moves.button_cancel()
        self._set_state('cancelled', exchange_difference=0.0)
        self.submission_id._update_realization_state()

    def action_reset_to_draft(self):
        self._ensure_state('cancelled', _('reset to draft'))
        self._set_state('draft', move_id=False)

    def action_create_incentive(self):
        self.ensure_one()
        self._ensure_state('posted', _('claim a cash incentive'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Cash Incentive'),
            'res_model': 'export.cash.incentive',
            'view_mode': 'form',
            'context': {'default_realization_id': self.id},
        }


class ExportProceedsRealizationLine(models.Model):
    _name = 'export.proceeds.realization.line'
    _description = 'Export Realization Distribution'
    _order = 'sequence, id'

    realization_id = fields.Many2one('export.proceeds.realization', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='realization_id.company_id', store=True)
    currency_id = fields.Many2one(related='realization_id.currency_id', store=True)
    company_currency_id = fields.Many2one(string='Company Currency', related='realization_id.company_currency_id')
    export_lc_id = fields.Many2one(related='realization_id.export_lc_id', store=True)
    partner_id = fields.Many2one(related='realization_id.partner_id', store=True)
    realization_date = fields.Date(related='realization_id.realization_date', store=True)
    state = fields.Selection(related='realization_id.state', store=True)
    head_id = fields.Many2one('export.realization.head', string='Head', required=True, ondelete='restrict')
    sequence = fields.Integer(related='head_id.sequence', store=True)
    kind = fields.Selection(related='head_id.kind', store=True)
    account_id = fields.Many2one(
        'account.account', string='Account', compute='_compute_account_id', store=True, readonly=False)
    amount_currency = fields.Monetary(string='Amount', required=True)
    rate = fields.Float(
        digits=(12, 6), compute='_compute_rate', store=True, readonly=False,
        help='Bill purchase uses the purchase rate, short realization the invoice rate, the rest the bank rate.',
    )
    amount_company = fields.Monetary(
        string='Amount (Company Currency)', compute='_compute_amount_company', store=True,
        readonly=False, currency_field='company_currency_id',
        help='Editable, for charges the bank deducts in local currency.',
    )

    _amounts_not_negative = models.Constraint(
        'CHECK(amount_currency >= 0 AND amount_company >= 0)', 'Distribution amounts cannot be negative.')

    @api.depends('head_id', 'company_id')
    def _compute_account_id(self):
        for line in self:
            line.account_id = line.head_id.with_company(line.company_id).account_id

    @api.depends('head_id', 'realization_id.exchange_rate', 'realization_id.submission_id')
    def _compute_rate(self):
        for line in self:
            submission = line.realization_id.submission_id
            rate = line.realization_id.exchange_rate
            if line.kind == 'bill_purchase':
                rate = submission.purchase_rate or rate
            elif line.kind == 'short':
                receivable_lines = submission.sudo()._get_open_receivable_lines()
                open_amount = sum(receivable_lines.mapped('amount_residual_currency'))
                if open_amount:
                    rate = sum(receivable_lines.mapped('amount_residual')) / open_amount
            line.rate = rate

    @api.depends('amount_currency', 'rate')
    def _compute_amount_company(self):
        for line in self:
            amount = line.amount_currency * line.rate
            line.amount_company = line.company_currency_id.round(amount) if line.company_currency_id else amount

    def _prepare_move_line_vals(self):
        """Foreign currency accounts (ERQ, BTB fund) keep the foreign amount; the others are in company currency."""
        self.ensure_one()
        vals = {
            'name': f'{self.head_id.name} - {self.realization_id.submission_id.display_name}',
            'account_id': self.account_id.id,
            'balance': self.amount_company,
        }
        if self.account_id.currency_id and self.account_id.currency_id == self.currency_id:
            vals.update(currency_id=self.currency_id.id, amount_currency=self.amount_currency)
        if self.kind in ('charge', 'tax', 'bill_purchase'):
            vals['partner_id'] = self.realization_id.submission_id.bank_id.id
        return vals
