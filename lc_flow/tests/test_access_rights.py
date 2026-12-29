from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .common import ImportLcCommon


@tagged('post_install', '-at_install', 'lc_flow')
class TestImportLcAccessRights(ImportLcCommon):
    """A user must not get around the manager by calling methods or writing fields through the API."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, 'lc_user', groups='lc_flow.group_lc_user')
        cls.manager = new_test_user(
            cls.env, 'lc_manager', groups='lc_flow.group_lc_manager,account.group_account_manager')

    def _assert_denied(self, records, *methods):
        for method in methods:
            with self.subTest(model=records._name, method=method), self.assertRaises(AccessError):
                getattr(records.with_user(self.user), method)()

    def _assert_not_writable(self, records, **vals):
        for name, value in vals.items():
            # A context key sent by the client must not open the door either.
            for context in ({}, {'lc_workflow': True}, {'lc_workflow': 'WORKFLOW_TOKEN'}):
                with self.subTest(model=records._name, field=name, context=context), self.assertRaises(AccessError):
                    records.with_user(self.user).with_context(**context).write({name: value})

    def test_user_cannot_take_manager_decisions(self):
        _pi, lc = self._create_lc(actual_margin_paid=1000)
        self._assert_denied(
            lc, 'action_open', 'action_close', 'action_cancel', 'action_post_margin_charges', 'action_release_margin',
            'action_open_settlement_wizard')
        self._assert_not_writable(
            lc, state='closed', lc_amount=99999, margin_move_id=1, tolerance_percent=20, issue_date='2026-01-01',
            latest_shipment_date='2026-05-01', expiry_date='2027-05-20', partner_id=self.agent.id,
            currency_id=self.bdt.id)
        lc.with_user(self.user).bank_branch = 'Motijheel'  # other details stay open
        amendment = self.env['lc.amendment'].with_user(self.user).create({
            'lc_id': lc.id, 'amendment_type': 'lc_amount', 'new_amount': 12000, 'reason': 'More fabric'})
        amendment.new_amount = 13000
        self._assert_denied(amendment, 'action_approve', 'action_apply', 'action_reject')
        self._assert_not_writable(amendment, state='approved')
        amendment.with_user(self.manager).action_approve()
        self._assert_not_writable(amendment, new_amount=90000)
        amendment.with_user(self.manager).action_apply()
        self.assertEqual((amendment.state, lc.lc_amount), ('applied', 13000))
        wizard = self.env['lc.settlement.wizard'].with_user(self.user).create({
            'lc_id': lc.id, 'lc_fcy_amount': 100, 'settlement_rate': 120,
            'payable_account_id': self.supplier.property_account_payable_id.id})
        self._assert_denied(wizard, 'action_confirm')

    def test_user_cannot_create_an_open_lc(self):
        vals = {'partner_id': self.supplier.id, 'lc_type_id': self.env['lc.type'].search([], limit=1).id,
                'currency_id': self.usd.id, 'lc_amount': 100}
        Lc = self.env['lc.application'].with_user(self.user)
        for context, extra in (({}, {'state': 'opened'}), ({'default_state': 'opened'}, {})):
            with self.subTest(context=context), self.assertRaises(AccessError):
                Lc.with_context(**context).create({**vals, **extra})
        self.assertEqual(Lc.create({**vals, 'state': 'draft'}).state, 'draft')
        self.assertEqual(Lc.with_user(self.manager).create({**vals, 'state': 'opened'}).state, 'opened')

    def test_shipment_mismatch_and_customs(self):
        _pi, lc = self._create_lc()
        shipment = self._create_shipment(lc).with_user(self.user)
        self._assert_denied(shipment, 'action_approve_mismatch')
        self._assert_not_writable(shipment, state='cleared', mismatch_approved=True)
        shipment.with_user(self.manager).action_approve_mismatch()
        self.assertTrue(shipment.mismatch_approved)
        shipment.write({'line_ids': [Command.update(shipment.line_ids.id, {'product_qty': 900})]})
        self.assertFalse(shipment.mismatch_approved, 'A changed shipment must be approved again')
        clearance = self._clear_customs(shipment)
        self.assertEqual((clearance.state, shipment.state), ('released', 'cleared'))
        self._assert_denied(clearance, 'action_post_vat_ait_entry')
        self._assert_not_writable(clearance, state='delivered', duty_move_id=1)

    def test_manager_runs_the_full_flow(self):
        self.env = self.env(user=self.manager)
        self.fabric, self.supplier, self.agent = (
            record.with_env(self.env) for record in (self.fabric, self.supplier, self.agent))
        _pi, lc = self._create_lc(actual_margin_paid=120000)
        lc.action_post_margin_charges()
        shipment = self._create_shipment(lc)
        self._clear_customs(shipment).action_post_vat_ait_entry()
        self._settle(lc, margin_used=120000, cash_paid=1100000)
        lc.action_close()
        self.assertEqual((lc.state, lc.is_fully_settled), ('closed', True))
