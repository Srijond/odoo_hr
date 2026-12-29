from odoo.tests import HttpCase, tagged

from .common import ROLES, create_role_users

CLICK_ALL = """
    odoo.loader.modules.get('@web/webclient/clickbot/clickbot_loader')
        .startClickEverywhere({ xmlId: '%s', logger: true });
"""


@tagged('post_install', '-at_install', '-standard', 'srijon_roles_ui')
class TestFactoryRolesUi(HttpCase):
    """Open every menu each role can see, in a real browser. Run with --test-tags srijon_roles_ui."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        create_role_users(cls.env)

    def _click_every_menu(self, role, app):
        self.browser_js(
            '/odoo', CLICK_ALL % app, 'odoo.isReady === true', login=f'role_{role}', timeout=300,
            success_signal='clickbot test succeeded')

    def test_merchandiser(self):
        self._click_every_menu('merchandiser', 'lc_flow.menu_lc_flow_root')

    def test_accounts(self):
        self._click_every_menu('accounts', 'lc_flow.menu_lc_flow_root')

    def test_commercial_officer(self):
        self._click_every_menu('commercial_officer', 'lc_flow.menu_lc_flow_root')

    def test_commercial_manager(self):
        self._click_every_menu('commercial_manager', 'lc_flow.menu_lc_flow_root')

    def test_payroll_officer(self):
        self._click_every_menu('payroll_officer', 'srijon_hr_dashboard.menu_srijon_hr_dashboard_root')

    def test_store(self):
        self._click_every_menu('store', 'stock.menu_stock_root')

    def test_payroll_manager(self):
        self._click_every_menu('payroll_manager', 'srijon_hr_dashboard.menu_srijon_hr_dashboard_root')

    def test_auditor_lc(self):
        self._click_every_menu('auditor', 'lc_flow.menu_lc_flow_root')

    def test_auditor_hr(self):
        self._click_every_menu('auditor', 'srijon_hr_dashboard.menu_srijon_hr_dashboard_root')

    def test_first_page_after_login(self):
        """Every role lands on a page without an error."""
        for role in ROLES:
            with self.subTest(role=role):
                self.browser_js('/odoo', """
                    const timer = setInterval(() => {
                        if (document.querySelector('.o_action_manager .o_action, .o_action_manager > *')) {
                            clearInterval(timer);
                            setTimeout(() => {
                                const dialog = document.querySelector('.o_error_dialog, .modal .o_dialog_error');
                                console[dialog ? 'error' : 'log'](dialog ? dialog.textContent : 'test successful');
                            }, 2500);
                        }
                    }, 200);
                """, login=f'role_{role}')

    def test_owner_role_screens(self):
        """Tick a right in the browser, save, and open the two other pages."""
        role = self.env.ref('srijon_factory_roles.role_store')
        line = role.access_line_ids.filtered(lambda line: line.document_id.model == 'lc.shipment')
        self.assertFalse(line.can_read)
        self.browser_js(f'/odoo/factory-roles/{role.id}', """
            const row = () => [...document.querySelectorAll('.o_data_row')].find(
                (row) => row.textContent.includes('Import Shipment'));
            const steps = [
                () => row()?.querySelector('td[name=can_read]'),
                () => document.querySelector('.o_form_button_save'),
            ];
            const timer = setInterval(() => {
                if (!steps.length) {
                    if (!document.querySelector('.o_form_dirty, .o_form_button_save:not(.invisible *)')) {
                        clearInterval(timer);
                        setTimeout(() => console.log('test successful'), 1000);
                    }
                    return;
                }
                const element = steps[0]();
                if (element) {
                    element.click();
                    steps.shift();
                }
            }, 500);
        """, login='admin')
        self.env.invalidate_all()
        self.assertTrue(line.can_read)
        for path in ('user-access', 'role-history'):
            self.browser_js(f'/odoo/{path}', """
                const timer = setInterval(() => {
                    if (document.querySelector('.o_data_row')) {
                        clearInterval(timer);
                        console.log('test successful');
                    }
                }, 200);
            """, login='admin')
