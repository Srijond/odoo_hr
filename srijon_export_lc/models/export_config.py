from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

EXPORT_TYPES = [
    ('direct', 'Direct Export (Foreign Buyer)'),
    ('deemed', 'Deemed Export (Local Garments / EPZ)'),
]


class ExportRealizationHead(models.Model):
    """Where the bank puts the export proceeds: BDT account, ERQ, BTB fund, charges, tax, short payment..."""

    _name = 'export.realization.head'
    _description = 'Export Realization Head'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(
        [
            ('bank', 'Bank Account'),
            ('bill_purchase', 'Bill Purchase (FDBP) Repayment'),
            ('charge', 'Charge / Commission'),
            ('tax', 'Source Tax'),
            ('short', 'Short Realization'),
        ],
        required=True,
        default='bank',
    )
    default_percent = fields.Float(
        string='Default Share (%)',
        help='Share of the realized amount proposed on a new realization.',
    )
    is_remainder = fields.Boolean(
        string='Receives the Remainder',
        help='The amount left after all other heads goes here, normally the BDT current account.',
    )
    account_id = fields.Many2one('account.account', string='Account', company_dependent=True)
    active = fields.Boolean(default=True)

    @api.constrains('default_percent')
    def _check_default_percent(self):
        for head in self:
            if not 0 <= head.default_percent <= 100:
                raise ValidationError(_('The default share must be between 0 and 100.'))


class ExportIncentiveScheme(models.Model):
    """Cash incentive rate; Bangladesh Bank revises these by circular, so rates are data and not code."""

    _name = 'export.incentive.scheme'
    _description = 'Cash Incentive Scheme'
    _order = 'date_from desc, id desc'

    name = fields.Char(required=True)
    rate_percent = fields.Float(string='Rate (%)', required=True)
    tax_percent = fields.Float(string='Source Tax (%)', help='Tax the bank deducts when it pays the incentive.')
    circular_number = fields.Char(string='Circular No.')
    date_from = fields.Date(string='Shipments From')
    date_to = fields.Date(string='Shipments To')
    active = fields.Boolean(default=True)

    @api.constrains('rate_percent', 'tax_percent', 'date_from', 'date_to')
    def _check_scheme(self):
        for scheme in self:
            if not (0 < scheme.rate_percent <= 100 and 0 <= scheme.tax_percent <= 100):
                raise ValidationError(_('The incentive rate and the tax rate must be between 0 and 100.'))
            if scheme.date_from and scheme.date_to and scheme.date_to < scheme.date_from:
                raise ValidationError(_('The scheme cannot end before it starts.'))


class ExportDocumentTemplate(models.Model):
    """Documents the bank asks for; copied to every new shipment of the same export type."""

    _name = 'export.document.template'
    _description = 'Export Document Template'
    _order = 'export_type, sequence, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    export_type = fields.Selection(EXPORT_TYPES, required=True, default='direct')
    original_count = fields.Integer(string='Originals', default=1)
    copy_count = fields.Integer(string='Copies', default=0)
    is_required = fields.Boolean(string='Required', default=True)
    is_always_included = fields.Boolean(
        string='Always Include',
        help='Also ask for this document when the LC has its own document list, e.g. the EXP form.',
    )
    active = fields.Boolean(default=True)

    def _prepare_document_vals(self):
        self.ensure_one()
        return {
            'sequence': self.sequence,
            'name': self.name,
            'original_count': self.original_count,
            'copy_count': self.copy_count,
            'is_required': self.is_required,
        }
