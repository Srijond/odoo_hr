from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class LcApplication(models.Model):
    _inherit = 'lc.application'

    export_lc_id = fields.Many2one(
        'export.lc', string='Against Export LC (Back-to-Back)', copy=False, index='btree_not_null',
        ondelete='restrict', tracking=True, domain="[('state', '=', 'opened'), ('company_id', '=', company_id)]",
    )

    def _get_btb_amount(self, currency):
        """Amount of the Export LC limit used by this LC, in the currency of the Export LC."""
        self.ensure_one()
        if self.state in ('draft', 'cancelled'):
            return 0.0
        amount = self.shipped_amount if self.state == 'closed' else self.lc_amount
        if self.currency_id == currency:
            return amount
        return self.currency_id._convert(
            amount, currency, self.company_id, self.issue_date or self.application_date)

    @api.constrains('export_lc_id', 'lc_amount', 'currency_id', 'state', 'company_id')
    def _check_export_lc(self):
        for lc in self.filtered('export_lc_id'):
            export_lc = lc.export_lc_id
            if lc.company_id != export_lc.company_id:
                raise ValidationError(_('The Export LC belongs to another company.'))
            if lc.state in ('submitted', 'opened') and export_lc.state != 'opened':
                raise ValidationError(_('%s must be active to open a back-to-back LC.', export_lc.display_name))
        self.export_lc_id._check_btb_limit()
