import io

from reportlab.pdfgen import canvas

from odoo.exceptions import UserError
from odoo.tests import Form, tagged
from odoo.tools.binary import BinaryBytes

from odoo.addons.lc_flow.doc_extract import parse_swift, split_required_documents

from .common import ExportLcCommon

MT700 = """Message Details #1
Identifier: fin.700 Expansion: Issue of a Documentary Credit
F20: Documentary Credit Number
700110410636-F
F31C: Date of Issue
260527 2026 May 27
F31D: Date and Place of Expiry
Date: 300927 2030 Sep 27
Place: BANGLADESH
F50: Applicant
NORDIC FASHION GMBH
SAMPLE STREET 10
F59: Beneficiary
Name and Address:
TEST GARMENTS LTD.
DHAKA
F32B: Currency Code, Amount
Currency: USD US DOLLAR
Amount: 10000,00 #10000,00#
F42C: Drafts at ...
DRAFT AT SIGHT IN DUPLICATE
F43P: Partial Shipments
CONDITIONAL
F43T: Transhipment
ALLOWED
F44F: Port of Discharge/Airport of Destination
HANNOVER AND/OR MUNICH
F44C: Latest Date of Shipment
300830 2030 Aug 30
F45A: Description of Goods and/or Services
GARMENTS AS PER ORDER:
325589
TERMS OF DELIVERY: FCA DHAKA
F46A: Documents Required
1. SIGNED COMMERCIAL INVOICE, 2-FOLD
.
2. AIRWAYBILL, MARKED FREIGHT COLLECT
ISSUED BY
SAMPLE LOGISTICS LTD.
12, SOME AVENUE, DHAKA
CONSIGNEE: NORDIC FASHION GMBH, SAMPLE STREET 10
.
3. COPY OF CERTIFICATE OF ORIGIN FORM A
F47A: Additional Conditions
PARTIAL SHIPMENT IS ALLOWED BUT NOT WITHIN ONE ORDER
F48: Period for Presentation in Days
Days: 28
Block 5
{CHK:29614231CF1D}{DLM:}
Message Details #2
F47A: Additional Conditions
A DISCREPANCY FEE OF USD65.00 IS PAYABLE BY BENEFICIARY
Block 5
{CHK:7A8F9C81B842}{DLM:}
Delivery overdue warning request No"""


@tagged('post_install', '-at_install', 'export_lc')
class TestExportLcImport(ExportLcCommon):

    def _make_pdf(self, text):
        stream = io.BytesIO()
        page = canvas.Canvas(stream)
        position = 820
        for line in text.splitlines():
            if position < 40:
                page.showPage()
                position = 820
            page.drawString(40, position, line)
            position -= 14
        page.save()
        return BinaryBytes(stream.getvalue())

    def _upload(self, text=MT700, export_lc=None):
        form = Form(self.env['export.lc.import'].with_context(
            default_export_lc_id=export_lc and export_lc.id, default_lc_filename='lc.pdf'))
        form.lc_file = self._make_pdf(text)
        return form

    def test_reader(self):
        fields = {key: field['value'] for key, field in parse_swift(MT700)['fields'].items()}
        self.assertEqual(fields['lc_number'], '700110410636-F')
        self.assertEqual((fields['applicant'], fields['beneficiary']), ('NORDIC FASHION GMBH', 'TEST GARMENTS LTD.'))
        self.assertEqual((fields['incoterm'], fields['presentation_days']), ('FCA', 28))
        self.assertIn('DISCREPANCY FEE', fields['conditions'], 'the MT701 continuation is read')
        self.assertNotIn('CHK', fields['conditions'])
        documents = split_required_documents(fields['required_documents'])
        self.assertEqual(
            [(d['name'], d['original_count'], d['copy_count']) for d in documents],
            [('Commercial Invoice', 2, 0), ('Air Waybill', 1, 0), ('Certificate of Origin', 0, 1)])

    def test_new_lc_from_file(self):
        self.company.name = 'Test Garments Limited'
        buyer = self.env['res.partner'].create({'name': 'Nordic Fashion GmbH', 'country_id': self.env.ref('base.de').id})
        order = self._create_order(buyer)
        order.client_order_ref = '325589'
        with self._upload() as form:
            self.assertTrue(form.is_read)
            self.assertFalse(form.warning_text)
        lc = self.env['export.lc'].browse(form.record.action_apply()['res_id'])
        self.assertRecordValues(lc, [{
            'state': 'draft', 'lc_number': '700110410636-F', 'partner_id': buyer.id, 'lc_amount': 10000,
            'export_type': 'direct', 'partial_shipment': 'per_order', 'presentation_days': 28,
            'transport_issuer': 'SAMPLE LOGISTICS LTD.', 'transport_consignee': 'NORDIC FASHION GMBH',
            'payment_timing': 'sight', 'final_destination': 'HANNOVER AND/OR MUNICH',
        }])
        self.assertEqual((str(lc.latest_shipment_date), str(lc.expiry_date)), ('2030-08-30', '2030-09-27'))
        self.assertEqual(lc.sale_order_ids, order, 'the order is found by its PO number')
        self.assertEqual(lc.document_requirement_ids.mapped('name'), [
            'Commercial Invoice', 'Air Waybill', 'Certificate of Origin', 'Bill of Exchange'])
        self.assertEqual(lc.message_ids.attachment_ids.mapped('name'), ['lc.pdf'])
        lc.action_activate()

    def test_fill_draft_lc(self):
        lc = self.env['export.lc'].browse(self._create_order().action_create_export_lc()['res_id'])
        with self._upload(MT700.replace('BUT NOT WITHIN ONE ORDER', 'CONDITIONALLY'), lc) as form:
            self.assertEqual(form.partner_id, self.buyer, 'the buyer of the order is kept')
            self.assertIn('partial shipment condition is not clear', form.warning_text)
            self.assertIn('in favour of', form.warning_text)
            form.partial_shipment = 'allowed'
        form.record.action_apply()
        self.assertEqual((lc.lc_number, lc.partial_shipment), ('700110410636-F', 'allowed'))
        lc.action_activate()
        with self.assertRaises(UserError):
            lc.action_import_lc_file()

    def test_order_in_other_currency_is_reported(self):
        self.env['res.partner'].create({'name': 'Nordic Fashion GmbH'})
        buyer = self.env['res.partner'].search([('name', '=', 'Nordic Fashion GmbH')])
        order = self._create_order(buyer)
        order.client_order_ref = '325589'
        form = self._upload(MT700.replace('USD US DOLLAR', 'BDT TAKA'))
        self.assertEqual(form.currency_id, self.bdt)
        self.assertFalse(form.sale_order_ids[:])
        self.assertIn(order.name, form.warning_text)

    def test_wrong_file(self):
        form = self._upload('MONTHLY REPORT\nNothing about any credit')
        self.assertFalse(form.is_read)
        self.assertIn('does not look like an LC', form.warning_text)
        form.lc_file = BinaryBytes(b'%PDF-broken')
        self.assertFalse(form.is_read)
        self.assertTrue(form.warning_text)
