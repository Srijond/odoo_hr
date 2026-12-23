from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    export_btb_limit_percent = fields.Float(related='company_id.export_btb_limit_percent', readonly=False)
    export_realization_days = fields.Integer(related='company_id.export_realization_days', readonly=False)
    export_incentive_claim_days = fields.Integer(related='company_id.export_incentive_claim_days', readonly=False)
    export_rex_number = fields.Char(related='company_id.export_rex_number', readonly=False)
    export_bill_purchase_account_id = fields.Many2one(
        related='company_id.export_bill_purchase_account_id', readonly=False)
    export_incentive_receivable_account_id = fields.Many2one(
        related='company_id.export_incentive_receivable_account_id', readonly=False)
    export_incentive_income_account_id = fields.Many2one(
        related='company_id.export_incentive_income_account_id', readonly=False)
    export_short_realization_account_id = fields.Many2one(
        related='company_id.export_short_realization_account_id', readonly=False)
    export_commission_account_id = fields.Many2one(
        related='company_id.export_commission_account_id', readonly=False)

    @api.model
    def _get_lc_account_specs(self):
        return super()._get_lc_account_specs() + [
            ('export_incentive_receivable_account_id', '114500', 'Cash Incentive Receivable', 'asset_current'),
            ('export_bill_purchase_account_id', '214200', 'Export Bill Purchase Loan (FDBP)', 'liability_current'),
            ('export_incentive_income_account_id', '421100', 'Export Cash Incentive Income', 'income_other'),
            ('export_short_realization_account_id', '614200', 'Export Short Realization', 'expense'),
            ('export_commission_account_id', '614300', 'Export Commission', 'expense'),
        ]

    def action_auto_setup_lc_accounts(self):
        action = super().action_auto_setup_lc_accounts()
        self._setup_export_realization_heads()
        return action

    def _setup_export_realization_heads(self):
        """Give every standard realization head an account; accounts chosen by the user are kept."""
        company = self.company_id or self.env.company
        bank_journal = self.env['account.journal'].search(
            [('type', '=', 'bank'), ('company_id', '=', company.id)], limit=1)
        accounts = {
            'head_bdt_account': bank_journal.default_account_id,
            'head_bill_purchase': company.export_bill_purchase_account_id,
            'head_bank_charge': company.lc_bank_charges_account_id,
            'head_commission': company.export_commission_account_id,
            'head_source_tax': company.lc_ait_receivable_account_id,
            'head_short_realization': company.export_short_realization_account_id,
        }
        for xmlid, journal_name, journal_code in (
            ('head_erq', 'ERQ Account', 'ERQ'),
            ('head_btb_fund', 'BTB Payment Fund', 'BTBF'),
        ):
            head = self.env.ref(f'srijon_export_lc.{xmlid}', raise_if_not_found=False)
            if head and not head.with_company(company).account_id:
                accounts[xmlid] = self._get_or_create_bank_journal(company, journal_name, journal_code).default_account_id
        for xmlid, account in accounts.items():
            head = self.env.ref(f'srijon_export_lc.{xmlid}', raise_if_not_found=False)
            if head and account and not head.with_company(company).account_id:
                head.with_company(company).account_id = account

    @api.model
    def _get_or_create_bank_journal(self, company, name, code):
        """ERQ and BTB fund are bank journals, so import LCs can be paid from them directly."""
        Journal = self.env['account.journal'].with_company(company)
        return Journal.search(
            [('company_id', '=', company.id), ('code', '=', code)], limit=1
        ) or Journal.create({'name': name, 'code': code, 'type': 'bank', 'company_id': company.id})
