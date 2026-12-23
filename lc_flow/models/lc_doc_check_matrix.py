import re
from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.tools.float_utils import float_compare, float_is_zero

from ..doc_extract import format_hs, normalize_hs, parse_date
from .lc_doc_check import DOC_CHECK_TYPES, FIELD_SPECS

DOC_TYPE_KEYS = {code for code, _label in DOC_CHECK_TYPES}

STATUS_RANK = {'error': 4, 'warn': 3, 'missing': 2, 'ok': 1, 'na': 0}
QTY_DOC_TYPES = ('pi', 'ci', 'pl', 'challan', 'be', 'bl_awb', 'other')
PRICE_DOC_TYPES = ('pi', 'ci')
SHIPPING_DOC_TYPES = ('ci', 'pl', 'challan', 'be', 'bl_awb')


def _worst(*statuses):
    statuses = [s for s in statuses if s]
    return max(statuses, key=lambda s: STATUS_RANK.get(s, 0)) if statuses else 'na'


def _alnum(text):
    return re.sub(r'[^A-Z0-9]', '', (text or '').upper())


class LcApplicationDocCheck(models.Model):
    _inherit = 'lc.application'

    doc_import_ids = fields.One2many('lc.doc.import', 'lc_id', string='Document Check Uploads')
    doc_import_count = fields.Integer(compute='_compute_doc_import_count', string='Doc Check')

    @api.depends('doc_import_ids')
    def _compute_doc_import_count(self):
        for rec in self:
            rec.doc_import_count = len(rec.doc_import_ids)

    def action_open_doc_check(self, shipment=None):
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'lc_flow.doc_check',
            'name': _('Document Check: %s', self.lc_number or self.name),
            'params': {'lc_id': self.id, 'shipment_id': shipment.id if shipment else False},
            'context': {'active_id': self.id, 'active_model': 'lc.application'},
        }

    # ------------------------------------------------------------------ data
    def _doc_check_tolerances(self):
        params = self.env['ir.config_parameter'].sudo()
        try:
            price_tol = float(params.get_str('lc_flow.doc_check_price_tolerance', '0') or 0.0)
        except ValueError:
            price_tol = 0.0
        return (self.tolerance_percent or 0.0), price_tol

    @api.model
    def get_doc_check_data(self, lc_id, shipment_id=False):
        """Everything the Discrepancy Matrix needs, computed server-side with deterministic rules."""
        lc = self.browse(int(lc_id)).exists()
        if not lc:
            return {'error': _('LC not found or access denied.')}
        lc.check_access('read')
        shipment = self.env['lc.shipment'].browse(int(shipment_id)).exists() if shipment_id else None
        qty_tol, price_tol = lc._doc_check_tolerances()
        currency = lc.currency_id

        imports = lc.doc_import_ids
        if shipment:
            imports = imports.filtered(lambda d: d.shipment_id == shipment or d.document_type == 'pi')
        imports = imports.sorted(lambda d: (d.doc_type_order, d.doc_date or fields.Date.today(), d.id))
        type_labels = dict(DOC_CHECK_TYPES)

        pi_lines = lc.pi_ids.filtered(lambda p: p.state != 'cancelled').mapped('line_ids')
        pi_hs_set = {normalize_hs(h) for h in pi_lines.mapped('hs_code') if normalize_hs(h)}

        # Expected quantities per shipment: {shipment_id: {pi_line_id: qty}}
        ship_expect = {}
        for shp in lc.shipment_ids.filtered(lambda s: s.state != 'cancelled'):
            per_line = {}
            for sl in shp.line_ids.filtered('pi_line_id'):
                per_line[sl.pi_line_id.id] = per_line.get(sl.pi_line_id.id, 0.0) + sl.product_qty
            ship_expect[shp.id] = per_line

        docs, header_checks = [], []
        cells_by_pi = {line.id: {} for line in pi_lines}
        extra_rows = []
        cum_ci = {}
        seen_numbers = {}
        for doc in imports:
            dup_key = (doc.document_type, _alnum(doc.doc_number))
            duplicate_of = seen_numbers.get(dup_key) if dup_key[1] else None
            if dup_key[1] and not duplicate_of:
                seen_numbers[dup_key] = doc
            doc_counts = {'ok': 0, 'warn': 0, 'error': 0, 'missing': 0}
            matched = {}
            for line in doc.line_ids:
                if line.pi_line_id and line.pi_line_id.id in cells_by_pi:
                    matched.setdefault(line.pi_line_id.id, []).append(line)
            expect_map = ship_expect.get(doc.shipment_id.id) if doc.shipment_id else None
            in_matrix = doc.document_type not in FIELD_SPECS or bool(doc.line_ids)
            for pi_line in (pi_lines if in_matrix else pi_lines.browse()):
                doc_lines = matched.get(pi_line.id)
                if expect_map is not None and pi_line.id not in expect_map and not doc_lines:
                    cell = {'status': 'na', 'notes': [_('Not part of this shipment')]}
                elif not doc_lines:
                    expected_missing = expect_map.get(pi_line.id) if expect_map is not None else pi_line.product_qty
                    cell = {'status': 'missing' if doc.state == 'done' else 'na',
                            'notes': [_('Missing: %(doc)s does not contain this item, but %(src)s has %(qty)s. '
                                        'Not shipped / not invoiced, or written very differently (use "Match..." '
                                        'on the unmatched lines).',
                                        doc=(doc.document_type or '').upper().replace('_', '/'),
                                        src=_('shipment %s', doc.shipment_id.display_name) if expect_map is not None
                                        else _('the PI'),
                                        qty=f'{expected_missing:,.0f}')] if doc.state == 'done' else []}
                else:
                    cell = self._doc_check_cell(doc, pi_line, doc_lines, expect_map, qty_tol, price_tol)
                    type_doubt = doc.detected_type in DOC_TYPE_KEYS and doc.detected_type not in ('other', 'ci')
                    if doc.document_type == 'ci' and not duplicate_of and not type_doubt:
                        cum_ci[pi_line.id] = cum_ci.get(pi_line.id, 0.0) + cell['qty']
                cells_by_pi[pi_line.id][doc.id] = cell
                if cell['status'] in doc_counts:
                    doc_counts[cell['status']] += 1
            for line in doc.line_ids.filtered(lambda l: not l.pi_line_id or l.pi_line_id.id not in cells_by_pi):
                extra_rows.append({
                    'key': f'x-{line.id}',
                    'doc_id': doc.id,
                    'line_id': line.id,
                    'sno': line.sno,
                    'description': line.description,
                    'spec': line.spec or '',
                    'hs': format_hs(line.hs_code),
                    'qty': line.qty,
                    'price': line.price_unit if line.has_price else None,
                    'amount': line.amount,
                    'page': line.page,
                    'raw': line.raw_text or '',
                    'status': 'error',
                    'notes': [_('Not found in the LC Proforma Invoice(s) - match it manually or check the document')],
                })
                doc_counts['error'] += 1
            if doc.document_type in FIELD_SPECS:
                checks = self._doc_check_fields(lc, doc, pi_lines, pi_hs_set)
            else:
                checks = self._doc_check_header(lc, doc, pi_lines, pi_hs_set, qty_tol,
                                                missing_count=doc_counts['missing'])
            if duplicate_of:
                checks.insert(0, {
                    'label': _('Duplicate upload'), 'expected': _('Each document once'),
                    'found': _('Same %(type)s No. as %(ref)s', type=type_labels.get(doc.document_type),
                               ref=duplicate_of.file_name or duplicate_of.name),
                    'status': 'warn', 'note': _('Ignored in the cumulative CI quantity. Remove one of them.'),
                })
            for check in checks:
                check['doc_id'] = doc.id
                if check['status'] in doc_counts:
                    doc_counts[check['status']] += 1
            header_checks.extend(checks)
            docs.append({
                'id': doc.id,
                'name': doc.name,
                'type': doc.document_type,
                'type_label': type_labels.get(doc.document_type, doc.document_type),
                'short': (doc.document_type or '').upper().replace('_', '/'),
                'file_name': doc.file_name or '',
                'doc_number': doc.doc_number or '',
                'doc_date': fields.Date.to_string(doc.doc_date) if doc.doc_date else '',
                'shipment': doc.shipment_id.display_name or '',
                'shipment_id': doc.shipment_id.id or False,
                'state': doc.state,
                'error': doc.error_message or '',
                'warnings': doc.warning_text or '',
                'scanned': doc.scanned,
                'kind': doc.file_kind or '',
                'line_count': doc.line_count,
                'unmatched_count': doc.unmatched_count,
                'has_price': doc.document_type in PRICE_DOC_TYPES,
                'can_apply': bool(doc.shipment_id) and doc.document_type in ('ci', 'pl', 'bl_awb'),
                'url': f'/web/content/lc.doc.import/{doc.id}/file/{quote(doc.file_name or "document")}',
                'is_pdf': (doc.file_name or '').lower().endswith('.pdf') or doc.file_kind == 'pdf',
                'counts': doc_counts,
                'in_matrix': in_matrix,
                'uses_fields': doc.uses_fields,
                'needs_confirmation': doc.needs_confirmation,
                'no_text': doc.no_text,
            })

        rows = []
        for index, pi_line in enumerate(pi_lines, start=1):
            cells = cells_by_pi[pi_line.id]
            cum = cum_ci.get(pi_line.id)
            cum_status = 'na'
            cum_note = ''
            if cum is not None:
                limit = pi_line.product_qty * (1 + qty_tol / 100.0)
                if float_compare(cum, limit, precision_digits=4) > 0:
                    cum_status = 'error'
                    cum_note = _('Total invoiced %(cum)s exceeds PI qty %(pi)s (+%(tol)s%% tolerance)',
                                 cum=f'{cum:,.2f}', pi=f'{pi_line.product_qty:,.2f}', tol=qty_tol)
                elif float_compare(cum, pi_line.product_qty, precision_digits=4) < 0:
                    cum_status = 'warn'
                    cum_note = _('Partially invoiced: %(bal)s still open', bal=f'{pi_line.product_qty - cum:,.2f}')
                else:
                    cum_status = 'ok'
            row_status = _worst(*(c['status'] for c in cells.values()), cum_status if cum_status == 'error' else None)
            rows.append({
                'key': f'pi-{pi_line.id}',
                'pi_line_id': pi_line.id,
                'index': index,
                'pi_name': pi_line.pi_id.pi_number or pi_line.pi_id.name,
                'product': pi_line.product_id.display_name,
                'description': pi_line.name or '',
                'spec': self.env['lc.doc.import']._pi_line_profile(pi_line)['spec'],
                'hs': format_hs(pi_line.hs_code),
                'uom': pi_line.uom_id.name,
                'qty': pi_line.product_qty,
                'price': pi_line.price_unit,
                'amount': pi_line.price_subtotal,
                'cum_ci_qty': cum,
                'cum_status': cum_status,
                'cum_note': cum_note,
                'cells': {str(k): v for k, v in cells.items()},
                'status': row_status,
            })

        issues = []
        doc_by_id = {d['id']: d for d in docs}
        aspect_of = {'qty': _('Quantity'), 'price': _('Unit price'), 'hs': _('HS code'), 'read': _('Reading')}
        for row in rows:
            for doc_id, cell in row['cells'].items():
                if cell['status'] not in ('error', 'warn', 'missing'):
                    continue
                doc = doc_by_id[int(doc_id)]
                aspects = [a for a, st in (cell.get('statuses') or {}).items() if st in ('error', 'warn')]
                issues.append({
                    'doc_id': doc['id'], 'row_key': row['key'], 'status': cell['status'],
                    'item': row['description'] or row['product'],
                    'aspect': ', '.join(aspect_of.get(a, a) for a in aspects) if aspects else _('Missing'),
                    'text': ' '.join(cell.get('notes') or []) or _('%s does not contain this PI item.', doc['short']),
                })
            if row['cum_status'] == 'error':
                issues.append({'doc_id': False, 'row_key': row['key'], 'status': 'error',
                               'item': row['description'] or row['product'], 'aspect': _('All CIs together'),
                               'text': row['cum_note']})
        for xrow in extra_rows:
            issues.append({'doc_id': xrow['doc_id'], 'row_key': xrow['key'], 'status': 'error',
                           'item': f"{xrow['description']} {xrow['spec'] or ''}".strip(), 'aspect': _('Not in PI'),
                           'text': _('%(doc)s has %(qty)s of an item that is not on the LC Proforma Invoice(s).',
                                     doc=doc_by_id[xrow['doc_id']]['short'], qty=f"{xrow['qty']:,.0f}")})
        for check in header_checks:
            if check['status'] in ('error', 'warn'):
                issues.append({'doc_id': check['doc_id'], 'row_key': False, 'status': check['status'],
                               'item': _('Document'), 'aspect': check['label'],
                               'text': _('Expected %(exp)s, found %(found)s. %(note)s', exp=check['expected'] or '-',
                                         found=check['found'] or '-', note=check.get('note') or '').strip()})
        rank = {'error': 0, 'warn': 1, 'missing': 2}
        doc_order = {d['id']: i for i, d in enumerate(docs)}
        issues.sort(key=lambda i: (doc_order.get(i['doc_id'], 99), rank.get(i['status'], 3)))

        summary = {'error': 0, 'warn': 0, 'ok': 0, 'missing': 0}
        for doc in docs:
            for key in summary:
                summary[key] += doc['counts'].get(key, 0)
        return {
            'lc': {
                'id': lc.id,
                'name': lc.name,
                'lc_number': lc.lc_number or '',
                'partner': lc.partner_id.display_name,
                'currency': currency.name,
                'currency_symbol': currency.symbol or currency.name,
                'lc_amount': lc.lc_amount,
                'tolerance': qty_tol,
                'price_tolerance': price_tol,
                'issue_date': fields.Date.to_string(lc.issue_date) if lc.issue_date else '',
                'expiry_date': fields.Date.to_string(lc.expiry_date) if lc.expiry_date else '',
                'state': lc.state,
                'pi_total': sum(pi_lines.mapped('price_subtotal')),
            },
            'shipments': [{'id': s.id, 'name': s.display_name}
                          for s in lc.shipment_ids.filtered(lambda s: s.state != 'cancelled')],
            'shipment_id': shipment.id if shipment else False,
            'doc_types': [{'code': c, 'label': l} for c, l in DOC_CHECK_TYPES],
            'docs': docs,
            'rows': rows,
            'extra_rows': extra_rows,
            'header_checks': header_checks,
            'issues': issues,
            'summary': summary,
        }

    # ------------------------------------------------------------- rules
    @api.model
    def _doc_check_cell(self, doc, pi_line, doc_lines, expect_map, qty_tol, price_tol):
        qty = sum(l.qty for l in doc_lines)
        first = doc_lines[0]
        notes = []
        statuses = {}

        doc_label = (doc.document_type or '').upper().replace('_', '/')
        unit_price = pi_line.price_unit or 0.0
        qty_diff = None
        price_diff = None

        # Quantity: compared with the linked shipment line (partial shipments) or with the PI line
        if expect_map is not None and pi_line.id in expect_map:
            expected_qty = expect_map[pi_line.id]
            expected_label = _('shipment %s', doc.shipment_id.display_name)
        elif expect_map is not None:
            expected_qty = None
            expected_label = ''
            statuses['qty'] = 'warn'
            notes.append(_('%(doc)s has this item but shipment %(shp)s does not - wrong shipment or extra goods?',
                           doc=doc_label, shp=doc.shipment_id.display_name))
        else:
            expected_qty = pi_line.product_qty
            expected_label = _('the PI')
        if expected_qty is not None:
            diff = qty - expected_qty
            if float_is_zero(diff, precision_digits=4):
                statuses['qty'] = 'ok'
            else:
                qty_diff = diff
                pct = abs(diff) / expected_qty * 100.0 if expected_qty else 100.0
                statuses['qty'] = 'warn' if qty_tol and pct <= qty_tol + 1e-9 else 'error'
                notes.append(_(
                    'Quantity: %(doc)s shows %(qty)s, which is %(diff)s %(dir)s than %(src)s (%(exp)s)'
                    ' - value impact %(val)s.%(tol)s',
                    doc=doc_label, qty=f'{qty:,.0f}' if qty == int(qty) else f'{qty:,.2f}',
                    diff=f'{abs(diff):,.0f}' if diff == int(diff) else f'{abs(diff):,.2f}',
                    dir=_('MORE') if diff > 0 else _('LESS'), src=expected_label,
                    exp=f'{expected_qty:,.0f}' if expected_qty == int(expected_qty) else f'{expected_qty:,.2f}',
                    val=f'{diff * unit_price:+,.2f}',
                    tol=(' ' + _('Within the LC tolerance of %s%%.', qty_tol)) if statuses['qty'] == 'warn' else '',
                ))

        # Unit price (PI / CI only) - always against the PI
        price = None
        if doc.document_type in PRICE_DOC_TYPES and first.has_price:
            price = first.price_unit
            if len(doc_lines) > 1:
                total_amt = sum(l.amount for l in doc_lines)
                price = total_amt / qty if qty else price
            diff = price - unit_price
            if abs(diff) <= 1e-6:
                statuses['price'] = 'ok'
            else:
                price_diff = diff
                pct = abs(diff) / unit_price * 100.0 if unit_price else 100.0
                statuses['price'] = 'warn' if price_tol and pct <= price_tol + 1e-9 else 'error'
                notes.append(_(
                    'Unit price: %(doc)s shows %(p)s, PI says %(pi)s (%(dir)s by %(diff)s, %(pct)s%%)'
                    ' - value impact %(val)s.',
                    doc=doc_label, p=f'{price:.6g}', pi=f'{unit_price:.6g}',
                    dir=_('higher') if diff > 0 else _('lower'), diff=f'{abs(diff):.6g}', pct=f'{pct:.2f}',
                    val=f'{diff * qty:+,.2f}',
                ))

        # HS code
        doc_hs = normalize_hs(first.hs_code)
        pi_hs = normalize_hs(pi_line.hs_code)
        if doc_hs and pi_hs:
            if doc_hs == pi_hs:
                statuses['hs'] = 'ok'
            elif doc_hs[:4] == pi_hs[:4]:
                statuses['hs'] = 'warn'
                notes.append(_('HS code: %(docl)s shows %(doc)s, PI says %(pi)s - same heading %(head)s, '
                               'different sub-heading. Customs may reassess the duty.',
                               docl=doc_label, doc=format_hs(doc_hs), pi=format_hs(pi_hs), head=pi_hs[:4]))
            else:
                statuses['hs'] = 'error'
                notes.append(_('HS code: %(docl)s shows %(doc)s, PI says %(pi)s - a different heading. '
                               'High risk of customs reassessment / misdeclaration fine.',
                               docl=doc_label, doc=format_hs(doc_hs), pi=format_hs(pi_hs)))
        elif doc_hs and not pi_hs:
            statuses['hs'] = 'warn'
            notes.append(_('HS code: the PI line has none; %(docl)s shows %(doc)s.', docl=doc_label,
                           doc=format_hs(doc_hs)))

        if not all(l.parse_ok for l in doc_lines):
            statuses['read'] = 'warn'
            notes.extend(filter(None, (l.parse_warning for l in doc_lines)))
        if len(doc_lines) > 1:
            notes.append(_('%s document lines matched this PI line (summed)', len(doc_lines)))
        if first.match_method == 'fuzzy':
            notes.append(_('Matched by description similarity (%s) - verify', f'{first.match_score:.2f}'))

        return {
            'line_id': first.id,
            'line_ids': [l.id for l in doc_lines],
            'qty': qty,
            'expected_qty': expected_qty,
            'expected_label': expected_label,
            'qty_diff': qty_diff,
            'price': price,
            'price_diff': price_diff,
            'amount': sum(l.amount for l in doc_lines),
            'hs': format_hs(doc_hs),
            'uom': first.uom_text or '',
            'cartons': sum(l.cartons for l in doc_lines),
            'description': first.description,
            'spec': first.spec or '',
            'page': first.page,
            'raw': '\n'.join(filter(None, (l.raw_text for l in doc_lines))),
            'match_method': first.match_method,
            'match_score': first.match_score,
            'statuses': statuses,
            'status': _worst(*statuses.values()) if statuses else 'ok',
            'notes': notes,
        }

    @api.model
    def _doc_check_header(self, lc, doc, pi_lines, pi_hs_set, qty_tol, missing_count=0):
        checks = []

        def add(label, expected, found, status, note=''):
            checks.append({'label': label, 'expected': expected or '', 'found': found or '',
                           'status': status, 'note': note})

        if doc.state == 'error':
            add(_('File read'), _('Readable file'), doc.error_message, 'error')
            return checks
        if doc.state != 'done':
            add(_('File read'), _('Extracted'), _('Not extracted yet'), 'warn')
            return checks
        type_labels = dict(DOC_CHECK_TYPES)
        if doc.detected_type in type_labels and doc.detected_type not in ('other', doc.document_type):
            add(_('Document type'), type_labels.get(doc.document_type), _('file looks like: %s',
                type_labels.get(doc.detected_type)), 'warn',
                _('The type chosen at upload does not match the file title. Change "Document Type" on the '
                  'record and click Re-extract.'))
        if doc.warning_text:
            add(_('File read'), _('No warnings'), doc.warning_text, 'warn')
        if not doc.line_ids:
            add(_('Item lines'), _('At least one item line'), _('None found'), 'error',
                _('Create an extraction template for this layout.'))

        add(_('Document No.'), '', doc.doc_number or _('not found'), 'ok' if doc.doc_number else 'warn')

        if doc.document_type == 'pi':
            sys_numbers = [p.pi_number for p in lc.pi_ids if p.pi_number]
            found = _alnum(doc.doc_number)
            ok = bool(found) and any(_alnum(n) and (_alnum(n) in found or found in _alnum(n)) for n in sys_numbers)
            add(_('PI No. vs system PI'), ', '.join(sys_numbers), doc.doc_number, 'ok' if ok else 'error')

        if doc.document_type in SHIPPING_DOC_TYPES and lc.lc_number:
            if doc.doc_lc_number:
                ok = _alnum(doc.doc_lc_number) == _alnum(lc.lc_number)
                add(_('LC No. on document'), lc.lc_number, doc.doc_lc_number, 'ok' if ok else 'error')
            else:
                add(_('LC No. on document'), lc.lc_number, _('not found'), 'warn',
                    _('Most LCs require the LC number on every shipping document.'))

        if doc.doc_currency:
            ok = doc.doc_currency.upper() == (lc.currency_id.name or '').upper()
            add(_('Currency'), lc.currency_id.name, doc.doc_currency, 'ok' if ok else 'error')

        if doc.document_type in PRICE_DOC_TYPES and doc.goods_total:
            expected = None
            if doc.document_type == 'ci' and doc.shipment_id:
                expected = doc.shipment_id.amount_total
                source = _('shipment value')
            elif doc.document_type == 'pi' or not missing_count:
                expected = sum(pi_lines.mapped('price_subtotal'))
                source = _('PI value')
            if expected is None:
                add(_('Goods total'), _('Link the CI to its shipment'), f'{doc.goods_total:,.2f}', 'warn',
                    _('Partial invoice: without a shipment its value can only be checked against the LC balance.'))
            else:
                diff = doc.goods_total - expected
                status = 'ok' if abs(diff) <= 0.011 else (
                    'warn' if abs(diff) <= max(0.05, expected * 0.0005) else 'error')
                add(_('Goods total vs %s', source), f'{expected:,.2f}', f'{doc.goods_total:,.2f}', status,
                    _('Difference %s', f'{diff:+,.2f}') if status != 'ok' else '')
            grand = doc.grand_total or doc.goods_total
            limit = lc.lc_amount * (1 + qty_tol / 100.0)
            add(_('Document total within LC value'), f'<= {limit:,.2f}', f'{grand:,.2f}',
                'ok' if grand <= limit + 0.005 else 'error',
                _('Includes charges %s', f'{doc.charges_total:,.2f}') if doc.charges_total else '')

        doc_hs = set()
        for code in (doc.doc_hs_codes or '').split(','):
            if normalize_hs(code):
                doc_hs.add(normalize_hs(code))
        doc_hs.update(normalize_hs(c) for c in doc.line_ids.mapped('hs_code') if normalize_hs(c))
        if doc_hs and pi_hs_set:
            unknown = sorted(doc_hs - pi_hs_set)
            add(_('HS codes vs PI'), ', '.join(format_hs(c) for c in sorted(pi_hs_set)),
                ', '.join(format_hs(c) for c in sorted(doc_hs)), 'warn' if unknown else 'ok',
                _('Not on PI: %s', ', '.join(format_hs(c) for c in unknown)) if unknown else '')

        supplier_bin = _alnum(lc.partner_id.commercial_partner_id.vat)
        if doc.doc_bin and supplier_bin:
            add(_('Supplier BIN'), lc.partner_id.commercial_partner_id.vat, doc.doc_bin,
                'ok' if _alnum(doc.doc_bin) == supplier_bin else 'error')

        if doc.doc_date:
            if doc.document_type in SHIPPING_DOC_TYPES:
                if lc.issue_date and doc.doc_date < lc.issue_date:
                    add(_('Document date'), _('on/after LC issue %s', lc.issue_date), str(doc.doc_date), 'error',
                        _('Documents dated before the LC issue date are usually not acceptable.'))
                elif lc.expiry_date and doc.doc_date > lc.expiry_date:
                    add(_('Document date'), _('on/before LC expiry %s', lc.expiry_date), str(doc.doc_date), 'error')
                else:
                    add(_('Document date'), _('within LC validity'), str(doc.doc_date), 'ok')
            elif doc.document_type == 'pi' and lc.issue_date and doc.doc_date > lc.issue_date:
                add(_('PI date'), _('on/before LC issue %s', lc.issue_date), str(doc.doc_date), 'warn')

        if doc.total_qty and doc.line_ids:
            lines_qty = sum(doc.line_ids.mapped('qty'))
            if not float_is_zero(doc.total_qty - lines_qty, precision_digits=2):
                add(_('Total qty vs item lines'), f'{lines_qty:,.2f}', f'{doc.total_qty:,.2f}', 'warn')
        return checks


    @api.model
    def _doc_check_fields(self, lc, doc, pi_lines, pi_hs_set):
        """Checks for LC (MT700), amendment (MT707) and B/E documents, based on their key values."""
        checks = []
        if doc.state == 'error':
            return [{'label': _('File read'), 'expected': _('Readable file'), 'found': doc.error_message,
                     'status': 'error', 'note': ''}]
        fields_by_key = {f.key: f for f in doc.field_ids}
        unconfirmed = doc.field_ids.filtered(lambda f: f.value and not f.confirmed)
        empty = doc.field_ids.filtered(lambda f: not f.value)

        if doc.no_text:
            checks.append({'label': _('Values'), 'expected': _('Key values entered'),
                           'found': _('%s of %s filled', len(doc.field_ids) - len(empty), len(doc.field_ids)),
                           'status': 'warn' if empty else 'ok',
                           'note': _('Image-only scan: type the values from the document.')})
        if unconfirmed:
            checks.append({'label': _('Values confirmed'), 'expected': _('All values checked by a person'),
                           'found': _('%s value(s) not confirmed', len(unconfirmed)), 'status': 'warn',
                           'note': _('Read from a scan. Open "Values to Confirm" and compare with the page.')})

        def add(key, label, expected, found_display, ok, note='', soft=False):
            field = fields_by_key.get(key)
            status = 'ok' if ok else ('warn' if soft else 'error')
            if not ok and field and not field.confirmed:
                status = 'warn'
                note = (note + ' ' if note else '') + _('(value not confirmed yet - may be an OCR misread)')
            checks.append({'label': label, 'expected': expected or '', 'found': found_display or '',
                           'status': status, 'note': note, 'field_key': key})

        def val(key):
            field = fields_by_key.get(key)
            return field._typed_value() if field else None

        def fmt_date(value):
            return fields.Date.to_string(value) if value else ''

        # LC number
        lc_no = val('lc_number')
        if lc_no and lc.lc_number:
            add('lc_number', _('LC number'), lc.lc_number, lc_no, _alnum(lc_no) == _alnum(lc.lc_number))
        elif lc_no and not lc.lc_number:
            add('lc_number', _('LC number'), _('(not entered in system)'), lc_no, False,
                _('Enter the bank LC number on the LC record.'), soft=True)

        if doc.document_type in ('lc', 'lc_amend'):
            for key, label, sys_value in (
                ('issue_date', _('Issue date'), lc.issue_date),
                ('expiry_date', _('Expiry date'), lc.expiry_date),
                ('latest_shipment_date', _('Latest shipment date'), lc.latest_shipment_date),
            ):
                doc_value = val(key)
                if doc_value is None or key not in fields_by_key:
                    continue
                if not sys_value:
                    add(key, label, _('(not entered in system)'), fmt_date(doc_value), False,
                        _('Copy this date to the LC record.'), soft=True)
                else:
                    add(key, label, fmt_date(sys_value), fmt_date(doc_value), doc_value == sys_value)
            currency = val('currency')
            if currency:
                add('currency', _('Currency'), lc.currency_id.name, currency,
                    currency.upper() == (lc.currency_id.name or '').upper())
            amount = val('amount')
            if amount is not None:
                add('amount', _('LC amount'), f'{lc.lc_amount:,.2f}', f'{amount:,.2f}',
                    abs(amount - lc.lc_amount) <= 0.005)
            goods_total = val('goods_total')
            if goods_total is not None and amount is not None:
                add('goods_total', _('F45A total vs F32B amount'), f'{amount:,.2f}', f'{goods_total:,.2f}',
                    abs(goods_total - amount) <= 0.005,
                    _('Difference %s. Banks treat inconsistent values inside the LC as a risk; ask for an amendment if real.',
                      f'{goods_total - amount:+,.2f}'), soft=True)
            tolerance = val('tolerance')
            if 'tolerance' in fields_by_key and doc.document_type == 'lc':
                doc_tol = 0.0
                if tolerance:
                    parts = [p for p in tolerance.replace(' ', '').split('/') if p]
                    try:
                        doc_tol = float(parts[0])
                    except (ValueError, IndexError):
                        doc_tol = None
                if doc_tol is not None and (tolerance or lc.tolerance_percent):
                    add('tolerance', _('Tolerance %'), f'{lc.tolerance_percent:g}', tolerance or '0',
                        abs(doc_tol - (lc.tolerance_percent or 0.0)) < 0.001)
            for key, label, sys_flag in (('partial_shipment', _('Partial shipments'), lc.allow_partial_shipment),
                                         ('transhipment', _('Transhipment'), lc.allow_transshipment)):
                doc_flag = val(key)
                if doc_flag in ('allowed', 'not_allowed'):
                    add(key, label, _('allowed') if sys_flag else _('not allowed'), doc_flag.replace('_', ' '),
                        (doc_flag == 'allowed') == bool(sys_flag))

            # Proforma invoices referenced by the LC vs PIs linked in the system
            refs_field = fields_by_key.get('pi_refs')
            if refs_field and refs_field.value:
                system_pis = lc.pi_ids.filtered(lambda p: p.state != 'cancelled')
                by_number = {_alnum(p.pi_number): p for p in system_pis if p.pi_number}
                seen = set()
                for chunk in refs_field.value.split(';'):
                    number, _sep, date_text = chunk.strip().partition('@')
                    if not number:
                        continue
                    key = _alnum(number)
                    seen.add(key)
                    pi = by_number.get(key)
                    doc_date = parse_date(date_text) if date_text else None
                    if not pi:
                        add('pi_refs', _('PI in LC: %s', number), _('linked to this LC in the system'),
                            _('not linked / not found'), False,
                            _('Create the PI or link it to the LC, otherwise its items cannot be checked.'))
                    elif doc_date and pi.pi_date and doc_date != pi.pi_date:
                        add('pi_refs', _('PI date: %s', number), fmt_date(pi.pi_date), fmt_date(doc_date), False,
                            _('The PI date in the LC must match the PI document.'))
                    else:
                        add('pi_refs', _('PI in LC: %s', number), number, fmt_date(doc_date) or _('found'), True)
                for number_key, pi in by_number.items():
                    if number_key not in seen:
                        add('pi_refs', _('PI not mentioned in LC'), _('mentioned in F45A'), pi.pi_number, False,
                            _('This PI is linked in the system but the LC does not list it.'))

        # HS codes (LC F45A or B/E) vs HS codes on the PI lines
        hs_field = fields_by_key.get('hs_codes')
        if hs_field and hs_field.value and pi_hs_set:
            doc_hs = {normalize_hs(c) for c in hs_field.value.split(',') if normalize_hs(c)}
            missing_in_doc = sorted(pi_hs_set - doc_hs)
            extra_in_doc = sorted(doc_hs - pi_hs_set)
            label = _('PI HS codes covered by LC') if doc.document_type in ('lc', 'lc_amend') else _('HS codes vs PI')
            add('hs_codes', label, ', '.join(format_hs(c) for c in sorted(pi_hs_set)),
                ', '.join(format_hs(c) for c in sorted(doc_hs)), not missing_in_doc,
                _('On PI but not on document: %s', ', '.join(format_hs(c) for c in missing_in_doc))
                if missing_in_doc else '')
            if extra_in_doc:
                add('hs_codes', _('HS codes not used on PI'), '', ', '.join(format_hs(c) for c in extra_in_doc),
                    False, _('Listed on the document but no PI line uses them.'), soft=True)

        bin_value = val('bin')
        supplier_bin = _alnum(lc.partner_id.commercial_partner_id.vat)
        if bin_value and supplier_bin:
            add('bin', _('Supplier BIN'), lc.partner_id.commercial_partner_id.vat, bin_value,
                _alnum(bin_value) == supplier_bin,
                _('The LC requires this BIN on all documents - make sure the supplier uses the same one.'))

        if doc.document_type == 'be':
            be_date = val('be_date')
            if be_date and lc.issue_date and be_date < lc.issue_date:
                add('be_date', _('B/E date'), _('on/after LC issue %s', lc.issue_date), fmt_date(be_date), False)
        return checks


class LcShipmentDocCheck(models.Model):
    _inherit = 'lc.shipment'

    def action_open_doc_check(self):
        self.ensure_one()
        return self.lc_id.action_open_doc_check(shipment=self)
