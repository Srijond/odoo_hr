from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged

from .common import ExportLcCommon


@tagged('post_install', '-at_install', 'export_lc')
class TestExportLcFlow(ExportLcCommon):

    # ------------------------------------------------------------------ operations
    def test_order_to_realization(self):
        order = self._create_order()
        order.picking_ids.move_ids.write({'picked': True})
        order.picking_ids.button_validate()
        lc = self._create_export_lc(order)
        self.assertEqual((lc.export_type, lc.partner_id, lc.lc_amount), ('direct', self.buyer, 10000))
        self.assertAlmostEqual(lc.lc_amount_company, 1200000)

        shipment = self._create_shipment(lc)
        self.assertEqual(shipment.line_ids.mapped('product_qty'), [600, 400])
        self.assertEqual(shipment.line_ids.mapped('color'), ['Red', 'Blue'])
        shipment.line_ids.pcs_per_carton = 50
        shipment.action_generate_packing_list()
        shipment.packing_line_ids.write(
            {'net_weight': 10, 'gross_weight': 11, 'length': 50, 'width': 40, 'height': 40})
        self.assertEqual((shipment.total_cartons, shipment.total_net_weight, shipment.total_gross_weight), (20, 200, 220))
        self.assertAlmostEqual(shipment.total_cbm, 1.6)
        shipment.action_confirm()
        self.assertEqual(len(shipment.document_ids), 9)
        self.assertEqual(shipment.invoice_id.state, 'draft')
        self.assertEqual((lc.shipped_amount, lc.remaining_amount), (10000, 0))

        shipment.action_mark_shipped()
        self.assertEqual(shipment.picking_ids, order.picking_ids)
        self.assertFalse(shipment.is_delivery_mismatch)
        invoice = shipment.invoice_id
        self.assertEqual((invoice.state, invoice.amount_total, str(invoice.invoice_date)), ('posted', 10000, '2026-03-10'))
        self.assertAlmostEqual(invoice.amount_total_signed, 1200000)
        self.assertEqual(order.order_line.mapped('qty_invoiced'), [600, 400])
        self.assertEqual(order.invoice_status, 'invoiced')
        self.assertEqual(str(shipment.realization_due_date), '2026-07-08')

        submission = self._submit(shipment)
        self.assertEqual((submission.bank_id, submission.amount_total), (self.our_bank, 10000))
        realization = self._realize(submission, {
            'btb_fund': 6000, 'erq': 1000, 'bank_charge': 50, 'short_realization': 100, 'bdt_account': 2850,
        })
        self.assertEqual((invoice.payment_state, submission.state, shipment.state), ('paid', 'realized', 'realized'))
        self.assertEqual((lc.realized_amount, lc.outstanding_amount), (10000, 0))
        self.assertEqual(realization.net_realized_amount, 9900)
        # 9,900 at 122 and the short 100 at the invoice rate 120: gain only on what was received
        self.assertAlmostEqual(realization.amount_company, 9900 * 122 + 100 * 120)
        self.assertAlmostEqual(realization.exchange_difference, 9900 * 2)
        self.assertAlmostEqual(self._head_balance('btb_fund'), 732000)
        self.assertAlmostEqual(self._head_balance('erq'), 122000)
        self.assertAlmostEqual(self._head_balance('short_realization'), 12000)
        self.assertAlmostEqual(self._balance(self.buyer.property_account_receivable_id, self.buyer), 0)
        self.assertAlmostEqual(sum(realization.move_id.line_ids.mapped('balance')), 0)

    def test_partial_shipments_in_one_submission(self):
        lc = self._create_export_lc()
        first = self._ship(lc, (600, 0.5))
        second = self._create_shipment(lc)
        self.assertEqual(second.line_ids.mapped('product_qty'), [399.5], 'only the remaining quantity is proposed')
        second.action_confirm()
        second.action_mark_shipped()
        submission = self._submit(first | second)
        self.assertEqual(submission.amount_total, 10000)
        self._realize(submission, {'bdt_account': 7000})
        self.assertEqual((submission.state, submission.outstanding_amount), ('partially_realized', 3000))
        self.assertEqual((first.state, second.state), ('realized', 'submitted'))
        self._realize(submission, {'bdt_account': 3000}, rate=119)
        self.assertEqual((submission.state, second.state), ('realized', 'realized'))
        self.assertAlmostEqual(self._balance(self.buyer.property_account_receivable_id, self.buyer), 0)
        self.assertAlmostEqual(sum(submission.realization_ids.mapped('exchange_difference')), 14000 - 3000)

    def test_proposed_distribution(self):
        self.head['btb_fund'].default_percent = 60
        self.head['erq'].default_percent = 15
        submission = self._submit(self._ship(self._create_export_lc()))
        realization = self.env['export.proceeds.realization'].browse(submission.action_create_realization()['res_id'])
        self.assertEqual(
            {line.head_id: line.amount_currency for line in realization.line_ids},
            {self.head['btb_fund']: 6000, self.head['erq']: 1500, self.head['bdt_account']: 2500},
        )
        self.assertEqual(submission.action_create_realization()['res_id'], realization.id, 'the draft is reused')
        with Form(realization) as form:
            form.exchange_rate = 121
        self.assertAlmostEqual(realization.amount_company, 1210000)

    def test_cancel_realization(self):
        shipment = self._ship(self._create_export_lc())
        submission = self._submit(shipment)
        realization = self._realize(submission, {'bdt_account': 10000})
        realization.action_cancel()
        self.assertEqual((submission.state, shipment.state, shipment.outstanding_amount), ('submitted', 'submitted', 10000))
        self.assertEqual((realization.move_id.state, shipment.invoice_id.payment_state), ('cancel', 'not_paid'))
        self._realize(submission, {'bdt_account': 10000})
        self.assertEqual(submission.state, 'realized')

    def test_bill_purchase(self):
        submission = self._submit(self._ship(self._create_export_lc()))
        submission.write({
            'purchase_amount': 8000, 'purchase_rate': 121, 'purchase_charge': 5000,
            'purchase_journal_id': self.bank_journal.id, 'purchase_date': '2026-03-25',
        })
        submission.action_post_bill_purchase()
        self.assertAlmostEqual(self._balance(self.bank_journal.default_account_id), 963000)
        self.assertAlmostEqual(self._balance(self.company.export_bill_purchase_account_id), -968000)
        with self.assertRaises(UserError):
            self._realize(submission, {'bill_purchase': 9000, 'bdt_account': 1000})
        with self.assertRaises(UserError):
            submission.action_cancel()
        realization = self.env['export.proceeds.realization'].browse(submission.action_create_realization()['res_id'])
        realization.exchange_rate = 122
        self.assertEqual(realization.line_ids.mapped('amount_currency'), [8000, 2000])
        realization.action_post()
        self.assertAlmostEqual(self._balance(self.company.export_bill_purchase_account_id), 0)
        self.assertAlmostEqual(submission.purchase_outstanding_amount, 0)
        self.assertAlmostEqual(realization.exchange_difference, 8000 + 4000)

    def test_local_currency_charge(self):
        """The bank deducts 500 BDT from the converted amount."""
        submission = self._submit(self._ship(self._create_export_lc()))
        realization = self.env['export.proceeds.realization'].create({
            'submission_id': submission.id, 'amount_currency': 10000, 'exchange_rate': 120,
            'line_ids': [
                Command.create({'head_id': self.head['bdt_account'].id, 'amount_currency': 10000, 'amount_company': 1199500}),
                Command.create({'head_id': self.head['bank_charge'].id, 'amount_currency': 0, 'amount_company': 500}),
            ],
        })
        realization.action_post()
        self.assertAlmostEqual(realization.exchange_difference, 0)
        self.assertAlmostEqual(self._head_balance('bank_charge'), 500)

    def test_foreign_currency_erq_account(self):
        account = self.head['erq'].with_company(self.company).account_id
        account.currency_id = self.usd
        submission = self._submit(self._ship(self._create_export_lc()))
        realization = self._realize(submission, {'erq': 10000})
        line = realization.move_id.line_ids.filtered(lambda l: l.account_id == account)
        self.assertEqual((line.currency_id, line.amount_currency, line.balance), (self.usd, 10000, 1220000))

    def test_btb_fund_pays_import_lc(self):
        """Full circle: export proceeds in the BTB fund settle the back-to-back LC."""
        lc = self._create_export_lc()
        import_lc = self._open_btb(lc, 5000)
        self._realize(self._submit(self._ship(lc)), {'btb_fund': 5000, 'bdt_account': 5000})
        fund_journal = self.env['account.journal'].search(
            [('code', '=', 'BTBF'), ('company_id', '=', self.company.id)])
        self._settle(import_lc, cash_paid=610000, bank_journal_id=fund_journal.id)
        self.assertTrue(import_lc.is_fully_settled)
        self.assertAlmostEqual(self._head_balance('btb_fund'), 0)

    def test_cash_incentive(self):
        lc = self._create_export_lc()
        realization = self._realize(self._submit(self._ship(lc)), {'short_realization': 500, 'bdt_account': 9500})
        scheme = self.env['export.incentive.scheme'].create({'name': 'RMG', 'rate_percent': 1.5, 'tax_percent': 10})
        incentive = self.env['export.cash.incentive'].create({
            'realization_id': realization.id, 'scheme_id': scheme.id, 'claim_date': '2026-05-01',
            'journal_id': self.bank_journal.id,
        })
        self.assertEqual((incentive.base_amount, str(incentive.claim_deadline)), (9500, '2026-10-17'))
        self.assertAlmostEqual(incentive.claim_amount, 9500 * 122 * 0.015)
        before = self._balance(self.bank_journal.default_account_id)
        incentive.action_claim()
        with self.assertRaises(UserError):
            realization.action_cancel()
        incentive.approved_amount = 17000
        incentive.action_approve()
        self.assertAlmostEqual(self._balance(self.company.export_incentive_receivable_account_id), 17000)
        incentive.action_receive()
        self.assertAlmostEqual(self._balance(self.company.export_incentive_receivable_account_id), 0)
        self.assertAlmostEqual(self._balance(self.bank_journal.default_account_id) - before, 15300)
        self.assertAlmostEqual(self._balance(self.company.lc_ait_receivable_account_id), 1700)
        late = incentive.copy({'claim_date': '2026-12-01'})
        with self.assertRaises(UserError):
            late.action_claim()

    def test_deemed_export(self):
        self.company.country_id = self.env.ref('base.bd')
        garments = self.env['res.partner'].create({'name': 'Local Garments', 'country_id': self.env.ref('base.bd').id})
        lc = self._create_export_lc(self._create_order(garments), customer_ud_number='UD-5')
        self.assertEqual(lc.export_type, 'deemed')
        shipment = self._create_shipment(lc)
        shipment.write({'exp_number': False, 'transport_mode': 'land'})
        shipment.action_confirm()
        self.assertIn('Truck Receipt', shipment.document_ids.mapped('name'))
        self.assertNotIn('EXP Form', shipment.document_ids.mapped('name'))
        shipment.action_mark_shipped()
        submission = self._submit(shipment)
        self._realize(submission, {'bdt_account': 10000})
        self.assertEqual(submission.state, 'realized')

    def test_sales_contract_replaced_by_lc(self):
        lc = self._create_export_lc(document_type='sales_contract', lc_number=False, contract_number='SC-1')
        self.assertEqual(lc.display_name, 'SC-1')
        with self.assertRaises(UserError):
            lc.action_convert_to_lc()
        lc.lc_number = 'NEW-LC'
        lc.action_convert_to_lc()
        self.assertEqual((lc.document_type, lc.display_name, lc.order_count), ('export_lc', 'NEW-LC', 1))

    def test_usance_maturity(self):
        lc = self._create_export_lc(lc_type_id=self.env.ref('lc_flow.lc_type_usance_90').id)
        shipment = self._ship(lc)
        self.assertEqual(str(shipment.invoice_id.invoice_date_due), '2026-06-08')
        submission = self._submit(shipment)
        self.assertEqual(str(submission.maturity_date), '2026-06-18')
        submission.acceptance_date = '2026-03-30'
        submission.action_mark_accepted()
        self.assertEqual(str(submission.maturity_date), '2026-06-28')

    def test_utilization_declaration(self):
        lc = self._create_export_lc()
        import_lc = self._open_btb(lc, 5000)
        declaration = self.env['export.utilization.declaration'].create({
            'export_lc_id': lc.id, 'ud_number': 'UD1', 'ud_date': '2026-02-15',
            'line_ids': [Command.create({'product_id': self.fabric.id, 'approved_qty': 450})],
        })
        shipment = self.env['lc.shipment'].browse(import_lc.action_create_shipment()['res_id'])
        self.assertEqual(declaration.line_ids.imported_qty, 0)
        shipment.shipment_date = '2026-03-01'
        shipment.action_book()
        declaration.line_ids.invalidate_recordset()
        self.assertEqual((declaration.line_ids.imported_qty, declaration.line_ids.balance_qty), (500, -50))
        declaration.action_submit()
        declaration.action_approve()

    # ------------------------------------------------------------------ controls
    def test_btb_limit(self):
        lc = self._create_export_lc()
        self.assertEqual(lc.btb_limit_amount, 7500)
        import_lc = self._open_btb(lc, 7000)
        self.assertEqual((lc.btb_used_amount, lc.btb_available_amount), (7000, 500))
        with self.assertRaises(ValidationError):
            self._open_btb(lc, 1000)
        with self.assertRaises(ValidationError):
            import_lc.lc_amount = 8000
        with self.assertRaises(ValidationError):
            lc.btb_limit_percent = 50
        lc.action_approve_btb_over_limit()
        self._open_btb(lc, 1000)
        self.assertEqual(lc.btb_available_amount, -500)
        import_lc.action_cancel()
        self.assertEqual(lc.btb_used_amount, 1000)
        with self.assertRaises(UserError):
            lc.action_cancel()

    def test_btb_in_other_currency(self):
        lc = self._create_export_lc()
        import_lc = self._open_btb(lc, 1000)
        import_lc.write({'currency_id': self.bdt.id, 'lc_amount': 240000})
        self.assertAlmostEqual(lc.btb_used_amount, 2000)

    def test_shipment_limits(self):
        lc = self._create_export_lc()
        shipment = self._create_shipment(lc, (601, 399))
        with self.assertRaises(ValidationError):  # order quantity
            shipment.action_confirm()
        shipment.line_ids[1].product_qty = 400
        with self.assertRaises(ValidationError):  # LC amount
            shipment.action_confirm()
        self._amend(lc, 'lc_amount', new_amount=11000)
        with self.assertRaises(ValidationError):
            shipment.action_confirm()
        lc.tolerance_percent = 5
        shipment.action_confirm()
        with self.assertRaises(ValidationError):
            self._amend(lc, 'lc_amount', new_amount=5000)

    def test_late_shipment_and_expiry(self):
        lc = self._create_export_lc()
        shipment = self._create_shipment(lc)
        with self.assertRaises(ValidationError):
            shipment.shipment_date = '2026-05-05'
        amendment = self._amend(lc, 'latest_shipment_date', new_date='2026-05-10')
        self.assertEqual(str(amendment.old_date), '2026-04-30')
        self.assertTrue(amendment.name.startswith('EAM/'))
        shipment.shipment_date = '2026-05-05'
        shipment.action_confirm()
        shipment.action_mark_shipped()
        shipment.document_ids.is_ready = True
        submission = self.env['export.bank.submission'].browse(shipment.action_submit_to_bank()['res_id'])
        submission.submission_date = '2026-06-01'
        with self.assertRaises(UserError):
            submission.action_submit()

    def test_required_data(self):
        lc = self._create_export_lc()
        shipment = self._create_shipment(lc)
        shipment.exp_number = False
        shipment.action_confirm()
        with self.assertRaises(UserError):
            shipment.action_mark_shipped()
        shipment.exp_number = 'EXP'
        self.env['export.packing.line'].create({
            'shipment_id': shipment.id, 'shipment_line_id': shipment.line_ids[0].id, 'carton_from': 1, 'carton_to': 2,
            'qty_per_carton': 50,
        })
        with self.assertRaises(UserError):
            shipment.action_mark_shipped()
        shipment.packing_line_ids.unlink()
        shipment.action_mark_shipped()
        self.assertTrue(shipment.is_delivery_mismatch, 'nothing was delivered yet')
        submission = self.env['export.bank.submission'].browse(shipment.action_submit_to_bank()['res_id'])
        with self.assertRaises(UserError):
            submission.action_submit()

    def test_mixed_cartons_count_once(self):
        shipment = self._create_shipment(self._create_export_lc())
        red, blue = shipment.line_ids
        self.env['export.packing.line'].create([
            {'shipment_id': shipment.id, 'shipment_line_id': line.id, 'carton_from': start, 'carton_to': end, 'qty_per_carton': 1}
            for line, start, end in ((red, 1, 10), (blue, 10, 12), (red, 12, 12), (blue, 20, 21))
        ])
        self.assertEqual(shipment.total_cartons, 14)

    def test_reset_shipment_deletes_draft_invoice(self):
        lc = self._create_export_lc()
        shipment = self._create_shipment(lc)
        shipment.action_confirm()
        invoice = shipment.invoice_id
        shipment.action_reset_to_draft()
        self.assertFalse(invoice.exists())
        self.assertEqual(lc.shipped_amount, 0)
        shipment.action_confirm()
        self.assertTrue(shipment.invoice_id)
        shipment.action_cancel()
        self.assertEqual(lc.shipped_amount, 0)

    def test_payment_without_bank_submission(self):
        """A TT payment registered on the invoice also closes the shipment value."""
        lc = self._create_export_lc()
        shipment = self._ship(lc)
        self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=shipment.invoice_id.ids).create({})._create_payments()
        self.assertEqual((shipment.outstanding_amount, lc.realized_amount), (0, 10000))

    # ------------------------------------------------------------------ rights and reports
    def test_user_rights(self):
        commercial = new_test_user(self.env, 'export_user', groups='srijon_export_lc.group_export_user')
        accountant = new_test_user(
            self.env, 'export_accountant', groups='srijon_export_lc.group_export_user,account.group_account_invoice')
        lc = self._create_export_lc()
        shipment = self.env['export.shipment'].with_user(commercial).browse(
            lc.with_user(commercial).action_create_shipment()['res_id'])
        shipment.write({'exp_number': 'E', 'bl_awb_number': 'B', 'shipment_date': '2026-03-10'})
        shipment.action_confirm()
        shipment.action_mark_shipped()
        self.assertEqual((shipment.state, shipment.sudo().invoice_id.state), ('shipped', 'draft'))
        shipment.document_ids.is_ready = True
        submission = self.env['export.bank.submission'].with_user(commercial).browse(
            shipment.action_submit_to_bank()['res_id'])
        submission.submission_date = '2026-03-20'
        with self.assertRaises(UserError):
            submission.action_submit()
        shipment.with_user(accountant).action_post_invoice()
        submission.action_submit()
        realization = self.env['export.proceeds.realization'].with_user(accountant).browse(
            submission.with_user(accountant).action_create_realization()['res_id'])
        with self.assertRaises(AccessError):
            realization.with_user(commercial).action_post()
        realization.action_post()
        self.assertEqual(submission.state, 'realized')
        with self.assertRaises(AccessError):
            lc.with_user(new_test_user(self.env, 'outsider', groups='base.group_user')).read(['lc_amount'])

    def test_multi_company_isolation(self):
        lc = self._create_export_lc()
        other = self.env['res.company'].create({'name': 'Other Garments'})
        user = new_test_user(
            self.env, 'other_user', groups='srijon_export_lc.group_export_user',
            company_id=other.id, company_ids=[Command.set(other.ids)])
        self.assertFalse(self.env['export.lc'].with_user(user).search([('id', '=', lc.id)]))

    def test_reports(self):
        lc = self._create_export_lc()
        shipment = self._create_shipment(lc)
        shipment.line_ids.pcs_per_carton = 50
        shipment.action_generate_packing_list()
        shipment.action_confirm()
        shipment.action_mark_shipped()
        submission = self._submit(shipment)
        realization = self._realize(submission, {'bdt_account': 10000})
        Report = self.env['ir.actions.report']
        for name, record, expected in (
            ('commercial_invoice', shipment, 'Ten Thousand'),
            ('packing_list', shipment, 'Polo Shirt'),
            ('bill_of_exchange', shipment, 'City Bank'),
            ('beneficiary_certificate', shipment, shipment.commercial_invoice_number),
            ('delivery_challan', shipment, 'Truck Driver'),
            ('bank_forwarding_letter', submission, 'Bill of Lading'),
            ('realization_statement', realization, 'Current Account'),
            ('export_lc_statement', lc, submission.display_name),
        ):
            with self.subTest(report=name):
                html = Report._render_qweb_html(f'srijon_export_lc.report_{name}', record.ids)[0].decode()
                self.assertIn(expected, html)

    def test_query_count_does_not_grow_with_lines(self):
        """Lists must stay fast: reading many shipments costs the same number of queries as one."""
        lc = self._create_export_lc()
        shipments = self.env['export.shipment']
        for _index in range(4):
            shipments |= self._create_shipment(lc, (10, 10))
        shipments.action_confirm()
        fnames = ['total_qty', 'amount_total', 'outstanding_amount', 'is_delivery_mismatch', 'picking_count']
        counts = []
        for records in (shipments[:1], shipments):
            self.env.flush_all()
            self.env.invalidate_all()
            start = self.env.cr.sql_log_count
            records.read(fnames)
            counts.append(self.env.cr.sql_log_count - start)
        self.assertLessEqual(counts[1], counts[0] + 1)
