from odoo import Command, fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import ImportLcCommon


@tagged('post_install', '-at_install', 'lc_flow')
class TestImportLcFlow(ImportLcCommon):

    # ------------------------------------------------------------------ operations
    def test_full_import(self):
        lc, shipment, _bill = self._import_full_lc()
        company = self.company
        self.assertEqual((lc.pi_ids.state, lc.state, shipment.state), ('lc_opened', 'fully_shipped', 'received'))
        self.assertAlmostEqual(lc.lc_amount_company, 1200000)
        self.assertAlmostEqual(lc.required_margin_amount, 120000)
        self.assertAlmostEqual(self._balance(company.lc_margin_account_id), 120000)
        self.assertAlmostEqual(self._balance(company.lc_bank_charges_account_id), 5000)
        self.assertAlmostEqual(self._balance(company.lc_vat_receivable_account_id), 180000)
        self.assertAlmostEqual(self._balance(company.lc_ait_receivable_account_id), 60000)
        self.assertEqual(shipment.total_received_qty, 1000)
        self.assertAlmostEqual(self._land_cost(shipment).amount_total, 96000)
        self.assertAlmostEqual(self.fabric.total_value, 1296000)
        self.assertAlmostEqual(shipment.total_landed_cost_bdt, 1296000)

    def test_lc_amount_limit_and_tolerance(self):
        _pi, lc = self._create_lc()
        self._create_shipment(lc, 600)
        self.assertEqual(lc.state, 'partial_shipped')
        second = self._create_shipment(lc)
        self.assertEqual((second.line_ids.product_qty, lc.state), (400, 'fully_shipped'))
        with self.assertRaises(ValidationError):
            self._set_line(second, product_qty=401)
        lc.tolerance_percent = 5
        self._set_line(second, product_qty=450)

    def test_partial_shipment_not_allowed(self):
        _pi, lc = self._create_lc(allow_partial_shipment=False)
        self._create_shipment(lc, 600)
        with self.assertRaises(UserError):
            lc.action_create_shipment()

    def test_document_mismatch_needs_note(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc)
        self._set_line(shipment, pl_qty=990)
        with self.assertRaises(UserError):
            shipment.action_mark_cleared()
        shipment.mismatch_note = 'Accepted by buyer'
        shipment.action_mark_cleared()

    def test_demurrage(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc)
        shipment.write({
            'actual_arrival_date': fields.Date.subtract(fields.Date.today(), days=10), 'port_daily_rate_bdt': 1000,
        })
        self.assertEqual((shipment.demurrage_risk_level, shipment.estimated_demurrage_bdt), ('critical', 7000))

    def test_lc_user_can_run_the_flow(self):
        user = new_test_user(self.env, 'lc_user', groups='lc_flow.group_lc_user')
        pi = self.env['lc.proforma.invoice'].with_user(user).create({
            'pi_number': 'P', 'partner_id': self.supplier.id, 'currency_id': self.usd.id,
            'line_ids': [Command.create({
                'product_id': self.fabric.id, 'uom_id': self.fabric.uom_id.id, 'product_qty': 5, 'price_unit': 2,
            })],
        })
        pi.action_confirm()
        lc = self.env['lc.application'].with_user(user).browse(pi.action_create_lc()['res_id'])
        lc.write({'lc_number': 'Z', 'issue_date': '2026-02-10', 'expiry_date': '2026-05-20'})
        lc.action_submit()
        lc.sudo().action_open()
        pi.action_create_purchase_order()
        shipment = self.env['lc.shipment'].with_user(user).browse(lc.action_create_shipment()['res_id'])
        shipment.bl_awb_number = 'B'
        shipment.action_book()
        shipment.action_mark_in_transit()
        self.assertEqual(lc.margin_balance, 0)

    def test_purchase_order_created_after_lc(self):
        pi, lc = self._create_lc(po_first=False)
        shipment = self._create_shipment(lc)
        pi.action_create_purchase_order()
        self.assertTrue(pi.purchase_order_ids)
        self.assertEqual(lc.purchase_order_ids, pi.purchase_order_ids)
        self.assertEqual(shipment.purchase_order_id, pi.purchase_order_ids)

    def test_received_qty_without_link_on_receipt(self):
        _pi, lc = self._create_lc()
        first = self._create_shipment(lc, 600)
        picking = self._receive(lc.purchase_order_ids, 600)
        first.action_mark_received()
        second = self._create_shipment(lc)
        second.action_mark_received()
        self.assertEqual(picking.lc_shipment_id, first)
        self.assertEqual((first.total_received_qty, second.total_received_qty), (600, 0))

    def test_received_qty_is_split_over_lines_of_same_product(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc, 600)
        shipment.write({'line_ids': [Command.create({
            'product_id': self.fabric.id, 'uom_id': self.fabric.uom_id.id, 'product_qty': 400, 'price_unit': 10,
        })]})
        self._receive(lc.purchase_order_ids, 900, shipment)
        shipment.action_mark_received()
        self.assertEqual(shipment.line_ids.mapped('received_qty'), [600, 300])

    # ------------------------------------------------------------------ controls
    def test_late_shipment(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc)
        with self.assertRaises(ValidationError):
            shipment.shipment_date = '2026-05-10'
        amendment = self.env['lc.amendment'].create({
            'lc_id': lc.id, 'amendment_type': 'latest_shipment_date', 'new_date': '2026-05-15', 'reason': 'Delay',
        })
        amendment.action_approve()
        amendment.action_apply()
        shipment.shipment_date = '2026-05-10'

    def test_late_shipment_cannot_be_booked(self):
        _pi, lc = self._create_lc()
        with self.assertRaises(ValidationError):
            self._create_shipment(lc, date='2026-05-01')

    def test_amount_amendment(self):
        _pi, lc = self._create_lc()
        self._create_shipment(lc, 900)
        increase, decrease = self.env['lc.amendment'].create([
            {'lc_id': lc.id, 'amendment_type': 'lc_amount', 'new_amount': amount, 'reason': 'Order change'}
            for amount in (12000, 5000)
        ])
        (increase | decrease).action_approve()
        increase.action_apply()
        self.assertEqual((lc.lc_amount, increase.old_amount), (12000, 10000))
        self.assertAlmostEqual(lc.lc_amount_company, 1440000)
        with self.assertRaises(ValidationError):
            decrease.action_apply()

    # ------------------------------------------------------------------ accounting
    def test_settlement_pays_supplier_bill(self):
        lc, _shipment, bill = self._import_full_lc()
        self._settle(lc)
        self.assertTrue(lc.is_fully_settled)
        self.assertEqual((bill.payment_state, bill.amount_residual), ('paid', 0))
        self.assertAlmostEqual(lc.recorded_fx_diff, 20000)

    def test_settlement_with_other_bill_rate(self):
        self._set_usd_rate('2026-03-15', 121)
        lc, _shipment, bill = self._import_full_lc()
        self._settle(lc)
        payable = self.supplier.property_account_payable_id
        self.assertEqual(bill.payment_state, 'paid')
        self.assertAlmostEqual(self._balance(payable, self.supplier), 0)
        self.assertAlmostEqual(lc.recorded_fx_diff, 10000)

    def test_settlement_in_two_parts(self):
        lc, _shipment, bill = self._import_full_lc()
        self._settle(lc, lc_fcy_amount=4000)
        self.assertEqual((bill.payment_state, bill.amount_residual), ('partial', 6000))
        self.assertFalse(lc.is_fully_settled)
        self._settle(lc)
        self.assertEqual(bill.payment_state, 'paid')
        self.assertAlmostEqual(self._balance(self.supplier.property_account_payable_id, self.supplier), 0)

    def test_settlement_before_supplier_bill(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc)
        self._settle(lc)
        bill = self._create_supplier_bill(shipment)
        self.assertEqual(bill.payment_state, 'paid')
        self.assertAlmostEqual(self._balance(self.supplier.property_account_payable_id, self.supplier), 0)

    def test_settlement_limits(self):
        lc, _shipment, _bill = self._import_full_lc()
        with self.assertRaises(UserError):
            self._settle(lc, lc_fcy_amount=15000)
        with self.assertRaises(UserError):
            self._settle(lc, margin_used=500000)
        self._settle(lc, margin_used=120000)
        self.assertAlmostEqual(lc.margin_balance, 0)
        self.assertAlmostEqual(self._balance(self.company.lc_margin_account_id), 0)

    def test_total_acquisition_cost(self):
        lc, _shipment, _bill = self._import_full_lc()
        self.assertAlmostEqual(lc.summary_total_acquisition_bdt, 1296000 + 5000)
        _pi, unshipped_lc = self._create_lc()
        self.assertAlmostEqual(unshipped_lc.summary_total_acquisition_bdt, 1200000)

    def test_landed_cost_is_not_doubled(self):
        _lc, shipment, _bill = self._import_full_lc()
        draft = shipment.action_create_landed_cost()['res_id']
        self.assertEqual(shipment.action_create_landed_cost()['res_id'], draft, 'the open draft is reused')
        self._land_cost(shipment)
        with self.assertRaises(UserError):
            shipment.action_create_landed_cost()
        self.assertAlmostEqual(self.fabric.total_value, 1296000)
        self.assertAlmostEqual(self._balance(self.company.lc_clearing_account_id), 0)
        self.assertAlmostEqual(shipment.clearing_variance_bdt, 0)

    def test_duty_landed_after_freight(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc)
        clearance = self.env['lc.customs.clearance'].create({
            'shipment_id': shipment.id, 'cnf_agent_id': self.agent.id, 'be_number': 'B',
        })
        self._receive(lc.purchase_order_ids, 1000, shipment)
        self._create_bill(shipment, self.agent, 'freight', self.freight, 1, 24000)
        self._land_cost(shipment)
        clearance.duty_line_ids = [Command.create({'duty_type': 'cd', 'name': 'cd', 'amount': 60000})]
        self._land_cost(shipment)
        self.assertAlmostEqual(self.fabric.total_value, 1284000)

    def test_duty_billed_by_agent(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc)
        clearance = self._clear_customs(shipment, is_duty_billed_by_agent=True)
        clearance.action_post_vat_ait_entry()
        self.assertFalse(clearance.duty_move_id)
        self.assertFalse(clearance.is_payment_entry_pending)
        self._receive(lc.purchase_order_ids, 1000, shipment)
        self._create_bill(shipment, self.agent, 'duty', self.duty, 1, 60000)
        self.assertAlmostEqual(self._land_cost(shipment).amount_total, 60000)
        self.assertAlmostEqual(self._balance(self.company.lc_clearing_account_id), 0)

    def test_cancel_needs_margin_release(self):
        _pi, lc = self._create_lc(actual_margin_paid=1000)
        lc.action_post_margin_charges()
        with self.assertRaises(UserError):
            lc.action_cancel()
        lc.action_release_margin()
        lc.action_cancel()
        self.assertEqual(lc.state, 'cancelled')
        self.assertAlmostEqual(self._balance(self.company.lc_margin_account_id), 0)
