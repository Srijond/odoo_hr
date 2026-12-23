import base64
import io

from odoo.tests import TransactionCase, tagged

from ..doc_extract import compare_spec, extract, extract_spec, normalize_hs, parse_number

ITEMS = [
    ('ADDITIONAL TAG', '124.2MM x 46MM', '4821.10.00', 2000, 0.0192),
    ('WOVEN LABEL', '38.4MM x 33.6MM', '5807.10.00', 13000, 0.0132),
    ('WOVEN LABEL', '69.6MM x 48MM', '5807.10.00', 14600, 0.0270),
]


def _xlsx(rows):
    import openpyxl  # noqa: PLC0415
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _ci_rows(qty_override=None, price_override=None, hs_override=None):
    rows = [['COMMERCIAL INVOICE'], ['Invoice No: MFBDL/CI/26-27/00001', None, None, 'Date: 05-Dec-2026'],
            ['L/C No: 2971260404042'], [],
            ['Sl No', 'Description of Goods', 'Size', 'H.S. Code', 'Quantity', 'Unit', 'Unit Price (USD)', 'Amount (USD)']]
    for index, (name, size, hs, qty, price) in enumerate(ITEMS, start=1):
        qty = (qty_override or {}).get(index, qty)
        price = (price_override or {}).get(index, price)
        hs = (hs_override or {}).get(index, hs)
        rows.append([index, name, size, hs, qty, 'PCS', price, round(qty * price, 2)])
    rows.append([None, 'Total'])
    return rows


@tagged('post_install', '-at_install')
class TestDocExtractEngine(TransactionCase):

    def test_normalisers(self):
        self.assertEqual(parse_number('2,000.00'), 2000.0)
        self.assertEqual(parse_number('.01920'), 0.0192)
        self.assertEqual(parse_number('1.234,56'), 1234.56)
        self.assertEqual(parse_number('85,280'), 85280.0)
        self.assertIsNone(parse_number('PCS'))
        self.assertEqual(normalize_hs('5807.10.00'), '58071000')
        self.assertEqual(extract_spec('WOVEN LABEL 38.4MM x 33.6MM GSM: 300'), '38.4x33.6mm|gsm300')
        self.assertEqual(compare_spec('95.45x34.5mm|gsm300', '95.45x34.5mm'), 'equal')
        self.assertEqual(compare_spec('38.4x12mm', '43.2x14.4mm'), 'conflict')

    def test_excel_ci(self):
        result = extract(_xlsx(_ci_rows()), 'ci.xlsx')
        self.assertEqual(result['detected_doc_type'], 'ci')
        self.assertEqual(result['header']['lc_number'], '2971260404042')
        self.assertEqual(len(result['lines']), 3)
        first = result['lines'][0]
        self.assertEqual(first['description'], 'ADDITIONAL TAG')
        self.assertEqual(first['hs_code'], '48211000')
        self.assertAlmostEqual(first['price_unit'], 0.0192)
        self.assertEqual(first['spec'], '124.2x46mm')


@tagged('post_install', '-at_install')
class TestDocCheckMatrix(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['decimal.precision'].search([('name', '=', 'Product Price')]).digits = 6
        usd = cls.env.ref('base.USD')
        usd.active = True
        cls.supplier = cls.env['res.partner'].create({'name': 'Test Label Supplier', 'is_company': True})
        products = {}
        for name, *_rest in ITEMS:
            products.setdefault(name, cls.env['product.product'].create({'name': name, 'purchase_ok': True}))
        cls.pi = cls.env['lc.proforma.invoice'].create({
            'partner_id': cls.supplier.id,
            'currency_id': usd.id,
            'pi_number': 'MFBDL/PI/26-27/00001',
            'line_ids': [(0, 0, {
                'product_id': products[name].id, 'uom_id': products[name].uom_id.id,
                'name': f'{name} {size}', 'hs_code': hs, 'product_qty': qty, 'price_unit': price,
            }) for name, size, hs, qty, price in ITEMS],
        })
        cls.pi.action_confirm()
        cls.lc = cls.env['lc.application'].create({
            'partner_id': cls.supplier.id,
            'lc_type_id': cls.env['lc.type'].search([], limit=1).id,
            'currency_id': usd.id,
            'lc_amount': 1000.0,
            'pi_ids': [(4, cls.pi.id)],
            'lc_number': '2971260404042',
            'issue_date': '2026-11-24',
            'expiry_date': '2026-12-31',
        })
        cls.lc.action_open()

    def _upload(self, rows, doc_type='auto', shipment=False):
        res = self.env['lc.doc.import'].create_and_extract(
            self.lc.id, shipment, doc_type, 'ci.xlsx', base64.b64encode(_xlsx(rows)).decode())
        return self.env['lc.doc.import'].browse(res['id'])

    def test_clean_ci_matches(self):
        doc = self._upload(_ci_rows())
        self.assertEqual(doc.state, 'done')
        self.assertEqual(doc.document_type, 'ci')
        self.assertFalse(doc.line_ids.filtered(lambda l: not l.pi_line_id))
        data = self.env['lc.application'].get_doc_check_data(self.lc.id)
        self.assertEqual(data['summary']['error'], 0)
        self.assertTrue(doc.lc_document_id, 'upload is mirrored in the trade document checklist')

    def test_discrepancies_detected(self):
        doc = self._upload(_ci_rows(qty_override={2: 12500}, price_override={3: 0.0280}, hs_override={1: '4821.90.00'}))
        data = self.env['lc.application'].get_doc_check_data(self.lc.id)
        cells = {row['index']: row['cells'][str(doc.id)] for row in data['rows']}
        self.assertEqual(cells[1]['statuses']['hs'], 'warn')      # same heading 4821, other sub-heading
        self.assertEqual(cells[2]['statuses']['qty'], 'error')
        self.assertEqual(cells[3]['statuses']['price'], 'error')

    def test_manual_match_learns_alias(self):
        rows = _ci_rows()
        rows[5][1] = 'Addl. Swing Tag'  # unrecognisable description
        rows[5][2] = None
        doc = self._upload(rows)
        line = doc.line_ids.filtered(lambda l: l.description == 'Addl. Swing Tag')
        self.assertFalse(line.pi_line_id)
        target = self.pi.line_ids.filtered(lambda l: l.product_id.name == 'ADDITIONAL TAG')
        line.pi_line_id = target
        self.assertEqual(line.match_method, 'manual')
        doc2 = self._upload(rows)
        line2 = doc2.line_ids.filtered(lambda l: l.description == 'Addl. Swing Tag')
        self.assertEqual(line2.pi_line_id, target)
        self.assertEqual(line2.match_method, 'alias')


MT700_PRINT = """Swift Input fin.700 FIN MT700 - Issue of a Documentary Credit
F20: Documentary Credit Number
2971260404042
F31 C: Date of Issue
261124 2026 Nov 24
F31 D: Date and Place of Expiry
Date: 270't20 zo27)
Place: BANGLADESH
F32B: Currency Code, Amount
Currency:
USD U5 DOLLAR
Amount:
1169,44 #1169,441t
F43P: Partial Shipments
ALLOWED
F43T: Transhipment
NOT ALLOWED
F44C: Latest Date ofShipment
261231 2026 Dec31
F45A: Description of Goods and/or Services
DESCRIPTION OF GOODS ARE AS PER PROFORMA
INVOICE NO:
MFBDL/ Pl/26-27 /002524 DATED: O5/O9 /2026,
M FBDL/pI /26-27 /003206
DATED:26/09/2026,
TOTALVALUE : USD 1159.44
H.S.CODE :5807.10.00, 6217.10.00,
4821.10.00
COUNTRY OF ORIGIN : BANGLADESH
F47A: Additional Conditions
5.SUPPLIER MUST MENTION THEIR BIN NO.
001 926s99-01 03 rN ALL
DOCUMENTS.
"""


@tagged('post_install', '-at_install')
class TestSwiftReader(TransactionCase):

    def test_scanned_mt700_print(self):
        from ..doc_extract import parse_swift  # noqa: PLC0415
        result = parse_swift(MT700_PRINT)
        values = {k: v['value'] for k, v in result['fields'].items()}
        self.assertEqual(result['message_type'], '700')
        self.assertEqual(values['lc_number'], '2971260404042')
        self.assertEqual(values['issue_date'], '2026-11-24')
        self.assertEqual(values['expiry_date'], '2027-01-20')
        self.assertTrue(result['fields']['expiry_date']['ocr_fixed'])
        self.assertEqual(values['currency'], 'USD')
        self.assertAlmostEqual(values['amount'], 1169.44)
        self.assertEqual(values['partial_shipment'], 'allowed')
        self.assertEqual(values['transhipment'], 'not_allowed')
        self.assertEqual(values['latest_shipment_date'], '2026-12-31')
        self.assertEqual(values['hs_codes'], '5807.10.00, 6217.10.00, 4821.10.00')
        self.assertEqual(values['pi_refs'], 'MFBDL/PI/26-27/002524@2026-09-05; MFBDL/PI/26-27/003206@2026-09-26')
        self.assertAlmostEqual(values['goods_total'], 1159.44)
        self.assertEqual(values['bin'], '001926599-0103')

    def test_raw_swift(self):
        from ..doc_extract import parse_swift  # noqa: PLC0415
        raw = ':20:LC0012345\n:31C:261201\n:32B:USD25000,50\n:39A:05/05\n:43P:NOT ALLOWED\n'
        values = {k: v['value'] for k, v in parse_swift(raw)['fields'].items()}
        self.assertEqual(values['lc_number'], 'LC0012345')
        self.assertEqual(values['currency'], 'USD')
        self.assertAlmostEqual(values['amount'], 25000.5)
        self.assertEqual(values['tolerance'], '5/5')
        self.assertEqual(values['partial_shipment'], 'not_allowed')


@tagged('post_install', '-at_install')
class TestLcValueChecks(TestDocCheckMatrix):

    def test_lc_document_values_and_confirmation(self):
        doc = self.env['lc.doc.import'].create({
            'lc_id': self.lc.id, 'document_type': 'lc', 'file_name': 'lc.txt',
            'file': base64.b64encode(b'x').decode(),
        })
        doc._load_fields({
            'lc_number': {'value': '2971260404042', 'raw': '', 'ocr_fixed': False},
            'amount': {'value': 1000.0, 'raw': '', 'ocr_fixed': False},
            'goods_total': {'value': 990.0, 'raw': '', 'ocr_fixed': True},
            'hs_codes': {'value': '5807.10.00, 4821.10.00', 'raw': '', 'ocr_fixed': False},
        }, scanned=True)
        doc.state = 'done'
        self.assertTrue(doc.needs_confirmation)
        self.assertEqual(doc.doc_lc_number, '2971260404042')

        def checks():
            data = self.env['lc.application'].get_doc_check_data(self.lc.id)
            return {c['label']: c for c in data['header_checks'] if c['doc_id'] == doc.id}

        before = checks()
        self.assertEqual(before['F45A total vs F32B amount']['status'], 'warn')   # unconfirmed -> warn only
        self.assertEqual(before['LC number']['status'], 'ok')
        doc.action_confirm_fields()
        self.assertFalse(doc.needs_confirmation)
        self.assertEqual(checks()['F45A total vs F32B amount']['status'], 'warn')  # soft check by design
        # a manual correction marks the value confirmed
        amount = doc.field_ids.filtered(lambda f: f.key == 'amount')
        amount.value = '1100'
        self.assertEqual(amount.source, 'manual')
        self.assertEqual(checks()['LC amount']['status'], 'error')
