from odoo import _, api, fields, models
from odoo.exceptions import UserError


class LcSettlementWizard(models.TransientModel):
    """Wizard to settle an LC using Bank Margin, LTR/UPAS Loan, or Cash, recording FX Gain/Loss."""

    _name = 'lc.settlement.wizard'
    _description = 'LC Settlement & LTR / FX Wizard'

    lc_id = fields.Many2one('lc.application', string='Letter of Credit', required=True, readonly=True)
    company_id = fields.Many2one('res.company', related='lc_id.company_id', readonly=True)
    currency_id = fields.Many2one('res.currency', related='lc_id.currency_id', readonly=True)
    company_currency_id = fields.Many2one('res.currency', related='lc_id.company_currency_id', readonly=True)

    settlement_date = fields.Date(string='Settlement Date', required=True, default=fields.Date.context_today)
    reference = fields.Char(string='Bank / LTR Reference', help='Bank PAD / LTR / UPAS reference number.')

    lc_fcy_amount = fields.Monetary(
        string='Settled LC Amount (FCY)',
        currency_field='currency_id',
        required=True,
    )
    booked_rate = fields.Float(
        string='LC Booked Rate (BDT)',
        digits=(12, 6),
        required=True,
        compute='_compute_booked_rate',
        precompute=True,
        store=True,
        readonly=False,
        help='Exchange rate of the open Supplier Bills of this LC, or the LC rate when no bill is posted yet.',
    )
    settlement_rate = fields.Float(
        string='Bank Settlement Rate (BDT)',
        digits=(12, 6),
        required=True,
        help='Actual TT/BC selling rate applied by the bank on settlement date.',
    )

    booked_bdt_amount = fields.Monetary(
        string='Booked Amount (BDT)',
        currency_field='company_currency_id',
        compute='_compute_settlement_amounts',
    )
    settled_bdt_amount = fields.Monetary(
        string='Actual Settlement (BDT)',
        currency_field='company_currency_id',
        compute='_compute_settlement_amounts',
    )
    fx_difference = fields.Monetary(
        string='FX Loss / (Gain) (BDT)',
        currency_field='company_currency_id',
        compute='_compute_settlement_amounts',
        help='Positive means Foreign Exchange Loss; negative means Foreign Exchange Gain.',
    )

    margin_used = fields.Monetary(
        string='Margin Adjusted (BDT)',
        currency_field='company_currency_id',
        default=0.0,
    )
    cash_paid = fields.Monetary(
        string='Direct Bank Payment (BDT)',
        currency_field='company_currency_id',
        default=0.0,
    )
    ltr_amount = fields.Monetary(
        string='LTR / UPAS Loan Created (BDT)',
        currency_field='company_currency_id',
        compute='_compute_ltr_amount',
        store=True,
        readonly=False,
    )

    bank_journal_id = fields.Many2one(
        'account.journal',
        string='Bank Journal',
        domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', company_id)]",
    )
    payable_account_id = fields.Many2one(
        'account.account',
        string='Supplier / LC Payable Account',
        required=True,
        domain="[('account_type', 'in', ('liability_payable', 'liability_current'))]",
    )

    @api.depends('lc_id', 'lc_fcy_amount', 'payable_account_id')
    def _compute_booked_rate(self):
        for wiz in self:
            lc = wiz.lc_id
            lc_rate = lc.lc_amount_company / lc.lc_amount if lc.lc_amount else 1.0
            to_settle, booked = wiz.lc_fcy_amount or 0.0, 0.0
            if lc and to_settle > 0:
                for line in lc._get_open_supplier_payable_lines(wiz.payable_account_id):
                    amount = min(-line.amount_residual_currency, to_settle)
                    if amount <= 0:
                        continue
                    booked += amount * line.amount_residual / line.amount_residual_currency
                    to_settle -= amount
                wiz.booked_rate = (booked + to_settle * lc_rate) / wiz.lc_fcy_amount
            else:
                wiz.booked_rate = lc_rate

    @api.depends('lc_fcy_amount', 'booked_rate', 'settlement_rate')
    def _compute_settlement_amounts(self):
        for wiz in self:
            wiz.booked_bdt_amount = (wiz.lc_fcy_amount or 0.0) * (wiz.booked_rate or 1.0)
            wiz.settled_bdt_amount = (wiz.lc_fcy_amount or 0.0) * (wiz.settlement_rate or 1.0)
            wiz.fx_difference = wiz.settled_bdt_amount - wiz.booked_bdt_amount

    @api.depends('settled_bdt_amount', 'margin_used', 'cash_paid')
    def _compute_ltr_amount(self):
        for wiz in self:
            wiz.ltr_amount = max((wiz.settled_bdt_amount or 0.0) - (wiz.margin_used or 0.0) - (wiz.cash_paid or 0.0), 0.0)

    def _check_settlement_limits(self):
        """Never settle more than the LC, and never use more margin than the bank holds."""
        self.ensure_one()
        lc = self.lc_id
        if self.lc_fcy_amount <= 0 or min(self.margin_used, self.cash_paid, self.ltr_amount) < 0:
            raise UserError(_('Settlement amounts must be positive.'))
        to_settle = lc._get_amount_to_settle()
        if lc.currency_id.compare_amounts(self.lc_fcy_amount, to_settle) > 0:
            raise UserError(
                _('You can settle at most %(limit)s for LC %(lc)s.')
                % {'limit': lc.currency_id.format(to_settle), 'lc': lc.display_name}
            )
        if lc.company_currency_id.compare_amounts(self.margin_used, max(lc.margin_balance, 0.0)) > 0:
            raise UserError(
                _('Only %(margin)s of margin is posted for LC %(lc)s. '
                  'Post the margin deposit first, or use a lower Margin Adjusted amount.')
                % {'margin': lc.company_currency_id.format(lc.margin_balance), 'lc': lc.display_name}
            )

    def action_confirm(self):
        self.lc_id._check_user_group('account.group_account_invoice')
        self.ensure_one()
        self._check_settlement_limits()
        lc = self.lc_id
        company = lc.company_id or self.env.company
        journal = company.lc_default_journal_id or self.env['account.journal'].search(
            [('company_id', '=', company.id), ('type', '=', 'general')], limit=1
        )
        if not journal:
            raise UserError(_('Please configure an LC Miscellaneous Journal in Import & LC Settings.'))

        if self.margin_used > 0 and not company.lc_margin_account_id:
            raise UserError(_('Please configure LC Margin Deposit Account in Import & LC Settings (or click Auto-Setup LC Accounts).'))
        if self.ltr_amount > 0 and not company.lc_ltr_loan_account_id:
            raise UserError(_('Please configure LTR / UPAS Loan Account in Import & LC Settings (or click Auto-Setup LC Accounts).'))

        booked_bdt = round(self.booked_bdt_amount, 2)
        settled_bdt = round(self.settled_bdt_amount, 2)
        margin_used = round(self.margin_used or 0.0, 2)
        cash_paid = round(self.cash_paid or 0.0, 2)
        ltr_amount = round(self.ltr_amount or 0.0, 2)
        fx_diff = round(settled_bdt - booked_bdt, 2)

        if round(margin_used + cash_paid + ltr_amount, 2) != settled_bdt:
            raise UserError(
                _('Margin Adjusted + Direct Bank Payment + LTR Loan (%(paid)s) must equal Actual Settlement (%(settled)s).')
                % {'paid': margin_used + cash_paid + ltr_amount, 'settled': settled_bdt}
            )

        line_vals = [
            (0, 0, {
                'name': _('LC Settlement: %s') % (lc.lc_number or lc.name),
                'account_id': self.payable_account_id.id,
                'partner_id': lc.partner_id.id,
                'currency_id': lc.currency_id.id,
                'amount_currency': (
                    booked_bdt if lc.currency_id == company.currency_id else lc.currency_id.round(self.lc_fcy_amount)
                ),
                'debit': booked_bdt,
                'credit': 0.0,
            })
        ]

        if fx_diff > 0:
            fx_loss_acc = company.expense_currency_exchange_account_id or company.lc_bank_charges_account_id
            if not fx_loss_acc:
                raise UserError(_('Please configure Foreign Exchange Loss Account on the Company.'))
            line_vals.append((0, 0, {
                'name': _('FX Loss on LC Settlement (%s)') % (lc.lc_number or lc.name),
                'account_id': fx_loss_acc.id,
                'debit': fx_diff,
                'credit': 0.0,
            }))
        elif fx_diff < 0:
            fx_gain_acc = company.income_currency_exchange_account_id
            if not fx_gain_acc:
                raise UserError(_('Please configure Foreign Exchange Gain Account on the Company.'))
            line_vals.append((0, 0, {
                'name': _('FX Gain on LC Settlement (%s)') % (lc.lc_number or lc.name),
                'account_id': fx_gain_acc.id,
                'debit': 0.0,
                'credit': abs(fx_diff),
            }))

        if margin_used > 0:
            line_vals.append((0, 0, {
                'name': _('Margin Adjusted: %s') % (lc.lc_number or lc.name),
                'account_id': company.lc_margin_account_id.id,
                'debit': 0.0,
                'credit': margin_used,
            }))

        if ltr_amount > 0:
            bank_partner = lc.issuing_bank_id
            line_vals.append((0, 0, {
                'name': _('LTR / UPAS Loan (%s)') % (self.reference or lc.lc_number or lc.name),
                'account_id': company.lc_ltr_loan_account_id.id,
                'partner_id': bank_partner.id if bank_partner else False,
                'debit': 0.0,
                'credit': ltr_amount,
            }))

        if cash_paid > 0:
            if not self.bank_journal_id or not self.bank_journal_id.default_account_id:
                raise UserError(_('Please select a Bank Journal with a default account for Direct Bank Payment.'))
            line_vals.append((0, 0, {
                'name': _('Bank Payment for LC Settlement (%s)') % (lc.lc_number or lc.name),
                'account_id': self.bank_journal_id.default_account_id.id,
                'debit': 0.0,
                'credit': cash_paid,
            }))

        move = self.env['account.move'].create({
            'move_type': 'entry',
            'date': self.settlement_date,
            'journal_id': journal.id,
            'ref': _('LC Settlement %s %s') % (lc.lc_number or lc.name, self.reference or ''),
            'lc_id': lc.id,
            'import_cost_type': 'supplier',
            'line_ids': line_vals,
        })
        move.action_post()
        lc._reconcile_supplier_payable()

        lc.write({
            'settled_fcy_amount': (lc.settled_fcy_amount or 0.0) + (self.lc_fcy_amount or 0.0),
            'margin_refund_amount': (lc.margin_refund_amount or 0.0) + margin_used,
            'ltr_loan_amount': (lc.ltr_loan_amount or 0.0) + ltr_amount,
            'recorded_fx_diff': (lc.recorded_fx_diff or 0.0) + fx_diff,
        })
        lc.message_post(
            body=_('LC Settlement posted (<b>%s</b>): Settled %s BDT | Margin Used: %s | LTR Loan: %s | FX Diff: %s')
            % (move.name, settled_bdt, margin_used, ltr_amount, fx_diff)
        )
        return {'type': 'ir.actions.act_window_close'}
