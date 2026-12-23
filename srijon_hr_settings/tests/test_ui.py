from datetime import date

from odoo.tests import tagged
from odoo.tests.common import HttpCase


@tagged('post_install', '-at_install', '-standard', 'srijon_ui')
class TestUi(HttpCase):
    """Open every menu, view and filter of the HR app in a real browser. Run with --test-tags srijon_ui."""

    def test_click_all_hr_menus(self):
        self.env['ir.config_parameter'].sudo().set_str('srijon_hr.menu_layout', 'top_bar')
        employee = self.env['hr.employee'].create({
            'name': 'Rahima', 'barcode': '90001', 'gross_wage': 12500, 'date_version': date(2025, 1, 1), 'contract_date_start': date(2025, 1, 1),
            'employee_type_id': self.env.ref('srijon_hr_base.employee_type_worker').id,
            'default_shift_id': self.env.ref('srijon_hr_shift.shift_general').id})
        self.env['srijon.attendance.punch']._ingest([('90001', '2026-11-02 08:20', False), ('90001', '2026-11-02 19:00', False)])
        self.env['srijon.attendance.day']._generate(employee, date(2026, 11, 1), date(2026, 11, 30))
        self.env['ir.config_parameter'].sudo().set_bool('srijon_hr.require_attendance_lock', False)
        run = self.env['srijon.payslip.run'].create({
            'name': 'Nov', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30),
            'structure_id': self.env.ref('srijon_hr_garments_payroll.structure_garments_worker').id})
        run.action_generate_payslips()
        self.browser_js(
            '/odoo',
            "odoo.loader.modules.get('@web/webclient/clickbot/clickbot_loader').startClickEverywhere({ xmlId: 'srijon_hr_dashboard.menu_srijon_hr_dashboard_root', logger: true });",
            'odoo.isReady === true', login='admin', timeout=400, success_signal='clickbot test succeeded')
