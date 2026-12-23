from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import ExportLcCommon


@tagged('post_install', '-at_install', 'export_lc')
class TestExportDocumentCheck(ExportLcCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.munich, cls.frankfurt = cls.env['lc.port'].create([
            {'name': name, 'code': name[:5].upper(), 'port_type': 'air'} for name in ('Munich', 'Frankfurt')])
        cls.other_forwarder, cls.nominated_forwarder = cls.env['res.partner'].create([
            {'name': 'Second Cargo Ltd'}, {'name': 'NOMINATED Worldwide Logistics Ltd'}])

    def _ship_with_papers(self, lc, **vals):
        """1,000 pcs in 20 cartons of 11 kg, with papers that match the invoice."""
        shipment = self._create_shipment(lc)
        shipment.line_ids.write({'pcs_per_carton': 50, 'hs_code': '6110.20.00'})
        shipment.action_generate_packing_list()
        shipment.packing_line_ids.write({'net_weight': 10, 'gross_weight': 11})
        shipment.write({
            'pod_id': self.munich.id, 'exp_amount': 10000, 'exp_date': '2026-03-09', 'shipping_bill_amount': 10000,
            'shipping_bill_date': '2026-03-10', 'shipping_bill_gross_weight': 220.6,
            'transport_consignee': 'Nordic GmbH', 'transport_destination_id': self.munich.id,
            'transport_cartons': 20, 'transport_gross_weight': 220, 'forwarder_id': self.nominated_forwarder.id, **vals,
        })
        shipment.action_confirm()
        shipment.action_mark_shipped()
        shipment.document_ids.is_ready = True
        submission = self.env['export.bank.submission'].browse(shipment.action_submit_to_bank()['res_id'])
        submission.submission_date = '2026-03-20'
        return shipment, submission

    def _mismatches(self, shipment):
        return {check['label'] for check in shipment._get_document_checks() if check['status'] == 'mismatch'}

    def test_matching_documents(self):
        lc = self._create_export_lc(transport_issuer='Nominated Worldwide Logistics Ltd.', transport_consignee='NORDIC GMBH')
        shipment, submission = self._ship_with_papers(lc)
        self.assertEqual(self._mismatches(shipment), set())
        self.assertFalse(any(check['status'] == 'missing' for check in shipment._get_document_checks()))
        submission.action_submit()
        self.assertEqual(submission.state, 'submitted')

    def test_mismatches_stop_the_submission(self):
        lc = self._create_export_lc(transport_issuer='Nominated Worldwide Logistics Ltd.', transport_consignee='NORDIC GMBH')
        self.env['export.utilization.declaration'].create({
            'export_lc_id': lc.id, 'ud_number': 'BGMEA/DHK/UD/2026/1234/001', 'state': 'approved'})
        shipment, submission = self._ship_with_papers(
            lc, exp_amount=9999, shipping_bill_date='2026-03-11', shipping_bill_gross_weight=260,
            transport_consignee='TO THE ORDER OF SAMPLE BANK AG A/C NORDIC GMBH', transport_cartons=19,
            transport_destination_id=self.frankfurt.id, transport_gross_weight=300, forwarder_id=self.other_forwarder.id,
            shipping_bill_ud_number='EO/2026/1234/015')
        self.assertEqual(self._mismatches(shipment), {
            'EXP value', 'Shipping bill date', 'Shipping bill gross weight', 'Consignee', 'B/L or AWB cartons',
            'B/L or AWB destination', 'B/L or AWB gross weight', 'B/L or AWB issued by', 'UD No. on shipping bill',
        })
        self.assertEqual((shipment.discrepancy_count, submission.discrepancy_count), (9, 9))
        self.assertIn('Second Cargo', shipment.document_check_html)
        self.assertIn('Does not match', shipment.document_check_html)
        with self.assertRaisesRegex(UserError, 'Submit with Discrepancies'):
            submission.action_submit()
        submission.is_discrepancy_accepted = True
        submission.action_submit()
        self.assertEqual(submission.state, 'submitted')

    def test_values_not_entered_are_not_correct(self):
        shipment = self._ship(self._create_export_lc())
        statuses = {check['label']: check['status'] for check in shipment._get_document_checks()}
        self.assertEqual(statuses['EXP value'], 'missing')
        self.assertEqual(statuses['Shipping bill gross weight'], 'missing')

    def test_late_presentation(self):
        lc = self._create_export_lc(presentation_days=15)
        shipment, submission = self._ship_with_papers(lc)
        self.assertEqual(str(submission.presentation_deadline), '2026-03-25')
        submission.submission_date = '2026-03-26'
        self.assertEqual(self._mismatches(shipment), {'Documents to the bank'})
        with self.assertRaises(UserError):
            submission.action_submit()
        submission.submission_date = '2026-03-25'
        self.assertEqual(submission.discrepancy_count, 0)
        submission.action_submit()
        with self.assertRaises(ValidationError):
            lc.presentation_days = 0

    def test_deadline_never_after_expiry(self):
        shipment = self._ship(self._create_export_lc(presentation_days=28), date='2026-04-30')
        self.assertEqual(str(shipment.presentation_deadline), '2026-05-28')
        shipment.export_lc_id.expiry_date = '2026-05-10'
        self.assertEqual(str(shipment.presentation_deadline), '2026-05-10')

    def test_partial_shipment_not_within_one_order(self):
        first_order, second_order = self._create_order(), self._create_order()
        (first_order | second_order).order_line.product_uom_qty = 100
        lc = self._create_export_lc(first_order | second_order, partial_shipment='per_order')
        first, second = [self._create_shipment(lc) for _index in range(2)]
        first.line_ids.filtered(lambda line: line.order_id == second_order).unlink()
        first.line_ids[0].product_qty = 90  # a short order is allowed, its rest cannot follow
        first.action_confirm()
        with self.assertRaisesRegex(UserError, 'not within one order'):
            second.action_confirm()
        second.line_ids.filtered(lambda line: line.order_id == first_order).unlink()
        proposed = self.env['export.shipment'].browse(lc.action_create_shipment()['res_id'])
        self.assertEqual(proposed.line_ids.order_id, second_order)
        second.action_confirm()
        with self.assertRaisesRegex(UserError, 'already has a shipment'):
            lc.action_create_shipment()

    def test_partial_shipment_not_allowed(self):
        lc = self._create_export_lc(partial_shipment='not_allowed')
        self._create_shipment(lc, (10, 10)).action_confirm()
        with self.assertRaises(UserError):
            lc.action_create_shipment()

    def test_lc_document_list(self):
        lc = self._create_export_lc(document_requirement_ids=[Command.create({
            'name': 'Commercial Invoice', 'original_count': 2, 'clause': 'SIGNED, 2-FOLD'})])
        shipment = self._create_shipment(lc)
        shipment.action_confirm()
        self.assertEqual(shipment.document_ids.mapped('name'), ['Commercial Invoice', 'EXP Form'])
        self.assertEqual(shipment.document_ids[0].clause, 'SIGNED, 2-FOLD')
        lc = self._create_export_lc()
        lc.action_load_standard_documents()
        self.assertIn('Packing List', lc.document_requirement_ids.mapped('name'))
        self.assertNotIn('EXP Form', lc.document_requirement_ids.mapped('name'))

    def test_invoice_with_rex_and_bank(self):
        account = self.env['res.partner.bank'].create({
            'partner_id': self.company.partner_id.id, 'account_number': '4011-173', 'bank_name': 'Test Bank',
            'bank_bic': 'SJBLBDDHXXX'})
        lc = self._create_export_lc(is_rex_declaration=True, bank_account_id=account.id)
        shipment, _submission = self._ship_with_papers(lc)
        self.assertEqual(shipment.rex_origin_criterion, 'W 6110')
        self.assertEqual(self._mismatches(shipment), {'REX No.'})
        self.company.export_rex_number = 'BDREX00001'
        self.assertEqual(self._mismatches(shipment), set())
        html = self.env['ir.actions.report']._render_qweb_html(
            'srijon_export_lc.report_commercial_invoice', shipment.ids)[0].decode()
        for text in ('BDREX00001', 'W 6110', '4011-173', 'SJBLBDDHXXX', 'At sight'):
            self.assertIn(text, html)
