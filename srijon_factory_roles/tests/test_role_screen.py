from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from .common import ROLES, create_role_users


@tagged('post_install', '-at_install', 'srijon_factory_roles')
class TestRoleScreen(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, 'factory_owner', groups='base.group_system')
        cls.env = cls.env(user=cls.owner)
        cls.users = create_role_users(cls.env)

    def _role(self, name):
        return self.env.ref(f'srijon_factory_roles.role_{name}')

    def _line(self, owner, document):
        document = self.env.ref(f'srijon_factory_roles.document_{document}')
        return owner.access_line_ids.filtered(lambda line: line.document_id == document)

    def _last_log(self):
        return self.env['factory.role.log'].search([], limit=1)

    def test_every_tick_is_what_odoo_allows(self):
        """All roles and documents: the screen says the same as the real access check."""
        for role in ROLES:
            for owner in (self._role(role), self.users[role]):
                for line in owner.access_line_ids:
                    records = self.env[line.document_id.model].with_user(self.users[role])
                    for field, operation in (
                        ('can_read', 'read'), ('can_create', 'create'), ('can_write', 'write'), ('can_unlink', 'unlink'),
                    ):
                        with self.subTest(owner=owner.name, document=line.document_id.name, right=operation):
                            self.assertEqual(line[field], records.has_access(operation))

    def test_documents_name_existing_models(self):
        for document in self.env['factory.document'].search([]):
            for model in document._get_models():
                self.assertIn(model, self.env)

    def test_tick_and_untick(self):
        """A tick really gives the right, also on the lines, and taking it back removes it."""
        merchandiser = self.users['merchandiser']
        role = self._role('merchandiser')
        proforma = self.env['lc.proforma.invoice'].with_user(merchandiser)
        self.assertFalse(proforma.has_access('create'))

        role.access_line_ids = [Command.update(self._line(role, 'proforma').id, {'can_create': True})]
        self.assertTrue(proforma.has_access('create'))
        self.assertTrue(self.env['lc.proforma.invoice.line'].with_user(merchandiser).has_access('create'))
        self.assertFalse(proforma.has_access('unlink'))
        self.assertEqual(self._last_log().role_id, role)
        self.assertEqual(self._last_log().create_uid, self.owner)
        self.assertEqual(self._last_log().change, 'Proforma Invoice: See → See, Create')

        role.access_line_ids = [Command.update(self._line(role, 'proforma').id, {'can_create': False})]
        self.assertFalse(proforma.has_access('create'))
        self.assertTrue(proforma.has_access('read'), 'the included right stays')

    def test_change_needs_see(self):
        role = self._role('store')
        line = self._line(role, 'import_shipment')
        self.assertFalse(line.can_read)
        line.can_write = True
        self.assertTrue(line.can_read)

    def test_included_right_cannot_be_unticked(self):
        with self.assertRaises(UserError):
            self._line(self._role('store'), 'picking').can_read = False

    def test_only_administrators_use_the_screen(self):
        officer = self.users['commercial_officer']
        role = self._role('commercial_officer')
        with self.assertRaises(AccessError):
            self._line(role, 'payslip').with_user(officer).can_read = True
        with self.assertRaises(AccessError):
            self.env['factory.role.log'].with_user(officer).search([])
        with self.assertRaises(AccessError):
            self.users['store'].with_user(officer).read(['factory_role_id'])
        with self.assertRaises(AccessError):
            self._last_log().unlink()  # not even the owner

    def test_hidden_menu(self):
        """The menu and its submenus disappear for this role only."""
        menu = self.env.ref('lc_flow.menu_lc_accounting')
        accounts, auditor = self.users['accounts'], self.users['auditor']
        Menu = self.env['ir.ui.menu']
        self.assertIn(menu.id, Menu.with_user(accounts).load_menus(False))
        self._role('accounts').hidden_menu_ids = menu
        loaded = Menu.with_user(accounts).load_menus(False)
        self.assertFalse({menu.id, *menu.child_id.ids} & set(loaded))
        self.assertIn(menu.id, Menu.with_user(auditor).load_menus(False))
        self.assertFalse(menu.child_id & accounts.visible_menu_ids)
        self.assertIn('Accounting', self._last_log().change)

    def test_change_role_of_user(self):
        user = self.users['store']
        with Form(user, view='srijon_factory_roles.user_access_view_form') as form:
            form.factory_role_id = self._role('accounts')
        self.assertEqual(user.group_ids._filter_factory_roles(), self._role('accounts'))
        self.assertFalse(user.has_group('stock.group_stock_user'))
        self.assertEqual(self._last_log().user_id, user)
        self.assertIn('Store / QC', self._last_log().change)

    def test_rights_outside_the_role(self):
        user = self.users['store']
        lc_manager = self.env.ref('lc_flow.group_lc_manager')
        self.assertFalse(user.extra_group_ids)
        user.group_ids = [Command.link(lc_manager.id)]
        self.assertEqual(user.extra_group_ids, lc_manager)
        user.action_keep_only_role()
        self.assertFalse(user.has_group('lc_flow.group_lc_user'))
        self.assertTrue(user.has_group('stock.group_stock_user'))
        self.assertTrue(user._is_internal())
        self.owner.group_ids = [Command.link(self._role('store').id)]
        with self.assertRaises(UserError):
            self.owner.with_env(self.env).action_keep_only_role()

    def test_filter_users_without_role(self):
        view = self.env['res.users'].get_view(self.env.ref('srijon_factory_roles.user_access_view_search').id, 'search')
        domain = etree.fromstring(view['arch']).xpath("//filter[@name='without_role']/@domain")[0]
        users = self.env['res.users'].search(safe_eval(domain))
        self.assertIn(self.owner, users)
        self.assertNotIn(self.users['store'], users)

    def test_copy_role(self):
        role = self._role('accounts')
        copy = role.copy()
        self.assertFalse(copy.user_ids)
        self.assertEqual(copy.name, 'Accounts (copy)')
        for line, copied_line in zip(role.access_line_ids, copy.access_line_ids):
            self.assertEqual(line._get_tick_names(), copied_line._get_tick_names())
        copy.unlink()
        self.assertEqual((self._last_log().subject, self._last_log().change), ('Accounts (copy)', 'Role deleted'))
