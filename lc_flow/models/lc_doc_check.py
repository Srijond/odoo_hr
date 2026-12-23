import base64
import json
import logging
from difflib import SequenceMatcher

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..doc_extract import (
    SWIFT_FIELD_LABELS, ExtractError, compare_spec, extract, extract_spec, format_hs, normalize_hs, parse_date,
    parse_number, text_key,
)

_logger = logging.getLogger(__name__)

DOC_CHECK_TYPES = [
    ('pi', 'Proforma Invoice (PI)'),
    ('ci', 'Commercial Invoice (CI)'),
    ('pl', 'Packing List (PL)'),
    ('challan', 'Delivery Challan'),
    ('be', 'Bill of Entry (B/E)'),
    ('bl_awb', 'Bill of Lading / AWB'),
    ('lc', 'Letter of Credit (MT700)'),
    ('lc_amend', 'LC Amendment (MT707)'),
    ('other', 'Other Document'),
]
# Document types checked through key values ("Values to Confirm") instead of item lines.
FIELD_SPECS = {
    'lc': [
        ('lc_number', 'char'), ('issue_date', 'date'), ('expiry_date', 'date'),
        ('latest_shipment_date', 'date'), ('currency', 'char'), ('amount', 'float'),
        ('tolerance', 'char'), ('partial_shipment', 'choice'), ('transhipment', 'choice'),
        ('pi_refs', 'char'), ('goods_total', 'float'), ('hs_codes', 'char'), ('bin', 'char'),
        ('export_lc', 'char'),
    ],
    'lc_amend': [
        ('lc_number', 'char'), ('amendment_number', 'char'), ('amendment_date', 'date'),
        ('expiry_date', 'date'), ('latest_shipment_date', 'date'), ('amount', 'float'),
    ],
    'be': [
        ('be_number', 'char'), ('be_date', 'date'), ('lc_number', 'char'), ('hs_codes', 'char'),
        ('assessable_value', 'float'), ('total_duty', 'float'),
    ],
}
EXTRA_FIELD_LABELS = {
    'be_number': 'B/E Number',
    'be_date': 'B/E Date',
    'assessable_value': 'Assessable Value (BDT)',
    'total_duty': 'Total Duty & Taxes (BDT)',
}
FIELD_HELP = {
    'date': 'YYYY-MM-DD or DD/MM/YYYY',
    'float': 'number, e.g. 1169.44',
    'choice': 'allowed / not_allowed / conditional',
    'char': '',
}
# Display / comparison order in the Discrepancy Matrix.
DOC_TYPE_ORDER = {code: index for index, (code, _label) in enumerate(DOC_CHECK_TYPES)}
# Mapping to the existing trade-document checklist (lc.document.document_type).
LC_DOCUMENT_TYPE_MAP = {'pi': 'pi', 'ci': 'ci', 'pl': 'pl', 'be': 'be', 'bl_awb': 'bl_awb'}  # lc/lc_amend -> other
# Engine doc types that map to a DOC_CHECK_TYPES key (others fall back to 'other').
ENGINE_TYPE_MAP = {'pi': 'pi', 'ci': 'ci', 'pl': 'pl', 'challan': 'challan', 'be': 'be', 'bl_awb': 'bl_awb',
                   'lc': 'lc', 'lc_amend': 'lc_amend'}

MATCH_THRESHOLD = 0.62


class LcDocTemplate(models.Model):
    """Supplier / document-type specific extraction rules (JSON merged over the engine defaults)."""

    _name = 'lc.doc.template'
    _description = 'Document Extraction Template'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    partner_id = fields.Many2one(
        'res.partner',
        string='Supplier',
        help='Leave empty to use this template for every supplier.',
    )
    document_type = fields.Selection(
        DOC_CHECK_TYPES,
        string='Document Type',
        help='Leave empty to use this template for every document type.',
    )
    config_json = fields.Text(
        string='Rules (JSON)',
        default='{}',
        help='Overrides of the built-in extraction rules. Example:\n'
             '{"columns": {"qty": ["qty", "order qty"]}, "stop_keywords": ["total"], '
             '"ignore_patterns": ["^works\\\\b"], "column_boundaries": {"qty": [380, 440]}}',
    )
    notes = fields.Text()
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)

    @api.constrains('config_json')
    def _check_config_json(self):
        for rec in self:
            try:
                value = json.loads(rec.config_json or '{}')
            except ValueError as exc:
                raise ValidationError(_('Template "%(name)s" has invalid JSON: %(err)s', name=rec.name, err=exc)) from exc
            if not isinstance(value, dict):
                raise ValidationError(_('Template rules must be a JSON object ({...}).'))

    def get_config(self):
        self.ensure_one()
        return json.loads(self.config_json or '{}')

    @api.model
    def _find_template(self, partner, doc_type):
        """Most specific active template: supplier+type, supplier, type, generic."""
        candidates = self.search([
            ('partner_id', 'in', [partner.commercial_partner_id.id if partner else False, False]),
            ('document_type', 'in', [doc_type or False, False]),
            ('company_id', 'in', [self.env.company.id, False]),
        ])

        def score(tpl):
            return (bool(tpl.partner_id) * 2) + bool(tpl.document_type)

        return candidates.sorted(lambda t: (-score(t), t.sequence, t.id))[:1]


class LcProductAlias(models.Model):
    """Learned mapping 'text printed on supplier documents' -> product (filled by manual matches)."""

    _name = 'lc.product.alias'
    _description = 'Supplier Document Product Alias'
    _order = 'last_used desc, id desc'
    _rec_name = 'text_key'

    partner_id = fields.Many2one('res.partner', string='Supplier', index=True, ondelete='cascade')
    text_key = fields.Char(string='Document Text', required=True, index=True)
    spec_key = fields.Char(string='Size / Spec Key', index=True)
    product_id = fields.Many2one('product.product', string='Product', required=True, ondelete='cascade')
    hs_code = fields.Char(string='HS Code')
    use_count = fields.Integer(default=1)
    last_used = fields.Datetime(default=fields.Datetime.now)

    _alias_unique = models.Constraint(
        'unique(partner_id, text_key, spec_key)',
        'This document text is already mapped for this supplier.',
    )

    @api.model
    def _learn(self, partner, description, spec, product, hs_code=False):
        key = text_key(description)
        if not key or not product:
            return
        partner_id = partner.commercial_partner_id.id if partner else False
        alias = self.search([('partner_id', '=', partner_id), ('text_key', '=', key),
                             ('spec_key', '=', spec or False)], limit=1)
        vals = {'product_id': product.id, 'hs_code': hs_code or False, 'last_used': fields.Datetime.now()}
        if alias:
            vals['use_count'] = alias.use_count + 1
            alias.write(vals)
        else:
            self.create(dict(vals, partner_id=partner_id, text_key=key, spec_key=spec or False))


class LcDocImport(models.Model):
    """An uploaded trade document (PDF / Excel) and its extracted item lines."""

    _name = 'lc.doc.import'
    _description = 'Document Check Upload'
    _inherit = ['mail.thread', 'lc.sequence.mixin']
    _order = 'lc_id, doc_type_order, doc_date, id'
    _sequence_code = 'lc.doc.import'

    lc_id = fields.Many2one('lc.application', string='Letter of Credit', required=True, index=True,
                            ondelete='cascade', tracking=True)
    shipment_id = fields.Many2one('lc.shipment', string='Shipment', index=True, ondelete='set null',
                                  domain="[('lc_id', '=', lc_id)]", tracking=True,
                                  help='Link CI / PL / B/E to the shipment they belong to (needed for partial shipments).')
    company_id = fields.Many2one(related='lc_id.company_id', store=True, readonly=True)
    partner_id = fields.Many2one(related='lc_id.partner_id', store=True, readonly=True, string='Supplier')
    document_type = fields.Selection(DOC_CHECK_TYPES, string='Document Type', required=True, default='ci',
                                     tracking=True)
    doc_type_order = fields.Integer(compute='_compute_doc_type_order', store=True)
    detected_type = fields.Char(string='Detected Type', readonly=True)
    file = fields.Binary(string='File', attachment=True, required=True)
    file_name = fields.Char(string='File Name')
    template_id = fields.Many2one('lc.doc.template', string='Extraction Template',
                                  help='Leave empty to pick the best template automatically.')
    state = fields.Selection([('draft', 'Uploaded'), ('done', 'Extracted'), ('error', 'Failed')],
                             default='draft', required=True, tracking=True)
    error_message = fields.Text(readonly=True)
    warning_text = fields.Text(string='Warnings', readonly=True)
    scanned = fields.Boolean(readonly=True)
    file_kind = fields.Char(readonly=True)

    doc_number = fields.Char(string='Document No.')
    doc_date = fields.Date(string='Document Date')
    doc_lc_number = fields.Char(string='LC No. on Document')
    doc_currency = fields.Char(string='Currency on Document')
    doc_bin = fields.Char(string='BIN on Document')
    doc_hs_codes = fields.Char(string='HS Codes in Header')
    goods_total = fields.Float(string='Goods Total (Document)', digits='Product Price')
    grand_total = fields.Float(string='Grand Total (Document)', digits='Product Price')
    charges_total = fields.Float(string='Charges (Document)', digits='Product Price')
    total_qty = fields.Float(string='Total Qty (Document)', digits='Product Unit')
    result_json = fields.Text(string='Raw Extraction Result', readonly=True, copy=False)

    line_ids = fields.One2many('lc.doc.import.line', 'import_id', string='Extracted Lines', copy=False)
    field_ids = fields.One2many('lc.doc.import.field', 'import_id', string='Values to Confirm', copy=False)
    uses_fields = fields.Boolean(compute='_compute_uses_fields')
    no_text = fields.Boolean(string='Image Only (No Text Layer)', readonly=True)
    needs_confirmation = fields.Boolean(compute='_compute_needs_confirmation', store=True,
                                        string='Needs Confirmation')
    line_count = fields.Integer(compute='_compute_counts')
    unmatched_count = fields.Integer(compute='_compute_counts')
    lc_document_id = fields.Many2one('lc.document', string='Checklist Document', readonly=True, copy=False)

    @api.depends('document_type')
    def _compute_doc_type_order(self):
        for rec in self:
            rec.doc_type_order = DOC_TYPE_ORDER.get(rec.document_type, 99)

    @api.depends('document_type')
    def _compute_uses_fields(self):
        for rec in self:
            rec.uses_fields = rec.document_type in FIELD_SPECS

    @api.depends('field_ids.confirmed', 'field_ids.value')
    def _compute_needs_confirmation(self):
        for rec in self:
            rec.needs_confirmation = bool(rec.field_ids.filtered(lambda f: f.value and not f.confirmed))

    @api.depends('line_ids.pi_line_id')
    def _compute_counts(self):
        for rec in self:
            rec.line_count = len(rec.line_ids)
            rec.unmatched_count = len(rec.line_ids.filtered(lambda l: not l.pi_line_id))

    @api.onchange('shipment_id')
    def _onchange_shipment_id(self):
        if self.shipment_id and not self.lc_id:
            self.lc_id = self.shipment_id.lc_id

    @api.constrains('shipment_id', 'lc_id')
    def _check_shipment_lc(self):
        for rec in self:
            if rec.shipment_id and rec.shipment_id.lc_id != rec.lc_id:
                raise ValidationError(_('The shipment must belong to the selected LC.'))

    # ------------------------------------------------------------------ API
    @api.model
    def create_and_extract(self, lc_id, shipment_id, document_type, file_name, file_b64):
        """Called by the Discrepancy Matrix upload: create the record and extract immediately."""
        lc = self.env['lc.application'].browse(int(lc_id)).exists()
        if not lc:
            raise UserError(_('LC not found.'))
        rec = self.create({
            'lc_id': lc.id,
            'shipment_id': int(shipment_id) if shipment_id else False,
            'document_type': document_type if document_type in DOC_TYPE_ORDER else 'other',
            'file_name': file_name,
            'file': file_b64,
        })
        rec._run_extraction(auto_type=not document_type or document_type == 'auto')
        return {'id': rec.id, 'state': rec.state, 'error': rec.error_message or False,
                'document_type': rec.document_type, 'line_count': rec.line_count}

    def action_extract(self):
        for rec in self:
            rec._run_extraction(auto_type=False)
        return True

    def action_rematch(self):
        for rec in self:
            rec._match_lines(keep_manual=True)
        return True

    def action_open_matrix(self):
        self.ensure_one()
        return self.lc_id.action_open_doc_check(shipment=self.shipment_id)

    # ------------------------------------------------------------ extraction
    def _run_extraction(self, auto_type=False):
        self.ensure_one()
        if not self.file:
            raise UserError(_('Please attach a file first.'))
        data = self._file_bytes()
        template = self.template_id or self.env['lc.doc.template']._find_template(self.partner_id, self.document_type)
        forced_type = None if auto_type or self.document_type == 'other' else self.document_type
        try:
            result = extract(data, self.file_name or 'document', template.get_config() if template else None,
                             doc_type=forced_type)
        except ExtractError as exc:
            self.write({'state': 'error', 'error_message': str(exc), 'line_ids': [(5, 0, 0)]})
            return False
        except Exception as exc:  # noqa: BLE001 - never crash the upload on a malformed file
            _logger.exception('LC document extraction failed for %s', self.file_name)
            self.write({'state': 'error', 'error_message': _('Unexpected error while reading the file: %s', exc),
                        'line_ids': [(5, 0, 0)]})
            return False

        header = result['header']
        summary = result['summary']
        detected = ENGINE_TYPE_MAP.get(result['detected_doc_type'])
        vals = {
            'state': 'done',
            'error_message': False,
            'detected_type': result['detected_doc_type'],
            'scanned': result['scanned'],
            'no_text': result.get('no_text', False),
            'file_kind': result['kind'],
            'warning_text': '\n'.join(result['warnings']) or False,
            'doc_number': header.get('doc_number') or False,
            'doc_date': header.get('doc_date_parsed') or False,
            'doc_lc_number': header.get('lc_number') or False,
            'doc_currency': header.get('currency') or False,
            'doc_bin': header.get('bin') or False,
            'doc_hs_codes': ', '.join(format_hs(c) for c in header.get('hs_codes') or []) or False,
            'goods_total': summary.get('goods_total') or summary.get('lines_total') or 0.0,
            'grand_total': summary.get('grand_total') or 0.0,
            'charges_total': summary.get('charges_total') or 0.0,
            'total_qty': summary.get('goods_total_qty') or summary.get('lines_qty') or 0.0,
            'result_json': json.dumps(result, default=str, indent=1)[:500000],
            'line_ids': [(5, 0, 0)] + [(0, 0, self._prepare_line_vals(index, row))
                                       for index, row in enumerate(result['lines'], start=1)],
        }
        if template and not self.template_id:
            vals['template_id'] = template.id
        if auto_type and detected:
            vals['document_type'] = detected
        elif result.get('doc_type') in ('lc', 'lc_amend') and self.document_type in ('other',):
            vals['document_type'] = result['doc_type']
        self.write(vals)
        self._load_fields(result.get('fields') or {}, scanned=result['scanned'])
        self._match_lines(keep_manual=False)
        self._sync_checklist_document()
        self.message_post(body=_(
            'Extracted %(count)s line(s) from %(file)s (type detected: %(type)s).',
            count=len(self.line_ids), file=self.file_name or '-', type=result['detected_doc_type'],
        ))
        return True

    # ------------------------------------------------------- values to confirm
    def _load_fields(self, extracted, scanned=False):
        """(Re)create the key-value list for LC / amendment / B/E documents."""
        self.ensure_one()
        specs = FIELD_SPECS.get(self.document_type)
        if not specs:
            self.field_ids.unlink()
            return
        commands = [(5, 0, 0)]
        for sequence, (key, kind) in enumerate(specs, start=1):
            found = extracted.get(key) or {}
            value = found.get('value')
            if isinstance(value, float):
                value = f'{value:.2f}'
            commands.append((0, 0, {
                'sequence': sequence,
                'key': key,
                'kind': kind,
                'label': SWIFT_FIELD_LABELS.get(key) or EXTRA_FIELD_LABELS.get(key) or key,
                'value': value or False,
                'raw_text': found.get('raw') or False,
                'ocr_fixed': bool(found.get('ocr_fixed')),
                'source': 'auto' if value else 'manual',
                # digital SWIFT text is trusted; anything from a scan must be confirmed by a person
                'confirmed': bool(value) and not scanned and not found.get('ocr_fixed'),
            }))
        self.with_context(lc_field_sync=True).write({'field_ids': commands})
        self._sync_header_from_fields()

    def _field_value(self, key, kind='char'):
        self.ensure_one()
        field = self.field_ids.filtered(lambda f: f.key == key)[:1]
        return field._typed_value() if field else None

    def _sync_header_from_fields(self):
        """Keep the generic header columns (LC no., date, currency, BIN, HS) in step with the values."""
        for rec in self.filtered('uses_fields'):
            by_key = {f.key: f for f in rec.field_ids}
            hs = by_key.get('hs_codes')
            date_field = by_key.get('issue_date') or by_key.get('amendment_date') or by_key.get('be_date')
            number_field = by_key.get('be_number') or by_key.get('lc_number')
            vals = {
                'doc_lc_number': by_key['lc_number'].value if by_key.get('lc_number') else False,
                'doc_number': number_field.value if number_field and number_field.value else rec.doc_number,
                'doc_date': date_field._typed_value() if date_field and date_field._typed_value() else rec.doc_date,
                'doc_currency': by_key['currency'].value if by_key.get('currency') else rec.doc_currency,
                'doc_bin': by_key['bin'].value if by_key.get('bin') else rec.doc_bin,
                'doc_hs_codes': ', '.join(format_hs(c) for c in (hs.value or '').split(',') if normalize_hs(c))
                if hs else rec.doc_hs_codes,
            }
            rec.with_context(lc_field_sync=True).write(vals)

    def action_confirm_fields(self):
        for rec in self:
            rec.field_ids.filtered('value').write({'confirmed': True})
            rec.message_post(body=_('Values confirmed against the original document.'))
        return True

    def action_open_fields(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Values to Confirm: %s', self.doc_number or self.file_name or self.name),
            'res_model': 'lc.doc.import',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('lc_flow.view_lc_doc_import_fields_form').id, 'form')],
            'target': 'new',
        }

    @api.model
    def _prepare_line_vals(self, index, row):
        return {
            'sequence': index,
            'sno': row.get('sno') or str(index),
            'description': row.get('description') or '',
            'spec': row.get('spec') or False,
            'details': row.get('details') or False,
            'hs_code': row.get('hs_code') or False,
            'qty': row.get('qty') or 0.0,
            'uom_text': row.get('uom') or False,
            'price_unit': row.get('price_unit') or 0.0,
            'has_price': row.get('price_unit') is not None,
            'amount': row.get('amount') or 0.0,
            'cartons': row.get('cartons') or 0.0,
            'net_weight': row.get('net_weight') or 0.0,
            'gross_weight': row.get('gross_weight') or 0.0,
            'page': row.get('page') or 0,
            'raw_text': row.get('raw') or False,
            'parse_ok': row.get('parse_ok', True),
            'parse_warning': '\n'.join(row.get('warnings') or []) or False,
        }

    def _file_bytes(self):
        """Raw file content (Odoo 20 returns a BinaryValue; older versions return base64)."""
        self.ensure_one()
        value = self.file
        if not value:
            return b''
        if hasattr(value, 'content'):
            return value.content
        if isinstance(value, str):
            value = value.encode()
        return base64.b64decode(value)

    def _sync_checklist_document(self):
        """Mirror the upload into the existing Trade Document checklist (lc.document)."""
        self.ensure_one()
        doc_type = LC_DOCUMENT_TYPE_MAP.get(self.document_type, 'other')
        vals = {
            'document_type': doc_type,
            'document_number': self.doc_number or self.file_name,
            'lc_id': self.lc_id.id,
            'shipment_id': self.shipment_id.id or False,
        }
        if self.doc_date:
            vals['date'] = self.doc_date
        document = self.lc_document_id
        if document and document.state == 'pending':
            document.write(vals)
        elif not document:
            vals.update({'received_date': fields.Date.context_today(self), 'state': 'received'})
            document = self.env['lc.document'].create(vals)
            attachment = self.env['ir.attachment'].create({
                'name': self.file_name or self.name,
                'raw': self._file_bytes(),
                'res_model': 'lc.document',
                'res_id': document.id,
            })
            document.attachment_ids = [(4, attachment.id)]
            self.lc_document_id = document.id

    # -------------------------------------------------------------- matching
    def _candidate_pi_lines(self):
        self.ensure_one()
        pis = self.lc_id.pi_ids.filtered(lambda p: p.state != 'cancelled')
        return pis.mapped('line_ids')

    @api.model
    def _pi_line_profile(self, pi_line):
        description = pi_line.name or pi_line.product_id.display_name or ''
        return {
            'key': text_key(description) or text_key(pi_line.product_id.name),
            'product_key': text_key(pi_line.product_id.name or ''),
            'spec': extract_spec(description),
            'hs': normalize_hs(pi_line.hs_code),
        }

    @api.model
    def _similarity(self, a, b):
        if not a or not b:
            return 0.0
        return SequenceMatcher(None, a, b).ratio()

    def _match_lines(self, keep_manual=True):
        """Deterministic one-to-one matching of extracted lines to the LC's PI lines.

        Priority: learned alias -> same size/spec (+HS) -> description similarity (difflib),
        with a small bonus when the serial number position is the same.
        """
        Alias = self.env['lc.product.alias']
        for rec in self:
            candidates = rec._candidate_pi_lines()
            lines = rec.line_ids.sorted('sequence')
            fixed = lines.filtered(lambda l: keep_manual and l.match_method == 'manual' and l.pi_line_id)
            taken = set(fixed.mapped('pi_line_id').ids)
            free_lines = lines - fixed
            profiles = {c.id: self._pi_line_profile(c) for c in candidates}
            ordered_candidates = list(candidates)
            partner_id = rec.partner_id.commercial_partner_id.id or False
            pairs = []
            for line in free_lines:
                key = text_key(line.description)
                spec = line.spec or ''
                hs = normalize_hs(line.hs_code)
                alias = Alias.search([('partner_id', 'in', [partner_id, False]), ('text_key', '=', key),
                                      ('spec_key', 'in', [spec or False, False])], limit=1, order='spec_key desc')
                for position, cand in enumerate(ordered_candidates):
                    prof = profiles[cand.id]
                    method = 'fuzzy'
                    spec_cmp = compare_spec(spec, prof['spec'])
                    if alias and cand.product_id == alias.product_id and spec_cmp != 'conflict':
                        score = 2.0 + (0.5 if spec_cmp == 'equal' else 0.0)
                        method = 'alias'
                    else:
                        desc_sim = max(self._similarity(key, prof['key']), self._similarity(key, prof['product_key']))
                        spec_equal = spec_cmp == 'equal'
                        spec_conflict = spec_cmp == 'conflict'
                        hs_equal = bool(hs and prof['hs'] and hs == prof['hs'])
                        score = 0.6 * desc_sim + 0.25 * spec_equal + 0.15 * hs_equal
                        if spec_conflict:
                            score -= 0.35
                        if line.sequence == position + 1:
                            score += 0.05
                        if spec_equal and desc_sim >= 0.5:
                            method = 'spec'
                            score += 1.0
                    pairs.append((score, line.id, cand.id, method))
            pairs.sort(key=lambda p: -p[0])
            assigned = {}
            for score, line_id, cand_id, method in pairs:
                if line_id in assigned or cand_id in taken:
                    continue
                if score < MATCH_THRESHOLD:
                    continue
                assigned[line_id] = (cand_id, method, score)
                taken.add(cand_id)
            for line in free_lines:
                cand_id, method, score = assigned.get(line.id, (False, 'none', 0.0))
                line.with_context(lc_auto_match=True).write({
                    'pi_line_id': cand_id,
                    'match_method': method,
                    'match_score': min(score, 3.0),
                })

    # --------------------------------------------------------------- apply
    def action_apply_to_shipment(self):
        """Push extracted quantities/prices into the linked shipment lines (PL/BL qty, CI qty & price)."""
        self.ensure_one()
        shipment = self.shipment_id
        if not shipment:
            raise UserError(_('Link this document to a Shipment first.'))
        if self.document_type not in ('ci', 'pl', 'bl_awb'):
            raise UserError(_('Only Commercial Invoice, Packing List and BL/AWB values can be applied to a shipment.'))
        if self.document_type == 'ci' and shipment.state not in ('draft', 'booked', 'in_transit'):
            raise UserError(_('CI quantities/prices can only be applied while the shipment is Draft, Booked or In Transit.'))
        changes, skipped = [], []
        line_cmds = []
        for line in self.line_ids.filtered('pi_line_id'):
            ship_line = shipment.line_ids.filtered(lambda s, pl=line.pi_line_id: s.pi_line_id == pl)[:1]
            if not ship_line:
                ship_line = shipment.line_ids.filtered(
                    lambda s, prod=line.pi_line_id.product_id: s.product_id == prod and not s.pi_line_id)[:1]
            if not ship_line:
                skipped.append(line.description)
                continue
            if self.document_type == 'pl':
                vals = {'pl_qty': line.qty}
            elif self.document_type == 'bl_awb':
                vals = {'bl_qty': line.qty}
            else:
                vals = {'product_qty': line.qty}
                if line.has_price:
                    vals['price_unit'] = line.price_unit
            line_cmds.append((1, ship_line.id, vals))
            changes.append(f'{ship_line.product_id.display_name}: ' + ', '.join(f'{k}={v:g}' for k, v in vals.items()))
        if not line_cmds:
            raise UserError(_('No extracted line could be matched to a line of shipment %s.', shipment.display_name))
        shipment.write({'line_ids': line_cmds})
        body = _('Applied %(doc)s %(no)s to shipment lines:', doc=dict(DOC_CHECK_TYPES)[self.document_type],
                 no=self.doc_number or self.name)
        body += '<br/>' + '<br/>'.join(changes)
        if skipped:
            body += '<br/>' + _('Not on this shipment: %s', ', '.join(skipped))
        shipment.message_post(body=body)
        self.message_post(body=body)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success' if not skipped else 'warning',
                'message': _('%(n)s shipment line(s) updated.%(skip)s', n=len(line_cmds),
                             skip=(' ' + _('%s line(s) not on this shipment.', len(skipped))) if skipped else ''),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class LcDocImportLine(models.Model):
    _name = 'lc.doc.import.line'
    _description = 'Document Check Extracted Line'
    _order = 'import_id, sequence, id'

    import_id = fields.Many2one('lc.doc.import', required=True, ondelete='cascade', index=True)
    lc_id = fields.Many2one(related='import_id.lc_id', store=True)
    sequence = fields.Integer(default=10)
    sno = fields.Char(string='S/N')
    description = fields.Char(string='Description (Document)')
    spec = fields.Char(string='Size / Spec')
    details = fields.Text(string='Extra Text')
    hs_code = fields.Char(string='HS Code')
    qty = fields.Float(string='Qty', digits='Product Unit')
    uom_text = fields.Char(string='Unit')
    price_unit = fields.Float(string='Unit Price', digits=(16, 6))
    has_price = fields.Boolean(default=True)
    amount = fields.Float(string='Amount', digits='Product Price')
    cartons = fields.Float(string='Cartons')
    net_weight = fields.Float(string='N.W.')
    gross_weight = fields.Float(string='G.W.')
    page = fields.Integer(string='Page / Sheet')
    raw_text = fields.Text(string='Source Text')
    parse_ok = fields.Boolean(string='Read OK', default=True)
    parse_warning = fields.Text(string='Read Warning')

    pi_line_id = fields.Many2one(
        'lc.proforma.invoice.line', string='Matched PI Line', index=True, ondelete='set null',
        domain="[('pi_id.lc_ids', 'in', [lc_id])]",
    )
    product_id = fields.Many2one(related='pi_line_id.product_id', string='Product')
    match_method = fields.Selection(
        [('alias', 'Learned Alias'), ('spec', 'Size / Spec'), ('fuzzy', 'Description Similarity'),
         ('manual', 'Manual'), ('none', 'Not Matched')],
        default='none', string='Matched By',
    )
    match_score = fields.Float(digits=(4, 2))

    @api.depends('description', 'spec')
    def _compute_display_name(self):
        for line in self:
            line.display_name = ' '.join(filter(None, [line.sno, line.description, line.spec and f'[{line.spec}]']))

    def write(self, vals):
        manual = 'pi_line_id' in vals and not self.env.context.get('lc_auto_match')
        if manual:
            vals = dict(vals, match_method='manual' if vals.get('pi_line_id') else 'none', match_score=0.0)
        res = super().write(vals)
        if manual:
            Alias = self.env['lc.product.alias']
            for line in self.filtered('pi_line_id'):
                Alias._learn(line.import_id.partner_id, line.description, line.spec,
                             line.pi_line_id.product_id, normalize_hs(line.hs_code))
        return res


class LcDocImportField(models.Model):
    """One key value of an LC / amendment / B/E document, read automatically or typed by a person."""

    _name = 'lc.doc.import.field'
    _description = 'Document Check Value to Confirm'
    _order = 'import_id, sequence, id'

    import_id = fields.Many2one('lc.doc.import', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    key = fields.Char(required=True, readonly=True)
    label = fields.Char(string='Field', readonly=True)
    kind = fields.Selection([('char', 'Text'), ('date', 'Date'), ('float', 'Number'), ('choice', 'Choice')],
                            default='char', readonly=True)
    value = fields.Char(string='Value')
    format_hint = fields.Char(compute='_compute_format_hint', string='Format')
    raw_text = fields.Text(string='Text Read From Document', readonly=True)
    ocr_fixed = fields.Boolean(string='OCR Corrected', readonly=True,
                               help='Letters were converted to digits (e.g. s->5, O->0). Check against the page.')
    source = fields.Selection([('auto', 'Read From File'), ('manual', 'Entered Manually')], default='auto',
                              readonly=True)
    confirmed = fields.Boolean(string='Confirmed')
    value_ok = fields.Boolean(compute='_compute_value_ok', string='Valid Format')

    @api.depends('kind')
    def _compute_format_hint(self):
        for rec in self:
            rec.format_hint = FIELD_HELP.get(rec.kind or 'char', '')

    @api.depends('value', 'kind')
    def _compute_value_ok(self):
        for rec in self:
            rec.value_ok = not rec.value or rec._typed_value() is not None

    def _typed_value(self):
        self.ensure_one()
        value = (self.value or '').strip()
        if not value:
            return None
        if self.kind == 'date':
            return parse_date(value)
        if self.kind == 'float':
            return parse_number(value)
        if self.kind == 'choice':
            lowered = value.lower().replace(' ', '_')
            if 'not' in lowered:
                return 'not_allowed'
            if 'allow' in lowered:
                return 'allowed'
            if 'cond' in lowered:
                return 'conditional'
            return None
        return value

    def write(self, vals):
        if 'value' in vals and not self.env.context.get('lc_field_sync'):
            vals = dict(vals, source='manual', confirmed=vals.get('confirmed', True))
        res = super().write(vals)
        if not self.env.context.get('lc_field_sync') and ({'value', 'confirmed'} & set(vals)):
            self.mapped('import_id')._sync_header_from_fields()
        return res
