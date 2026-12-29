from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import ExportLcCommon


@tagged('post_install', '-at_install', 'srijon_export_lc')
class TestExportLcAccessRights(ExportLcCommon):
    """A user must not get around the manager or the accountant through the API."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, 'export_plain', groups='srijon_export_lc.group_export_user')
        cls.manager = new_test_user(cls.env, 'export_boss', groups='srijon_export_lc.group_export_manager')
        cls.accountant = new_test_user(
            cls.env, 'export_acc', groups='srijon_export_lc.group_export_user,account.group_account_invoice')

    def _assert_denied(self, records, *methods):
        for method in methods:
            with self.subTest(model=records._name, method=method), self.assertRaises(AccessError):
                getattr(records.with_user(self.user), method)()

    def _assert_not_writable(self, records, **vals):
        for name, value in vals.items():
            for context in ({}, {'lc_workflow': True}):
                with self.subTest(model=records._name, field=name, context=context), self.assertRaises(AccessError):
                    records.with_user(self.user).with_context(**context).write({name: value})

    def test_export_lc(self):
        lc = self._create_export_lc()
        self._assert_denied(
            lc, 'action_activate', 'action_approve_btb_over_limit', 'action_close', 'action_reopen', 'action_cancel')
        self._assert_not_writable(
            lc, state='closed', is_btb_over_limit_approved=True, btb_limit_percent=100, lc_amount=1,
            expiry_date='2027-01-01')
        lc.with_user(self.user).notes = 'Users still edit everything else'
        with self.assertRaises(ValidationError):
            self._open_btb(lc, 9000)
        lc.with_user(self.manager).action_approve_btb_over_limit()
        self.assertEqual(self._open_btb(lc, 9000).state, 'opened')
        lc.with_user(self.manager).action_close()
        lc.with_user(self.manager).action_reopen()
        self.assertEqual(lc.state, 'opened')

    def test_amendment_needs_the_export_manager(self):
        lc = self._create_export_lc()
        amendment = self.env['export.lc.amendment'].with_user(self.user).create({
            'lc_id': lc.id, 'amendment_type': 'expiry_date', 'new_date': '2026-06-30', 'reason': 'Late'})
        self._assert_denied(amendment, 'action_approve', 'action_apply', 'action_reject')
        self._assert_not_writable(amendment, state='approved')
        import_manager = new_test_user(
            self.env, 'import_boss', groups='srijon_export_lc.group_export_user,lc_flow.group_lc_manager')
        with self.assertRaises(AccessError):
            amendment.with_user(import_manager).action_approve()
        amendment.with_user(self.manager).action_approve()
        amendment.with_user(self.manager).action_apply()
        self.assertEqual(str(lc.expiry_date), '2026-06-30')

    def test_bank_and_accounting_steps(self):
        lc = self._create_export_lc()
        shipment = self._ship(lc)
        self._assert_denied(shipment, 'action_post_invoice')
        self._assert_not_writable(shipment, state='realized')
        submission = self._submit(shipment)
        self._assert_denied(submission, 'action_cancel', 'action_post_bill_purchase', 'action_create_realization')
        self._assert_not_writable(submission, state='realized', purchase_move_id=1)
        realization = self.env['export.proceeds.realization'].with_user(self.accountant).browse(
            submission.with_user(self.accountant).action_create_realization()['res_id'])
        self._assert_denied(realization, 'action_post', 'action_cancel')
        self._assert_not_writable(realization, state='posted', move_id=1)
        realization.action_post()
        self.assertEqual((submission.state, shipment.state), ('realized', 'realized'))
        realization.action_cancel()
        self.assertEqual((submission.state, shipment.state), ('submitted', 'submitted'))

    def test_cash_incentive(self):
        realization = self._realize(self._submit(self._ship(self._create_export_lc())), {'bdt_account': 10000})
        scheme = self.env['export.incentive.scheme'].create({'name': 'RMG', 'rate_percent': 1.5, 'tax_percent': 10})
        incentive = self.env['export.cash.incentive'].create({
            'realization_id': realization.id, 'scheme_id': scheme.id, 'claim_date': '2026-05-01'})
        incentive.with_user(self.user).action_claim()
        self._assert_denied(incentive, 'action_approve', 'action_receive')
        self._assert_not_writable(incentive, state='received', approval_move_id=1)
        incentive.with_user(self.accountant).action_approve()
        incentive.with_user(self.accountant).journal_id = self.bank_journal
        incentive.with_user(self.accountant).action_receive()
        self.assertEqual(incentive.state, 'received')
