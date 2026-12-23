import re

from odoo import _, api, fields, models
from odoo.tools import format_date

CHECK_STATUSES = ('mismatch', 'missing', 'match')
# Scales differ a little: accept 1% or 1 kg between two documents.
WEIGHT_TOLERANCE_PERCENT = 1.0
WEIGHT_TOLERANCE_KG = 1.0


def _normalize(text):
    """Compare names and numbers without case, spaces and punctuation."""
    return re.sub(r'\W+', '', text or '').lower()


class ExportShipment(models.Model):
    """Compares the documents of a shipment with each other and with the LC before the bank does."""

    _inherit = 'export.shipment'

    document_check_html = fields.Html(compute='_compute_document_check', sanitize=False)
    discrepancy_count = fields.Integer(compute='_compute_document_check')

    @api.depends(lambda self: self._get_document_check_fields())
    def _compute_document_check(self):
        for shipment in self:
            checks = shipment._get_document_checks()
            counts = {status: sum(check['status'] == status for check in checks) for status in CHECK_STATUSES}
            shipment.discrepancy_count = counts['mismatch']
            shipment.document_check_html = self.env['ir.qweb']._render(
                'srijon_export_lc.shipment_document_check', {'checks': checks, 'counts': counts})

    @api.model
    def _get_document_check_fields(self):
        return (
            'state', 'currency_id', 'export_type', 'amount_total', 'total_cartons', 'total_gross_weight', 'pod_id',
            'forwarder_id', 'shipment_date', 'presentation_deadline', 'submission_id.submission_date',
            'submission_id.state', 'exp_date', 'exp_amount', 'shipping_bill_date', 'shipping_bill_amount',
            'shipping_bill_gross_weight', 'shipping_bill_ud_number', 'transport_consignee',
            'transport_destination_id', 'transport_cartons', 'transport_gross_weight', 'rex_origin_criterion',
            'company_id.export_rex_number', 'export_lc_id.transport_issuer', 'export_lc_id.transport_consignee',
            'export_lc_id.is_rex_declaration', 'export_lc_id.ud_ids.ud_number', 'export_lc_id.ud_ids.state', 'export_lc_id.ud_ids.latest_shipment_date',
        )

    def _get_document_checks(self):
        """List of {'label', 'found', 'expected', 'status', 'advice'}, problems first."""
        self.ensure_one()
        checks = [
            *(self._get_customs_checks() if self.export_type == 'direct' else ()),
            *self._get_transport_checks(),
            *self._get_deadline_checks(),
            *self._get_rex_checks(),
        ]
        return sorted(checks, key=lambda check: CHECK_STATUSES.index(check['status']))

    def _get_discrepancy_messages(self):
        return [
            _('%(shipment)s, %(label)s: %(found)s instead of %(expected)s',
              shipment=shipment.display_name, label=check['label'], found=check['found'], expected=check['expected'])
            for shipment in self
            for check in shipment._get_document_checks() if check['status'] == 'mismatch'
        ]

    # ------------------------------------------------------------------ groups of checks
    def _get_customs_checks(self):
        checks = [
            self._check_amount(_('EXP value'), self.exp_amount),
            self._check_amount(_('Shipping bill value'), self.shipping_bill_amount),
            self._check_weight(_('Shipping bill gross weight'), self.shipping_bill_gross_weight),
            self._check_not_after_shipment(_('EXP date'), self.exp_date),
            self._check_not_after_shipment(_('Shipping bill date'), self.shipping_bill_date),
        ]
        declarations = self.export_lc_id.ud_ids.filtered(lambda ud: ud.state == 'approved')
        ud_numbers = declarations.mapped('ud_number')
        if ud_numbers:
            checks.append(self._check_text(
                _('UD No. on shipping bill'), self.shipping_bill_ud_number, ud_numbers,
                _('Use the UD of this LC, or register this UD on the LC.')))
        ud_dates = declarations.filtered('latest_shipment_date').mapped('latest_shipment_date')
        if ud_dates:
            checks.append(self._make_check(
                _('Shipment date under the UD'), self.shipment_date and format_date(self.env, self.shipment_date),
                _('by %s', format_date(self.env, max(ud_dates))),
                bool(self.shipment_date) and self.shipment_date <= max(ud_dates),
                _('Get a UD amendment that extends the shipment date.')))
        return checks

    def _get_transport_checks(self):
        lc = self.export_lc_id
        checks = [self._check_weight(_('B/L or AWB gross weight'), self.transport_gross_weight)]
        if self.total_cartons:
            checks.append(self._make_check(
                _('B/L or AWB cartons'), self.transport_cartons, self.total_cartons,
                self.transport_cartons == self.total_cartons, _('Compare with the packing list.')))
        if self.pod_id:
            checks.append(self._make_check(
                _('B/L or AWB destination'), self.transport_destination_id.name, self.pod_id.name,
                self.transport_destination_id == self.pod_id,
                _('Print the same port on the invoice and the B/L or AWB.')))
        if lc.transport_consignee:
            checks.append(self._check_text(
                _('Consignee'), self.transport_consignee, [lc.transport_consignee],
                _('Ask the forwarder to correct it, or the buyer for an amendment.')))
        if lc.transport_issuer:
            checks.append(self._check_text(
                _('B/L or AWB issued by'), self.forwarder_id.name, [lc.transport_issuer],
                _('The LC names the forwarder. Ask the buyer for an amendment.')))
        return checks

    def _get_deadline_checks(self):
        """Late presentation: against the submission date, or today while nothing was submitted."""
        if not self.presentation_deadline or self.state not in ('shipped', 'submitted'):
            return []
        date = self.submission_id.submission_date or fields.Date.context_today(self)
        return [self._make_check(
            _('Documents to the bank'), format_date(self.env, date),
            _('by %s', format_date(self.env, self.presentation_deadline)),
            date <= self.presentation_deadline, _('Ask the buyer to accept the late documents.'))]

    def _get_rex_checks(self):
        if not self.export_lc_id.is_rex_declaration:
            return []
        return [
            self._make_check(
                _('REX No.'), self.company_id.export_rex_number or _('not set'), _('required'), bool(self.company_id.export_rex_number),
                _('Enter it in Settings > Export LC Rules.')),
            self._make_check(
                _('REX origin criterion'), self.rex_origin_criterion or _('not set'), _('required'), bool(self.rex_origin_criterion),
                _('Enter the HS Code on the invoice lines.')),
        ]

    # ------------------------------------------------------------------ single checks
    @api.model
    def _make_check(self, label, found, expected, is_match, advice):
        status = 'missing' if not found else 'match' if is_match else 'mismatch'
        return {
            'label': label, 'found': found or '', 'expected': expected, 'status': status,
            'advice': advice if status == 'mismatch' else '',
        }

    def _check_amount(self, label, amount):
        return self._make_check(
            label, amount and self.currency_id.format(amount), self.currency_id.format(self.amount_total),
            self.currency_id.compare_amounts(amount, self.amount_total) == 0,
            _('Compare with the commercial invoice.'))

    def _check_weight(self, label, weight):
        expected = self.total_gross_weight
        tolerance = max(WEIGHT_TOLERANCE_KG, expected * WEIGHT_TOLERANCE_PERCENT / 100)
        # Without a weight on the packing list there is nothing to compare with yet.
        return self._make_check(
            label, expected and weight and f'{weight:,.2f} kg',
            f'{expected:,.2f} kg' if expected else _('packing list weight'),
            abs(weight - expected) <= tolerance, _('Compare with the packing list.'))

    def _check_not_after_shipment(self, label, date):
        return self._make_check(
            label, date and self.shipment_date and format_date(self.env, date),
            _('not after %s', format_date(self.env, self.shipment_date)) if self.shipment_date else _('shipment date'),
            bool(date and self.shipment_date and date <= self.shipment_date),
            _('Customs papers must be older than the shipment.'))

    def _check_text(self, label, found, expected_values, advice):
        return self._make_check(
            label, found, ' / '.join(expected_values),
            _normalize(found) in {_normalize(value) for value in expected_values}, advice)
