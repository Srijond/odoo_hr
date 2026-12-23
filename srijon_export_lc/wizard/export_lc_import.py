import base64
import re

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from odoo.addons.lc_flow.doc_extract import ExtractError, extract, split_required_documents

PARTIAL_SHIPMENTS = {'allowed': 'allowed', 'not_allowed': 'not_allowed'}
# "Partial shipment is allowed but not within one order"
SPLIT_ORDER_PATTERN = re.compile(r'NOT\s+(?:ALLOWED\s+)?WITHIN\s+(?:ONE|AN|A|THE\s+SAME|SAME)\s+ORDER', re.I)


class ExportLcImport(models.TransientModel):
    """Read the LC received from the bank (MT700), let the user review it, then fill the Export LC."""

    _name = 'export.lc.import'
    _description = 'Fill Export LC from File'

    export_lc_id = fields.Many2one('export.lc', readonly=True)
    lc_file = fields.Binary(string='LC File', attachment=False)
    lc_filename = fields.Char()
    is_read = fields.Boolean()
    warning_text = fields.Text(readonly=True)

    buyer_name = fields.Char(string='Buyer in the LC', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Buyer')
    lc_number = fields.Char(string='Export LC No.')
    currency_id = fields.Many2one('res.currency')
    lc_amount = fields.Monetary(string='Amount')
    tolerance_percent = fields.Float(string='Tolerance (%)')
    lc_type_id = fields.Many2one('lc.type', string='LC Type')
    issue_date = fields.Date()
    latest_shipment_date = fields.Date()
    expiry_date = fields.Date()
    presentation_days = fields.Integer(string='Present Documents Within (Days)', default=21)
    partial_shipment = fields.Selection(
        selection=lambda self: self.env['export.lc']._fields['partial_shipment']._description_selection(self.env))
    allow_transshipment = fields.Boolean(default=True)
    incoterm_id = fields.Many2one('account.incoterms', string='Incoterm')
    final_destination = fields.Char()
    transport_issuer = fields.Char(string='B/L or AWB Issued By')
    transport_consignee = fields.Char(string='Consignee on B/L or AWB')
    notes = fields.Text(string='Terms & Conditions')
    sale_order_ids = fields.Many2many(
        'sale.order', string='Sales Orders',
        domain="[('export_lc_id', '=', False), ('state', '!=', 'cancel'), ('currency_id', '=', currency_id),"
               " ('partner_id', 'child_of', partner_id)]",
    )
    document_ids = fields.One2many('export.lc.import.document', 'import_id', string='Required Documents')

    # ------------------------------------------------------------------ reading
    @api.onchange('lc_file')
    def _onchange_lc_file(self):
        if not self.lc_file:
            self.is_read = False
            self.warning_text = False
            return
        try:
            result = extract(self._get_file_content(), self.lc_filename or 'lc.pdf', doc_type='lc')
        except ExtractError as error:
            self.is_read = False
            self.warning_text = str(error)
            return
        values = {key: field['value'] for key, field in result['fields'].items()}
        if not values.get('lc_number') and not values.get('amount'):
            self.is_read = False
            self.warning_text = _('This file does not look like an LC (MT700). Choose the LC PDF from your bank.')
            return
        self.update(self._prepare_import_vals(values))
        self.is_read = True
        orders = self._find_sale_orders(values.get('goods_description'))
        self.sale_order_ids = orders.filtered(lambda order: order.currency_id == self.currency_id)
        self.warning_text = '\n'.join(self._get_warnings(result, values, orders - self.sale_order_ids._origin)) or False

    @api.onchange('partner_id', 'currency_id')
    def _onchange_partner_id(self):
        """Orders proposed for another buyer or currency must not stay selected."""
        buyer = self.partner_id.commercial_partner_id
        self.sale_order_ids = self.sale_order_ids.filtered(
            lambda order: order.partner_id.commercial_partner_id == buyer and order.currency_id == self.currency_id)

    def _get_file_content(self):
        value = self.lc_file
        if hasattr(value, 'content'):
            return value.content
        return base64.b64decode(value)

    def _prepare_import_vals(self, values):
        documents = values.get('required_documents') or ''
        drafts = values.get('drafts') or ''
        usance_match = re.search(r'(\d{1,3})\s*DAYS', drafts, re.I)
        return {
            'buyer_name': values.get('applicant'),
            'partner_id': self.export_lc_id.partner_id or self._find_partner(values.get('applicant')),
            'lc_number': values.get('lc_number'),
            'currency_id': self.env['res.currency'].search([('name', '=', values.get('currency'))], limit=1),
            'lc_amount': values.get('amount') or 0.0,
            'tolerance_percent': self._parse_tolerance(values.get('tolerance')),
            'lc_type_id': self._find_lc_type(int(usance_match.group(1)) if usance_match else 0),
            'issue_date': values.get('issue_date'),
            'latest_shipment_date': values.get('latest_shipment_date'),
            'expiry_date': values.get('expiry_date'),
            'presentation_days': values.get('presentation_days') or 21,
            'partial_shipment': self._parse_partial_shipment(values),
            'allow_transshipment': values.get('transhipment') != 'not_allowed',
            'incoterm_id': self.env['account.incoterms'].search(
                [('code', '=', values.get('incoterm') or False)], limit=1),
            'final_destination': ' '.join((values.get('port_of_discharge') or '').split()),
            'transport_issuer': self._parse_transport_issuer(documents),
            'transport_consignee': self._parse_consignee(documents),
            'notes': '\n\n'.join(
                f'{title}\n{values[key]}' for title, key in (
                    (_('GOODS'), 'goods_description'), (_('CONDITIONS'), 'conditions'), (_('CHARGES'), 'charges'),
                ) if values.get(key)),
            'document_ids': [Command.clear()] + [
                Command.create({'sequence': index * 10, **document})
                for index, document in enumerate(self._prepare_documents(documents, drafts), start=1)
            ],
        }

    @api.model
    def _prepare_documents(self, documents, drafts):
        """Documents of field 46A, plus the bill of exchange when field 42C asks for drafts."""
        vals_list = split_required_documents(documents)
        if drafts and not any(vals['name'] == 'Bill of Exchange' for vals in vals_list):
            vals_list.append({'name': 'Bill of Exchange', 'original_count': 2, 'copy_count': 0, 'clause': drafts})
        return vals_list

    @api.model
    def _parse_tolerance(self, tolerance):
        """'05/05' is 5%; with different limits the lower one is safe."""
        limits = [int(limit) for limit in re.findall(r'\d+', tolerance or '')]
        return min(limits) if limits else 0

    @api.model
    def _parse_partial_shipment(self, values):
        if SPLIT_ORDER_PATTERN.search(values.get('conditions') or ''):
            return 'per_order'
        return PARTIAL_SHIPMENTS.get(values.get('partial_shipment'), False)

    @api.model
    def _parse_transport_issuer(self, documents):
        """'AIRWAYBILL ... ISSUED BY <forwarder>' of the transport document only."""
        for document in split_required_documents(documents):
            if document['name'] in ('Air Waybill', 'Bill of Lading', 'Cargo Receipt'):
                match = re.search(r'ISSUED BY\s*:?\s*\n?([^\n,]+)', document['clause'], re.I)
                if match:
                    return match.group(1).strip()
        return False

    @api.model
    def _parse_consignee(self, documents):
        match = re.search(r'CONSIGNEE\s*:\s*([^,\n]+)', documents, re.I)
        return match.group(1).strip() if match else False

    # ------------------------------------------------------------------ matching with existing records
    @api.model
    def _find_partner(self, name):
        if not name:
            return self.env['res.partner']
        return self.env['res.partner'].search([('name', '=ilike', name), ('parent_id', '=', False)], limit=1)

    @api.model
    def _find_lc_type(self, usance_days):
        lc_types = self.env['lc.type'].search([('payment_timing', '=', 'usance' if usance_days else 'sight')])
        return lc_types.filtered(lambda lc_type: lc_type.default_usance_days == usance_days)[:1] or lc_types[:1]

    def _find_sale_orders(self, goods_description):
        """Open orders of the buyer whose PO number is written in the goods description."""
        if not (self.partner_id and goods_description):
            return self.env['sale.order']
        words = set(re.findall(r'[\w/\-]+', goods_description))
        return self.env['sale.order'].search(
            Domain('client_order_ref', 'in', list(words))
            & Domain('export_lc_id', '=', False)
            & Domain('state', '!=', 'cancel')
            & Domain('partner_id', 'child_of', self.partner_id.commercial_partner_id.id)
            & Domain('company_id', '=', self._get_company().id)
        )

    def _get_company(self):
        return self.export_lc_id.company_id or self.env.company

    def _get_warnings(self, result, values, other_currency_orders):
        warnings = []
        if result['scanned']:
            warnings.append(_('This is a scanned file. Compare every value with the paper LC.'))
        if values.get('currency') and not self.currency_id:
            warnings.append(_('%s is not active. Activate it in Accounting > Currencies first.', values['currency']))
        company = self._get_company()
        if self.currency_id and self.currency_id != company.currency_id and not self.currency_id.rate_ids:
            warnings.append(_('%s has no exchange rate. Enter it in Accounting > Currencies.', self.currency_id.name))
        if other_currency_orders:
            warnings.append(_(
                'Not linked, because the currency is not %(currency)s: %(orders)s.',
                currency=self.currency_id.name or values.get('currency'),
                orders=', '.join(
                    f'{order.name} ({order.client_order_ref}, {order.currency_id.name})'
                    for order in other_currency_orders)))
        beneficiary = values.get('beneficiary')
        if beneficiary and not self._is_same_company_name(beneficiary, company.name):
            warnings.append(_(
                'The LC is in favour of "%(beneficiary)s", but your company is "%(company)s".',
                beneficiary=beneficiary, company=company.name))
        if self.expiry_date and self.expiry_date < fields.Date.context_today(self):
            warnings.append(_('This LC has already expired.'))
        if not self.partial_shipment:
            warnings.append(_('The partial shipment condition is not clear. Read the conditions and select it.'))
        return warnings

    @api.model
    def _is_same_company_name(self, name, other_name):
        """'Sample Dress Ltd.' and 'SAMPLE DRESS LIMITED' are the same company."""
        def normalize(text):
            return re.sub(r'\W+|\b(?:ltd|limited|plc|pvt|private)\b', '', text.lower())
        return normalize(name) == normalize(other_name)

    # ------------------------------------------------------------------ result
    def action_apply(self):
        """Create the Export LC, or complete the draft it was opened from, and keep the file on it."""
        self.ensure_one()
        lc = self.export_lc_id
        if lc:
            lc._ensure_state('draft', _('fill from the LC file'))
            if lc.sale_order_ids and lc.currency_id != self.currency_id:
                raise UserError(_('The linked orders are in %s. Correct the currency first.', lc.currency_id.name))
            lc.write(self._prepare_export_lc_vals())
        else:
            lc = self.env['export.lc'].create(self._prepare_export_lc_vals())
        self.sale_order_ids.export_lc_id = lc
        lc.message_post(
            body=_('Filled from the LC file.'),
            attachments=[(self.lc_filename or 'LC.pdf', self._get_file_content())],
        )
        return lc._get_records_action(name=_('Export LC'))

    def _prepare_export_lc_vals(self):
        self.ensure_one()
        company = self._get_company()
        country = self.partner_id.commercial_partner_id.country_id
        vals = {
            'document_type': 'export_lc',
            'partner_id': self.partner_id.id,
            'currency_id': self.currency_id.id,
            'lc_type_id': self.lc_type_id.id,
            'incoterm_id': self.incoterm_id.id,
            'document_requirement_ids': [Command.clear()] + [
                Command.create({
                    'sequence': document.sequence, 'name': document.name, 'clause': document.clause,
                    'original_count': document.original_count, 'copy_count': document.copy_count,
                })
                for document in self.document_ids
            ],
            **{name: self[name] for name in (
                'lc_number', 'lc_amount', 'tolerance_percent', 'issue_date', 'latest_shipment_date', 'expiry_date',
                'presentation_days', 'partial_shipment', 'allow_transshipment', 'final_destination',
                'transport_issuer', 'transport_consignee', 'notes',
            )},
        }
        if not self.export_lc_id:
            vals.update(
                company_id=company.id,
                export_type='deemed' if country and country == company.country_id else 'direct',
                btb_limit_percent=company.export_btb_limit_percent,
            )
        return vals


class ExportLcImportDocument(models.TransientModel):
    _name = 'export.lc.import.document'
    _description = 'Document Read from LC File'
    _order = 'sequence, id'

    import_id = fields.Many2one('export.lc.import', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Document', required=True)
    original_count = fields.Integer(string='Originals', default=1)
    copy_count = fields.Integer(string='Copies')
    clause = fields.Text(string='LC Wording')
