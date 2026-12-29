import json
from datetime import date
from unittest.mock import patch

from lxml import html

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import HttpCase
from odoo.tools.binary import BinaryBytes

from odoo.addons.srijon_hr_attendance_day.tests.common import SrijonAttendanceCommon

NOV = (date(2026, 11, 1), date(2026, 11, 30))


@tagged('post_install', '-at_install', 'srijon')
class TestPayroll(SrijonAttendanceCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids = [(4, cls.env.ref('srijon_hr_payroll.group_srijon_payroll_manager').id), (4, cls.env.ref('base.group_system').id)]
        Account = cls.env['account.account']
        cls.bank_account = Account.create({'name': 'Bank', 'code': '101999', 'account_type': 'asset_cash', 'company_ids': [(6, 0, cls.company.ids)]})
        cls.bank_journal = cls.env['account.journal'].create({
            'name': 'Salary Bank', 'code': 'SBNK', 'type': 'bank', 'company_id': cls.company.id, 'default_account_id': cls.bank_account.id})
        cls.worker_type = cls.env.ref('srijon_hr_base.employee_type_worker')
        # Data structures belong to the main company; the test factory gets its own copy.
        shared = cls.env.ref('srijon_hr_garments_payroll.structure_garments_worker').sudo()
        cls.structure = shared.copy({'company_id': cls.company.id, 'code': 'T_WORKER', 'rule_ids': [
            (0, 0, {**rule.copy_data()[0], 'structure_id': False}) for rule in shared.rule_ids]})
        cls.env['srijon.factory.setup'].create({
            'set_holidays': False, 'set_leaves': False, 'set_calendar': False}).action_apply()
        cls.rahima.write({
            'employee_type_id': cls.worker_type.id, 'gross_wage': 12500, 'is_ot_eligible': True, 'is_attendance_bonus': False,
            'payment_method': 'cash', 'grade_id': cls.env.ref('srijon_hr_garments.garments_grade_4').id})

    def _month(self, employee, absent=(), ot=None, lwp=(), vals=None):
        """Job cards of November, written directly: the attendance engine has its own tests."""
        days = []
        for number in range(1, 31):
            day = date(2026, 11, number)
            status = 'weekend' if day.weekday() == 4 else 'absent' if number in absent else 'leave' if number in lwp else 'present'
            days.append({'employee_id': employee.id, 'date': day, 'status': status, 'shift_id': self.general.id,
                         'worked_hours': 8.0 if status == 'present' else 0.0, 'ot_hours': (ot or {}).get(number, 0.0),
                         **({'leave_type_id': self.env.ref('srijon_l10n_bd_hr.bd_leave_type_lwp').id, 'leave_days': 1.0} if number in lwp else {}),
                         **(vals or {}).get(number, {})})
        self.env['srijon.attendance.day'].create(days)

    def _lock(self):
        period = self.env['srijon.attendance.period'].create({'name': 'Nov', 'date_from': NOV[0], 'date_to': NOV[1]})
        period.with_context(srijon_force_lock=True).action_lock()
        return period

    def _run(self, employees=None, lock=True, **vals):
        if lock:
            self._lock()
        run = self.env['srijon.payslip.run'].create({
            'name': 'Nov 2026', 'date_from': NOV[0], 'date_to': NOV[1], 'structure_id': self.structure.id,
            'employee_ids': [(6, 0, (employees or self.rahima).ids)], **vals})
        run.action_generate_payslips()
        return run

    def _line(self, slip, code):
        return slip.line_ids.filtered(lambda l: l.code == code).amount

    def test_golden_payslip(self):
        """The example of the requirement document: 12,500 gross, 40 h overtime, 1 absent day."""
        self._month(self.rahima, absent=(3,), ot={n: 4.0 for n in (4, 5, 7, 8, 9, 10, 11, 12, 14, 15)})
        slip = self._run().payslip_ids
        expected = {'BASIC': 6700, 'HR': 3350, 'MED': 750, 'CONV': 450, 'FOOD': 1250, 'GROSS': 12500,
                    'OT': 2576.92, 'ABS_DED': -223.33, 'STAMP': -10, 'NET': 14844}
        self.assertEqual({code: self._line(slip, code) for code in expected}, expected)
        self.assertFalse(slip.has_error)

    def test_bonus_night_tiffin_shift_inputs(self):
        self.rahima.write({'is_attendance_bonus': True, 'is_nightbill': True, 'is_tiffinbill': True, 'is_shiftallowance': True})
        self.env['srijon.shift.allowance.config'].create({'shift_id': self.general.id, 'amount': 10})
        self._month(self.rahima, ot={4: 2.0, 5: 2.0, 7: 1.0}, vals={8: {'shift_id': self.night.id, 'is_night_shift_day': True}})
        Input = self.env['srijon.payslip.input']
        for code, amount in (('arrear', 500), ('advance', 1000), ('adjustment', -100)):
            Input.create({'employee_id': self.rahima.id, 'input_type_id': self.env.ref(f'srijon_hr_payroll.input_type_{code}').id,
                          'date': date(2026, 11, 20), 'amount': amount})
        slip = self._run().payslip_ids
        self.assertEqual(self._line(slip, 'ATT_BONUS'), 450)
        self.assertEqual(self._line(slip, 'NIGHT_BILL'), 50)
        self.assertEqual(self._line(slip, 'TIFFIN'), 60)
        self.assertEqual(self._line(slip, 'SHIFT_ALW'), 250)  # 26 days present, one on the night shift
        self.assertEqual((self._line(slip, 'ARREAR'), self._line(slip, 'ADV_DED'), self._line(slip, 'ADJ')), (500, -1000, -100))
        self.assertEqual(len(slip.input_ids), 3)
        self.env['ir.config_parameter'].sudo().set_float('srijon_hr.attendance_bonus_amount', 999)
        slip.action_compute_sheet()
        self.assertEqual(self._line(slip, 'ATT_BONUS'), 999, 'The setting is used')
        self.assertEqual(self._line(slip, 'ARREAR'), 500, 'Inputs are counted once')

    def test_leave_without_pay(self):
        self.rahima.is_attendance_bonus = True
        self._month(self.rahima, lwp=(8, 9, 10, 11))
        slip = self._run().payslip_ids
        self.assertEqual(self._line(slip, 'LWP_DED'), -893.33)
        self.assertEqual((self._line(slip, 'ABS_DED'), self._line(slip, 'ATT_BONUS')), (0, 0))

    def test_joiner_leaver_increment(self):
        joiner = self._employee('Joiner', '90020', contract_date_start=date(2026, 11, 21), date_version=date(2026, 11, 21),
                                employee_type_id=self.worker_type.id, gross_wage=12500)
        leaver = self._employee('Leaver', '90021', employee_type_id=self.worker_type.id, gross_wage=12500)
        leaver.contract_date_end = date(2026, 11, 15)
        leaver.active = False
        self.rahima.create_version({'date_version': date(2026, 11, 16), 'gross_wage': 15500})
        everyone = joiner | leaver | self.rahima
        self._month(self.rahima)
        self._lock()
        run = self._run(everyone, lock=False)
        slips = {slip.employee_id: slip for slip in run.payslip_ids}
        self.assertEqual(self._line(slips[joiner], 'GROSS'), 4166.67)
        self.assertEqual(self._line(slips[joiner], 'BASIC'), 2233.33)
        self.assertEqual(self._line(slips[leaver], 'GROSS'), 6250)
        self.assertEqual(self._line(slips[self.rahima], 'GROSS'), 14000)

    def test_previous_net_is_one_month(self):
        """Only the month before counts, also when it is shorter than 31 days."""
        slips = {}
        for month, last_day, net in ((1, 31, 100), (2, 28, 200), (3, 31, 300), (8, 31, 800), (9, 30, 900), (10, 31, 1000)):
            slips[month] = self.env['srijon.payslip'].create({
                'employee_id': self.rahima.id, 'structure_id': self.structure.id, 'state': 'generated',
                'date_from': date(2026, month, 1), 'date_to': date(2026, month, last_day),
                'line_ids': [(0, 0, {'code': 'NET', 'name': 'Net', 'amount': net,
                                     'category_id': self.structure.rule_ids.filtered(lambda r: r.code == 'NET').category_id.id})]})
        for month, expected in ((2, 100), (3, 200), (9, 800), (10, 900)):
            self.assertEqual(slips[month]._get_previous_net(), {self.rahima.id: expected}, f'Month {month}')
        self.assertFalse(slips[8]._get_previous_net(), 'No payslip in July')

    def test_lock_required(self):
        self._month(self.rahima)
        with self.assertRaises(UserError):
            self._run(lock=False)

    def test_no_double_payment(self):
        self._month(self.rahima)
        self._run()
        with self.assertRaises(UserError):
            self._run(lock=False, name='Second run')
        with self.assertRaises(ValidationError):
            self.env['srijon.payslip'].create({
                'employee_id': self.rahima.id, 'date_from': date(2026, 11, 10), 'date_to': date(2026, 12, 9), 'structure_id': self.structure.id})

    def test_confirm_pay_reverse_rollback(self):
        other = self._employee('Karim', '90022', employee_type_id=self.worker_type.id, gross_wage=13550, payment_method='cash')
        self._month(self.rahima, absent=(3,), ot={4: 2.0})
        self._month(other)
        run = self._run(self.rahima | other)
        run.action_confirm()
        self.assertEqual(run.state, 'confirmed')
        move = run.payslip_ids.move_id
        self.assertEqual((len(move), move.state, move.date), (1, 'posted', NOV[1]))
        payable = self.structure.payable_account_id
        self.assertEqual(-sum(move.line_ids.filtered(lambda l: l.account_id == payable).mapped('balance')), run.total_net)
        with self.assertRaises(UserError):
            run.payslip_ids.unlink()

        action = run.action_create_payment_sheets()
        sheet = self.env['srijon.payment.sheet'].search(action['domain'])
        self.assertEqual((len(sheet), sheet.total_amount), (1, run.total_net))
        with self.assertRaises(UserError):
            sheet.action_mark_paid()  # no journal yet
        sheet.journal_id = self.bank_journal
        sheet.action_mark_paid()
        self.assertEqual((run.state, sheet.state), ('paid', 'paid'))
        balance = lambda account: sum(self.env['account.move.line'].search([  # noqa: E731
            ('account_id', '=', account.id), ('parent_state', '=', 'posted')]).mapped('balance'))
        self.assertAlmostEqual(balance(payable), 0)
        self.assertAlmostEqual(balance(self.bank_account), -run.total_net)

        slip = run.payslip_ids.filtered(lambda s: s.employee_id == self.rahima)
        with self.assertRaises(UserError):
            slip.action_rollback('wrong attendance')
        Wizard = self.env['srijon.payroll.rollback.wizard']
        Wizard.create({'payment_sheet_id': sheet.id, 'reason': 'Bank returned it'}).action_apply()
        self.assertEqual((run.state, sheet.state), ('confirmed', 'draft'))
        self.assertAlmostEqual(balance(self.bank_account), 0)

        net = slip.net_amount
        Wizard.create({'run_id': run.id, 'payslip_ids': [(6, 0, slip.ids)], 'reason': 'Wrong attendance', 'to_draft': True}).action_apply()
        self.assertEqual((slip.state, slip.line_ids, slip.move_id.id), ('draft', self.env['srijon.payslip.line'], False))
        karim = run.payslip_ids - slip
        self.assertEqual(karim.state, 'confirmed')
        self.assertAlmostEqual(-balance(payable), karim.net_amount, msg='Only her part was reversed')
        self.assertEqual(sheet.line_ids.employee_id, other)
        log = self.env['srijon.payroll.rollback.log'].search([('payslip_id', '=', slip.id)])
        self.assertEqual({(l.from_state, l.to_state) for l in log}, {('paid', 'confirmed'), ('confirmed', 'generated'), ('generated', 'draft')})
        self.assertTrue(log.filtered('reversal_move_id'))
        with self.assertRaises(UserError):
            log.write({'reason': 'x'}) if not self.env.su else self._raise()

        run.action_generate_payslips()
        self.assertEqual(slip.net_amount, net)
        self.assertEqual(karim.state, 'confirmed', 'Confirmed payslips are not touched')
        run.action_confirm()
        self.assertAlmostEqual(-balance(payable), run.total_net)

    def _raise(self):
        raise UserError('superuser')

    def test_close_and_reopen(self):
        self._month(self.rahima)
        run = self._run()
        run.action_confirm()
        with self.assertRaises(UserError):
            run.action_close()
        sheet = self.env['srijon.payment.sheet'].search(run.action_create_payment_sheets()['domain'])
        sheet.journal_id = self.bank_journal
        sheet.action_mark_paid()
        run.action_close()
        self.assertEqual(run.state, 'closed')
        self.env['srijon.payroll.rollback.wizard'].create({'run_id': run.id, 'reason': 'Audit'}).action_apply()
        self.assertEqual(run.state, 'paid')

    def test_held_salary(self):
        self._month(self.rahima)
        self.rahima.salary_held_up = True
        run = self._run()
        run.action_confirm()
        self.assertTrue(run.payslip_ids.salary_held)
        with self.assertRaises(UserError):
            run.action_create_payment_sheets()
        self.rahima.salary_held_up = False
        self.assertFalse(run.payslip_ids.salary_held)
        self.assertTrue(run.action_create_payment_sheets())

    def test_bank_sheet_needs_account(self):
        self.rahima.payment_method = 'bank'
        self._month(self.rahima)
        run = self._run()
        self.assertIn('No bank', run.payslip_ids.exception_note)
        run.action_confirm()
        sheet = self.env['srijon.payment.sheet'].search(run.action_create_payment_sheets()['domain'])
        sheet.journal_id = self.bank_journal
        with self.assertRaises(UserError):
            sheet.action_mark_paid()
        self.rahima.bank_account_ids = [(0, 0, {
            'account_number': '1234567890', 'partner_id': self.rahima.work_contact_id.id, 'bank_name': 'Sonali Bank'})]
        sheet.action_generate_lines()
        self.assertEqual((sheet.line_ids.account_no, sheet.line_ids.bank_name), ('1234567890', 'Sonali Bank'))
        content = self.env['ir.actions.report']._render_qweb_html('srijon_hr_payroll.report_bank_advice', sheet.ids)[0]
        self.assertIn(b'1234567890', content)
        sheet.action_mark_paid()
        self.assertEqual(run.state, 'paid')

    def test_accounts_missing_stops_confirm(self):
        self._month(self.rahima)
        run = self._run()
        self.structure.payable_account_id = False
        with self.assertRaises(UserError):
            run.action_confirm()
        self.env['ir.config_parameter'].sudo().set_bool('srijon_hr.payroll_accounting', False)
        run.action_confirm()
        self.assertEqual((run.state, len(run.payslip_ids.move_id)), ('confirmed', 0))

    def test_errors_stop_confirm(self):
        self._month(self.rahima)
        self.env['srijon.payslip.input'].create({
            'employee_id': self.rahima.id, 'input_type_id': self.env.ref('srijon_hr_payroll.input_type_advance').id,
            'date': date(2026, 11, 20), 'amount': 50000})
        run = self._run()
        self.assertIn('Negative', run.payslip_ids.exception_note)
        with self.assertRaises(UserError):
            run.action_confirm()

    def test_one_bad_employee_and_background(self):
        bad = self._employee('Bad', '90023', employee_type_id=self.worker_type.id, gross_wage=1)
        self._month(self.rahima)
        self.structure.rule_ids.filtered(lambda r: r.code == 'ARREAR').formula = 'result = 1 / (gross_full - 1)'
        with patch('odoo.addons.srijon_hr_payroll.models.srijon_payslip_run.FOREGROUND_LIMIT', 1):
            run = self._run(self.rahima | bad)
            self.assertEqual(run.pending_count, 2)
            with patch.object(self.env.registry['ir.cron'], '_commit_progress', lambda *a, **k: 60):
                self.env['srijon.payslip.run']._cron_compute_payslips()
        run.invalidate_recordset()
        self.assertEqual(run.pending_count, 0)
        slips = {slip.employee_id: slip for slip in run.payslip_ids}
        self.assertEqual((slips[self.rahima].state, slips[bad].state, slips[bad].has_error), ('generated', 'draft', True))

    def test_festival_bonus(self):
        self.rahima.write({'religion': 'islam'})
        half = self._employee('Half', '90024', employee_type_id=self.worker_type.id, gross_wage=12500, religion='islam',
                              payment_method='cash', contract_date_start=date(2026, 3, 1), date_version=date(2026, 3, 1))
        self._employee('New', '90025', employee_type_id=self.worker_type.id, gross_wage=12500, religion='islam',
                       contract_date_start=date(2026, 9, 1), date_version=date(2026, 9, 1))
        self._employee('Puja', '90026', employee_type_id=self.worker_type.id, gross_wage=12500, religion='hinduism')
        run = self.env['srijon.bonus.run'].create({
            'name': 'Eid 2026', 'cutoff_date': date(2026, 11, 15), 'religion': 'islam', 'structure_id': self.structure.id})
        run.action_generate()
        self.assertEqual({l.employee_id.name: l.bonus_amount for l in run.line_ids}, {'Rahima': 6700, 'Half': 3350, 'New': 0})
        run.action_confirm()
        self.assertEqual((run.move_id.state, run.move_id.amount_total), ('posted', 10050))
        sheet = self.env['srijon.payment.sheet'].search(run.action_create_payment_sheets()['domain'])
        self.assertEqual(sheet.total_amount, 10050)
        sheet.journal_id = self.bank_journal
        sheet.action_mark_paid()
        self.assertEqual(run.state, 'paid')
        with self.assertRaises(UserError):
            run.action_rollback('x')
        Wizard = self.env['srijon.payroll.rollback.wizard']
        Wizard.create({'payment_sheet_id': sheet.id, 'reason': 'x'}).action_apply()
        Wizard.create({'bonus_run_id': run.id, 'reason': 'Wrong slab'}).action_apply()
        self.assertEqual((run.state, run.move_id.id), ('generated', False))
        self.assertTrue(half)

    def test_wage_board_change(self):
        board = self.env.ref('srijon_hr_garments_payroll.wage_board_2026_draft')
        payslip = self.env['srijon.payslip'].new({'employee_id': self.rahima.id, 'date_from': date(2026, 12, 1), 'date_to': date(2026, 12, 31)})
        Board = self.env['srijon.wage.board']
        self.assertEqual(Board._split(payslip, 12500)['BASIC'], 6700, 'The draft is not used')
        board.active = True
        self.assertEqual(Board._split(payslip, 17000), {'BASIC': 9180, 'HR': 4590, 'MED': 1000, 'CONV': 730, 'FOOD': 1500})
        payslip.date_to = date(2026, 11, 30)
        self.assertEqual(Board._split(payslip, 12500)['BASIC'], 6700, 'November keeps the old board')

    def test_reports_render(self):
        self.rahima.write({'name_bn': 'রহিমা খাতুন', 'father_name': 'Abdul'})
        self._month(self.rahima, absent=(3,))
        run = self._run()
        Report = self.env['ir.actions.report']
        for kind, _label in self.env['srijon.payroll.report']._fields['report_type'].selection:
            wizard = self.env['srijon.payroll.report'].create({'report_type': kind, 'run_ids': [(6, 0, run.ids)]})
            with self.subTest(kind=kind):
                if kind == 'exceptions':
                    run.payslip_ids.salary_held = True
                Report._render_qweb_html('srijon_hr_payroll.report_payroll_tables', wizard.ids)
                self.assertTrue(wizard.action_export_xlsx()['url'])
        self.assertIn(b'Rahima', Report._render_qweb_html('srijon_hr_payroll.report_run_salary_sheet', run.ids)[0])
        content = Report._render_qweb_html('srijon_l10n_bd_hr_payroll.report_payslip_bn', run.payslip_ids.ids)[0].decode()
        self.assertIn('রহিমা', content)
        for name in ('srijon_hr_garments.report_appointment_letter_bn', 'srijon_hr_garments.report_employee_id_card'):
            self.assertIn('রহিমা', Report._render_qweb_html(name, self.rahima.ids)[0].decode())

    def test_printed_columns_stay_aligned(self):
        """Empty values must still print their cell, or the next values move under the wrong heading."""
        self._month(self.rahima)
        self.rahima.write({'job_id': False, 'grade_id': False, 'payment_method': 'bank'})
        run = self._run()
        run.action_confirm()
        sheet = self.env['srijon.payment.sheet'].search(run.action_create_payment_sheets()['domain'])
        sheet.line_ids.write({'holder_name': False, 'bank_name': False, 'account_no': False})
        Report = self.env['ir.actions.report']
        for name, ids in (('srijon_hr_payroll.report_bank_advice', sheet.ids), ('srijon_l10n_bd_hr_payroll.report_payslip_bn', run.payslip_ids.ids),
                          ('srijon_hr_payroll.report_run_salary_sheet', run.ids)):
            tables = html.fromstring(Report._render_qweb_html(name, ids)[0]).xpath("//table[contains(@class, 'srijon_table')]")
            self.assertTrue(tables)
            for table in tables:
                widths = {sum(int(cell.get('colspan', 1)) for cell in row.xpath('./td|./th')) for row in table.xpath('.//tr')}
                self.assertEqual(len(widths), 1, (name, table.text_content()))

    def test_payroll_officer_rights(self):
        user = self.env['res.users'].create({
            'name': 'Officer', 'login': 'srijon_officer', 'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
            'group_ids': [(6, 0, [self.env.ref('srijon_hr_payroll.group_srijon_payroll_officer').id])]})
        self._month(self.rahima)
        self._lock()
        run = self.env['srijon.payslip.run'].with_user(user).with_context(allowed_company_ids=self.company.ids).create({
            'name': 'Officer run', 'date_from': NOV[0], 'date_to': NOV[1], 'structure_id': self.structure.id})
        run.action_precheck()
        run.action_generate_payslips()
        self.assertEqual(run.state, 'generated')
        with self.assertRaises(UserError):
            run.action_confirm()
        run.sudo(False).with_user(self.env.user).action_confirm()
        with self.assertRaises(UserError):
            run.payslip_ids.with_user(user).action_rollback('x')
        with self.assertRaises(AccessError):
            self.structure.with_user(user).write({'name': 'x'})
        run.action_create_payment_sheets()

    def test_officer_cannot_bypass_the_manager(self):
        """The same decisions, taken through the API instead of the buttons."""
        officer = self.env['res.users'].create({
            'name': 'Officer', 'login': 'srijon_officer_api', 'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
            'group_ids': [(6, 0, [self.env.ref('srijon_hr_payroll.group_srijon_payroll_officer').id])]})
        self._month(self.rahima)
        run = self._run()
        slip = run.payslip_ids.with_user(officer)

        def assert_not_writable(record, **vals):
            for name, value in vals.items():
                for context in ({}, {'srijon_payroll_workflow': True}):
                    with self.subTest(model=record._name, field=name, context=context), self.assertRaises(AccessError):
                        record.with_context(**context).write({name: value})

        for method in ('action_confirm', 'action_hold', 'action_release'):
            with self.subTest(method=method), self.assertRaises(UserError):
                getattr(slip, method)()
        assert_not_writable(slip, state='confirmed', salary_held=True, net_amount=99999, move_id=1)
        with self.assertRaises(AccessError):
            slip.create({'employee_id': self.rahima.id, 'structure_id': self.structure.id, 'state': 'paid',
                         'date_from': date(2026, 12, 1), 'date_to': date(2026, 12, 31)})
        slip.action_compute_sheet()  # the officer still computes
        run.action_confirm()
        net_line = slip.line_ids.filtered(lambda l: l.code == 'NET')
        for change in (lambda: net_line.write({'amount': 99999}), net_line.unlink,
                       lambda: net_line.create({'payslip_id': slip.id, 'code': 'X', 'name': 'X', 'amount': 1})):
            with self.assertRaises(UserError):
                change()
        run.with_user(officer).action_create_payment_sheets()
        sheet = slip.payment_line_ids.sheet_id
        sheet.journal_id = self.bank_journal
        assert_not_writable(sheet, state='paid')
        # Paying a confirmed salary needs no manager, but the officer must be able to read the journal.
        officer.group_ids = [(4, self.env.ref('account.group_account_invoice').id)]
        sheet.action_mark_paid()
        self.assertEqual((sheet.state, slip.state, run.state), ('paid', 'paid', 'paid'))
        self.assertTrue(sheet.move_id)
        assert_not_writable(sheet, state='draft', move_id=False)
        assert_not_writable(slip, state='confirmed')

    def test_settings_and_dashboard(self):
        settings = self.env['res.config.settings'].create({'srijon_attendance_bonus_amount': 0.0, 'srijon_require_attendance_lock': False})
        settings.execute()
        params = self.env['ir.config_parameter'].sudo()
        self.assertEqual(params.get_float('srijon_hr.attendance_bonus_amount', 450.0), 0.0)
        self.assertFalse(params.get_bool('srijon_hr.require_attendance_lock', True))
        self._month(self.rahima, absent=(3,))
        data = self.env['srijon.hr.dashboard'].get_dashboard_data(month='2026-11')
        self.assertEqual(data['kpis']['absent_days'], 1)

    def test_factory_setup(self):
        company = self.env['res.company'].create({'name': 'Fresh', 'country_id': self.env.ref('base.us').id, 'tz': 'UTC'})
        self.env.user.company_ids = [(4, company.id)]
        env = self.env(context=dict(self.env.context, allowed_company_ids=company.ids))
        employee = env['hr.employee'].create({'name': 'E', 'company_id': company.id, 'tz': 'UTC', 'contract_date_start': date(2025, 1, 1), 'date_version': date(2025, 1, 1)})
        wizard = env['srijon.factory.setup'].create({'holiday_year': 2027, 'set_accounts': False, 'default_shift_id': self.general.id})
        wizard._onchange_holiday_year()
        self.assertEqual(len(wizard.holiday_ids), 27)
        wizard.action_apply()
        self.assertEqual((company.tz, company.country_code, employee.tz), ('Asia/Dhaka', 'BD', 'Asia/Dhaka'))
        self.assertEqual(company.currency_id.name, 'BDT')
        self.assertFalse(employee.resource_calendar_id._works_on_date(date(2026, 11, 6)))
        self.assertEqual(employee.default_shift_id, self.general)
        self.assertEqual(env['resource.calendar.leaves'].search_count([('company_id', '=', company.id)]), 27)

    def test_import_template(self):
        with open(__file__.replace('srijon_hr_settings/tests/test_payroll.py', 'srijon_hr_base/static/xls/srijon_employee_import.xlsx'), 'rb') as f:
            content = f.read()
        wizard = self.env['base_import.import'].create({
            'res_model': 'hr.employee', 'file': BinaryBytes(content), 'file_name': 'e.xlsx',
            'file_type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        options = {'has_headers': True, 'quoting': '"', 'separator': ','}
        preview = wizard.parse_preview(options)
        self.assertNotIn('error', preview)
        columns = preview['headers']
        fields_ = [preview['matches'].get(i, [False]) and '/'.join(preview['matches'].get(i) or []) or False for i in range(len(columns))]
        self.assertNotIn(False, fields_, dict(zip(columns, fields_)))
        result = wizard.execute_import(fields_, columns, preview['options'])
        self.assertFalse(result['messages'], result)
        employee = self.env['hr.employee'].search([('barcode', '=', '10245')])
        self.assertEqual((employee.name, employee.gross_wage, employee.contract_date_start), ('Rahima Khatun', 12500, date(2025, 1, 1)))
        self.assertTrue(employee.employee_code.startswith('W-'))


@tagged('post_install', '-at_install', 'srijon')
class TestPunchApi(HttpCase):

    def test_device_api(self):
        device = self.env['srijon.attendance.device'].create({'name': 'Gate', 'machine_id': 'G1', 'tz': 'Asia/Dhaka'})
        device.action_generate_token()
        body = json.dumps({'punches': [{'card_id': '777', 'time': '2026-11-02 08:00:00'}]})
        post = lambda token: self.url_open('/srijon/attendance/punch', data=body, headers={  # noqa: E731
            'Content-Type': 'application/json', 'X-Device-Token': token})
        self.assertEqual(post('wrong').status_code, 401)
        response = post(device.api_token)
        self.assertEqual((response.status_code, response.json()['imported']), (200, 1))
        self.assertEqual(post(device.api_token).json()['duplicate'], 1)
        punch = self.env['srijon.attendance.punch'].search([('card_id', '=', '777')])
        self.assertEqual(str(punch.punch_datetime), '2026-11-02 02:00:00')
