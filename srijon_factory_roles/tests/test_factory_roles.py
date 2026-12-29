from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools.safe_eval import safe_eval

from odoo.addons.lc_flow.tests.common import ImportLcCommon
from odoo.addons.srijon_export_lc.tests.common import ExportLcCommon

from ..models.base import PRICE_FIELDS
from .common import create_role_users


@tagged('post_install', '-at_install', 'srijon_factory_roles')
class TestFactoryRoles(ExportLcCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.users = create_role_users(cls.env)

    def _as(self, role, records):
        return records.with_user(self.users[role])

    def _assert_denied(self, role, records, *methods):
        for method in methods:
            with self.subTest(role=role, model=records._name, method=method), self.assertRaises(AccessError):
                getattr(self._as(role, records), method)()

    def _create_documents(self):
        """One document of every kind, each with real data."""
        export_lc = self._create_export_lc()
        shipment = self._ship(export_lc)
        submission = self._submit(shipment)
        realization = self._realize(submission, {'bdt_account': 10000})
        import_lc = self._open_btb(export_lc, 5000)
        import_shipment = ImportLcCommon._create_shipment(self, import_lc)
        clearance = self._clear_customs(import_shipment)
        amendment = self._amend(export_lc, 'expiry_date', new_date='2026-06-30')
        return [export_lc, shipment, submission, realization, import_lc, import_lc.pi_ids, amendment,
                import_shipment, clearance, import_lc.purchase_order_ids, export_lc.sale_order_ids]

    # ------------------------------------------------------------------ rights
    def test_expected_rights(self):
        """Every role: what it may create, change and only read."""
        expected = {
            'merchandiser': {'sale.order': 'cru', 'product.template': 'crud', 'export.lc': 'r', 'lc.application': 'r', 'srijon.payslip': ''},
            'commercial_officer': {'export.lc': 'cru', 'lc.application': 'cru', 'srijon.payslip': ''},
            'commercial_manager': {'export.lc': 'crud', 'lc.application': 'crud', 'srijon.payslip': ''},
            'accounts': {'export.proceeds.realization': 'cru', 'lc.application': 'ru', 'export.lc': 'r', 'account.move': 'crud', 'srijon.payslip': ''},
            # Odoo itself lets stock users read the orders of their receipts and deliveries.
            'store': {'stock.picking': 'crud', 'export.lc': '', 'lc.shipment': '', 'purchase.order': 'r', 'sale.order': 'ru'},
            'payroll_officer': {'srijon.payslip': 'cru', 'hr.employee': 'crud', 'lc.application': ''},
            'payroll_manager': {'srijon.payslip': 'crud', 'srijon.salary.rule': 'crud', 'lc.application': ''},
            'auditor': {'srijon.payslip': 'r', 'lc.application': 'r', 'export.lc': 'r', 'account.move': 'r', 'sale.order': 'r'},
        }
        operations = {'c': 'create', 'r': 'read', 'u': 'write', 'd': 'unlink'}
        for role, models in expected.items():
            for model, rights in models.items():
                actual = ''.join(
                    letter for letter, operation in operations.items()
                    if self._as(role, self.env[model]).has_access(operation))
                with self.subTest(role=role, model=model):
                    self.assertEqual(actual, rights)

    def test_read_only_groups_never_change_data(self):
        """Compared with an ordinary employee, the auditor may only change report wizards."""
        employee = self.env.ref('base.group_user')
        extra = self.users['auditor'].all_group_ids - employee.all_implied_ids
        changing = self.env['ir.access'].search([('group_id', 'in', extra.ids)]).filtered(
            lambda access: set(access.operation) & set('cud'))
        documents = {
            model for model in changing.model_id.mapped('model')
            if model in self.env and not self.env[model]._transient}
        self.assertFalse(documents)

    def test_one_role_per_user(self):
        user = self.users['store']
        with self.assertRaises(ValidationError):
            user.group_ids = [Command.link(self.env.ref('srijon_factory_roles.role_accounts').id)]
        with self.assertRaises(ValidationError):
            self.env.ref('srijon_factory_roles.role_accounts').user_ids = [Command.link(user.id)]

    def test_owner_can_combine_roles(self):
        """A small factory: one person does Commercial and Accounts."""
        action = self.env.ref('srijon_factory_roles.factory_role_action')
        form = Form(
            self.env['res.groups'].with_context(safe_eval(action.context)),
            view='srijon_factory_roles.factory_role_view_form')
        form.name = 'Commercial and Accounts'
        form.implied_ids.add(self.env.ref('srijon_factory_roles.role_commercial_officer'))
        form.implied_ids.add(self.env.ref('srijon_factory_roles.role_accounts'))
        role = form.save()
        self.assertEqual(role.privilege_id, self.env.ref('srijon_factory_roles.privilege_factory_role'))
        user = self.users['store']
        user.group_ids = [
            Command.unlink(self.env.ref('srijon_factory_roles.role_store').id), Command.link(role.id)]
        self.assertTrue(user.has_group('srijon_export_lc.group_export_user'))
        self.assertTrue(user.has_group('account.group_account_invoice'))
        self.assertFalse(user.has_group('stock.group_stock_user'))

    # ------------------------------------------------------------------ work of each role
    def test_import_lc_by_three_roles(self):
        _pi, lc = self._create_lc_draft()
        self._assert_denied('commercial_officer', lc, 'action_open', 'action_cancel')
        self._assert_denied('merchandiser', lc, 'action_submit')
        self._as('commercial_officer', lc).action_submit()
        self._as('commercial_manager', lc).action_open()
        self._assert_denied('commercial_manager', lc, 'action_post_margin_charges')
        self._assert_denied('accounts', lc, 'action_close')
        self._as('accounts', lc).action_post_margin_charges()
        self.assertEqual(lc.margin_move_id.state, 'posted')
        self._as('accounts', self.env['lc.settlement.wizard']).with_context(
            **self._as('accounts', lc).action_open_settlement_wizard()['context'],
        ).create({'settlement_rate': 120, 'margin_used': 120000, 'cash_paid': 1080000}).action_confirm()
        self.assertTrue(lc.is_fully_settled)
        self._as('commercial_manager', lc).action_close()

    def _create_lc_draft(self):
        pi, lc = self._create_import_lc(actual_margin_paid=120000)
        lc.state = 'draft'
        return pi, lc

    def test_export_by_two_roles(self):
        lc = self._create_export_lc()
        shipment = self._as('commercial_officer', self._create_shipment(lc))
        shipment.action_confirm()
        shipment.action_mark_shipped()
        self._as('accounts', shipment).action_post_invoice()
        submission = self._as('commercial_officer', self._submit(shipment))
        realization = self._as('accounts', self.env['export.proceeds.realization']).browse(
            self._as('accounts', submission).action_create_realization()['res_id'])
        realization.action_post()
        self.assertEqual((submission.state, shipment.state), ('realized', 'realized'))

    def test_accounts_posts_duty_and_landed_cost(self):
        _pi, lc = self._create_import_lc()
        shipment = ImportLcCommon._create_shipment(self, lc)
        clearance = self._clear_customs(shipment)
        self._receive(lc.purchase_order_ids, 1000, shipment)
        self._assert_denied('commercial_manager', clearance, 'action_post_vat_ait_entry')
        self._as('accounts', clearance).action_post_vat_ait_entry()
        self._assert_denied('commercial_officer', shipment, 'action_create_landed_cost')
        action = self._as('accounts', shipment).action_create_landed_cost()
        cost = self._as('accounts', self.env['stock.landed.cost']).browse(action['res_id'])
        cost.button_validate()
        self.assertEqual(cost.state, 'done')

    def test_store_receives_without_seeing_prices(self):
        _pi, lc = self._create_import_lc()
        shipment = ImportLcCommon._create_shipment(self, lc)
        order = lc.purchase_order_ids
        order.button_confirm()
        picking = self._as('store', order.picking_ids)
        picking.sudo().lc_shipment_id = shipment
        Form(picking)
        picking.move_ids.write({'quantity': 1000, 'picked': True})
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        for model, view_type in (
            ('product.template', 'form'), ('product.template', 'list'), ('product.template', 'kanban'),
            ('product.product', 'form'), ('product.product', 'list'),
            ('purchase.order', 'form'), ('purchase.order', 'list'), ('sale.order', 'form'),
        ):
            arch, _view = self._as('store', self.env[model])._get_view(view_type=view_type)
            prices = [field for field in arch.xpath('//field') if field.get('name') in PRICE_FIELDS]
            with self.subTest(model=model, view_type=view_type):
                self.assertTrue(all(field.get('invisible') == '1' for field in prices))
        Form(self._as('store', self.fabric))

    def test_ticks_do_not_open_manager_decisions(self):
        """Even with every tick, a role without the manager group cannot open an LC."""
        _pi, lc = self._create_lc_draft()
        lc.action_submit()
        role = self.env.ref('srijon_factory_roles.role_merchandiser')
        import_lc = self.env.ref('srijon_factory_roles.document_import_lc')
        role.access_line_ids.filtered(lambda line: line.document_id == import_lc).write({
            'can_create': True, 'can_write': True, 'can_unlink': True})
        self.assertTrue(self._as('merchandiser', lc).has_access('write'))
        self._assert_denied('merchandiser', lc, 'action_open', 'action_cancel')
        decision = self.env.ref('srijon_factory_roles.decision_import_lc')
        self.assertNotIn(decision, role.decision_ids)
        self.assertIn(decision, self.env.ref('srijon_factory_roles.role_commercial_manager').decision_ids)

    # ------------------------------------------------------------------ screens
    def test_documents_open_without_error(self):
        documents = self._create_documents()
        for role in ('merchandiser', 'commercial_officer', 'commercial_manager', 'accounts', 'auditor'):
            for document in documents:
                with self.subTest(role=role, model=document._name):
                    self.env.invalidate_all()
                    Form(self._as(role, document))

    def test_viewer_gets_no_workflow_buttons(self):
        def header_buttons(role):
            arch, _view = self._as(role, self.env['export.lc'])._get_view(view_type='form')
            return arch.xpath('//header//button')

        self.assertFalse(header_buttons('merchandiser'))
        self.assertTrue(header_buttons('commercial_officer'))
