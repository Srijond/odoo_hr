from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    export_btb_limit_percent = fields.Float(
        string='Default BTB Limit (%)',
        default=75.0,
        help='Share of an Export LC that may be used to open back-to-back import LCs.',
    )
    export_realization_days = fields.Integer(
        string='Realization Period (Days)',
        default=120,
        help='Days after shipment within which the export proceeds must be received.',
    )
    export_incentive_claim_days = fields.Integer(
        string='Incentive Claim Period (Days)',
        default=180,
        help='Days after realization within which a cash incentive must be claimed.',
    )
    export_rex_number = fields.Char(
        string='REX No.', help='Registered Exporter number printed in the origin declaration for the EU.')
    export_bill_purchase_account_id = fields.Many2one(
        'account.account',
        string='Bill Purchase (FDBP) Loan Account',
        domain="[('account_type', 'in', ('liability_current', 'liability_non_current'))]",
    )
    export_incentive_receivable_account_id = fields.Many2one(
        'account.account',
        string='Cash Incentive Receivable Account',
        domain="[('account_type', '=', 'asset_current')]",
    )
    export_incentive_income_account_id = fields.Many2one(
        'account.account',
        string='Cash Incentive Income Account',
        domain="[('account_type', 'in', ('income', 'income_other'))]",
    )
    export_short_realization_account_id = fields.Many2one(
        'account.account',
        string='Short Realization Account',
        domain="[('account_type', 'in', ('expense', 'expense_other', 'expense_direct_cost'))]",
    )
    export_commission_account_id = fields.Many2one(
        'account.account',
        string='Export Commission Account',
        domain="[('account_type', 'in', ('expense', 'expense_other', 'expense_direct_cost'))]",
    )
