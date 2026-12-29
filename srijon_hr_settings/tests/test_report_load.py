"""Load test: every NexHR report with a full factory (5000 employees, one month).

Not part of the normal suite. Run it on a test database with::

    odoo-bin -d <db> --test-tags srijon_load --stop-after-init --http-port=8079

Environment variables:
    SRIJON_LOAD_EMPLOYEES   number of employees (default 5000)
    SRIJON_LOAD_PDF         '1' (default) renders the big reports as real PDF too
    SRIJON_LOAD_OUT         path of a JSON file with the measurements

Everything happens inside the test transaction and is rolled back at the end.
"""
import json
import logging
import os
import random
import resource
import time
from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import config

from odoo.addons.srijon_hr_attendance_day.tests.common import SrijonAttendanceCommon

_logger = logging.getLogger(__name__)

N = int(os.environ.get('SRIJON_LOAD_EMPLOYEES', 5000))
REAL_PDF = os.environ.get('SRIJON_LOAD_PDF', '1') == '1'
MONTH = (date(2026, 11, 1), date(2026, 11, 30))
LINES_PER_UNIT = 10
CHUNK = 500


def _rss_mb():
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / (1024 * 1024) if rss > 10**7 else rss / 1024  # bytes on macOS, KB on Linux


def _utc(day, hour, minute=0):
    """Dhaka wall time -> naive UTC."""
    return datetime(day.year, day.month, day.day) + timedelta(hours=hour - 6, minutes=minute)


@tagged('post_install', '-at_install', '-standard', 'srijon_load')
class TestReportLoad(SrijonAttendanceCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, mail_create_nolog=True, mail_notrack=True, no_reset_password=True))
        cls.env.user.group_ids = [(4, cls.env.ref('srijon_hr_payroll.group_srijon_payroll_manager').id), (4, cls.env.ref('base.group_system').id)]
        cls.results = []
        cls.worker_type = cls.env.ref('srijon_hr_base.employee_type_worker')
        shared = cls.env.ref('srijon_hr_garments_payroll.structure_garments_worker').sudo()
        cls.structure = shared.copy({'company_id': cls.company.id, 'code': 'L_WORKER', 'rule_ids': [
            (0, 0, {**rule.copy_data()[0], 'structure_id': False}) for rule in shared.rule_ids]})
        Setup = cls.env['srijon.factory.setup']
        cls.accounting = True
        try:
            with cls.env.cr.savepoint():
                Setup.create({'set_holidays': False, 'set_leaves': False, 'set_calendar': False}).action_apply()
        except UserError:
            # No chart of accounts on this database: payroll still works, only without journal entries.
            cls.accounting = False
            Setup.create({'set_holidays': False, 'set_leaves': False, 'set_calendar': False, 'set_accounts': False}).action_apply()
            cls.env['ir.config_parameter'].sudo().set_bool('srijon_hr.payroll_accounting', False)
        cls.env['ir.config_parameter'].sudo().set_str('report.url', 'http://127.0.0.1:%s' % config['http_port'])

    # ------------------------------------------------------------ measuring
    def _measure(self, step, func, check=None):
        """Run ``func`` in a savepoint, record time / queries / memory; an error does not stop the other steps."""
        cr = self.env.cr
        self.env.invalidate_all()
        queries, start = cr.sql_log_count, time.perf_counter()
        result, error, note = None, None, ''
        try:
            with cr.savepoint():
                result = func()
                if check:
                    note = check(result) or ''
        except Exception as exc:  # noqa: BLE001
            error = f'{type(exc).__name__}: {exc}'
            _logger.exception('LOAD step failed: %s', step)
        entry = {
            'step': step, 'seconds': round(time.perf_counter() - start, 2), 'queries': cr.sql_log_count - queries,
            'rss_mb': round(_rss_mb()), 'error': error, 'note': note,
        }
        self.results.append(entry)
        _logger.info('LOAD %-50s %8.2fs %8d q %6d MB %s%s', step, entry['seconds'], entry['queries'], entry['rss_mb'],
                     'ERROR ' + error if error else '', note)
        return result

    def _html(self, report, ids, expect=None):
        def run():
            return self.env['ir.actions.report']._render_qweb_html(report, ids)[0]

        def check(content):
            missing = [text for text in (expect or ()) if text.encode() not in content]
            assert not missing, f'missing in output: {missing}'
            return f'{len(content) / 1024 / 1024:.1f} MB html'
        return run, check

    def _pdf(self, report, ids):
        def run():
            return self.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(report, ids)[0]

        def check(content):
            assert content[:4] == b'%PDF', 'not a PDF'
            return f'{len(content) / 1024 / 1024:.1f} MB pdf, ~{content.count(b"/Type /Page") - content.count(b"/Type /Pages")} pages'
        return run, check

    # ------------------------------------------------------------ data entry
    def _create_structure(self):
        Department, Job = self.env['hr.department'], self.env['hr.job']
        self.lines = Department
        for unit_no in (1, 2):
            unit = Department.create({'name': f'Load Unit {unit_no}', 'company_id': self.company.id})
            self.lines |= Department.create([
                {'name': f'Line {unit_no}-{n:02d}', 'parent_id': unit.id, 'company_id': self.company.id} for n in range(1, LINES_PER_UNIT + 1)])
        self.jobs = Job.create([{'name': name, 'company_id': self.company.id} for name in (
            'Sewing Operator', 'Helper', 'Iron Man', 'Quality Inspector', 'Line Chief', 'Cutting Master')])
        self.grades = [self.env.ref(f'srijon_hr_garments.garments_grade_{n}') for n in range(1, 8)]

    def _create_employees(self):
        rng = random.Random(42)
        vals_list = []
        for i in range(N):
            joiner = i % 100 == 99                       # 1% joined mid-month
            start = date(2026, 11, 16) if joiner else date(2024, 1, 1)
            vals_list.append({
                'name': f'Load Worker {i + 1:05d}', 'name_bn': f'শ্রমিক {i + 1}', 'father_name': f'Father {i + 1}',
                'barcode': f'L{i + 1:06d}', 'company_id': self.company.id, 'department_id': self.lines[i % len(self.lines)].id,
                'job_id': self.jobs[i % len(self.jobs)].id, 'resource_calendar_id': self.calendar.id,
                'default_shift_id': self.general.id, 'tz': 'Asia/Dhaka', 'date_version': start, 'contract_date_start': start,
                'employee_type_id': self.worker_type.id, 'grade_id': rng.choice(self.grades).id,
                'gross_wage': rng.choice([12500, 13000, 13550, 14200, 15000, 18000, 22000]),
                'is_ot_eligible': rng.random() < 0.9, 'is_attendance_bonus': True,
                'payment_method': 'bank' if i % 5 == 0 else 'cash',
                'religion': 'islam' if rng.random() < 0.9 else 'hinduism',
            })
        employees = self.env['hr.employee']
        for offset in range(0, N, CHUNK):
            employees |= employees.create(vals_list[offset:offset + CHUNK])
            _logger.info('LOAD   employees %s/%s', len(employees), N)
        self.employees = employees
        return employees

    def _create_bank_accounts(self):
        bank_employees = self.employees.filtered(lambda e: e.payment_method == 'bank')
        accounts = self.env['res.partner.bank'].create([{
            'account_number': f'20{employee.id:010d}', 'partner_id': employee.work_contact_id.id, 'bank_name': 'Sonali Bank',
        } for employee in bank_employees])
        for employee, account in zip(bank_employees, accounts):
            employee.bank_account_ids = [(4, account.id)]
        self.employees[:20].salary_held_up = True        # some held salaries for the exception list
        return accounts

    def _create_leave_entitlements(self):
        self.env['srijon.factory.setup'].create({
            'set_country': False, 'set_calendar': False, 'apply_calendar': False, 'set_accounts': False,
            'set_holidays': False, 'set_leaves': True}).action_apply()
        return self.env['hr.leave.allocation'].search_count([('employee_id', 'in', self.employees.ids)])

    def _create_attendance(self):
        rng = random.Random(7)
        casual = self.env.ref('srijon_l10n_bd_hr.bd_leave_type_cl')
        lwp = self.env.ref('srijon_l10n_bd_hr.bd_leave_type_lwp')
        Day, total, batch = self.env['srijon.attendance.day'], 0, []
        for employee in self.employees:
            start = employee.contract_date_start
            for number in range(1, 31):
                day = date(2026, 11, number)
                if day < start:
                    continue
                vals = {'employee_id': employee.id, 'date': day, 'shift_id': self.general.id, 'department_id': employee.department_id.id}
                roll = rng.random()
                ot = rng.choice((0, 0, 1, 2, 2, 3)) if employee.is_ot_eligible else 0
                if day.weekday() == 4:
                    vals['status'] = 'weekend'
                    if ot and rng.random() < 0.2:
                        vals.update(check_in=_utc(day, 8), check_out=_utc(day, 8 + ot), worked_hours=0.0, ot_hours=ot)
                elif roll < 0.04:
                    vals['status'] = 'absent'
                elif roll < 0.05:
                    vals.update(status='leave', leave_type_id=casual.id, leave_days=1.0)
                elif roll < 0.055:
                    vals.update(status='leave', leave_type_id=lwp.id, leave_days=1.0)
                elif roll < 0.065:
                    vals.update(status='odd_entry', check_in=_utc(day, 8, 2), is_incomplete=True)
                else:
                    late = rng.randint(6, 45) if roll < 0.12 else 0
                    vals.update(
                        status='late' if late else 'present', check_in=_utc(day, 8, late), check_out=_utc(day, 17 + ot),
                        worked_hours=8.0 - late / 60.0, late_minutes=late, late_counted=late > 15, ot_hours=ot,
                        ot_limit_breached=ot > self.general.max_daily_ot_hours)
                batch.append(vals)
            if len(batch) >= 10000:
                Day.create(batch)
                total += len(batch)
                batch = []
                _logger.info('LOAD   job cards %s', total)
        Day.create(batch)
        return total + len(batch)

    def _lock_month(self):
        period = self.env['srijon.attendance.period'].create({'name': 'Nov 2026', 'date_from': MONTH[0], 'date_to': MONTH[1]})
        period.with_context(srijon_force_lock=True).action_lock()
        return period

    def _generate_payroll(self):
        run = self.env['srijon.payslip.run'].create({
            'name': 'Salary November 2026', 'date_from': MONTH[0], 'date_to': MONTH[1],
            'structure_id': self.structure.id, 'employee_type_id': self.worker_type.id})
        run.action_generate_payslips()
        with patch.object(self.env.registry['ir.cron'], '_commit_progress', lambda *a, **k: 60):
            self.env['srijon.payslip.run']._cron_compute_payslips()
        run.invalidate_recordset()
        self.run = run
        return run

    # ------------------------------------------------------------ the test
    def test_reports_with_full_factory(self):
        m = self._measure
        _logger.info('LOAD start: %s employees, real PDF: %s, accounting: %s', N, REAL_PDF, self.accounting)
        m('data: departments and jobs', self._create_structure)
        m('data: employees', self._create_employees, lambda e: f'{len(e)} employees')
        self.assertEqual(len(self.employees), N, 'Employee creation failed, nothing to report on')
        m('data: bank accounts', self._create_bank_accounts, lambda a: f'{len(a)} accounts')
        m('data: leave entitlements (factory setup)', self._create_leave_entitlements, lambda c: f'{c} allocations')
        m('data: attendance job cards', self._create_attendance, lambda c: f'{c} job cards')
        m('data: lock period', self._lock_month)
        run = m('payroll: generate payslips (background cron)', self._generate_payroll,
                lambda r: f'{r.payslip_count} slips, {r.pending_count} pending, {r.exception_count} exceptions, net {r.total_net:,.0f}')
        self.assertTrue(run, 'Payslip generation failed, payroll reports cannot run')
        self.assertEqual(run.payslip_count, N)
        m('payroll: confirm (accounting entry)', run.action_confirm, lambda _r: f'state {run.state}')
        sheets = m('payroll: payment sheets', lambda: self.env['srijon.payment.sheet'].search(run.action_create_payment_sheets()['domain']),
                   lambda s: ', '.join(f'{x.payment_method}: {len(x.line_ids)} lines' for x in s))
        bonus = m('bonus: generate + confirm Eid bonus', self._bonus_run, lambda b: f'{len(b.line_ids)} lines, {sum(b.line_ids.mapped("bonus_amount")):,.0f}')

        self._attendance_reports()
        self._payroll_reports(run)
        self._document_reports(run, sheets, bonus)

        out = os.environ.get('SRIJON_LOAD_OUT')
        if out:
            with open(out, 'w', encoding='utf-8') as file:
                json.dump({'employees': N, 'real_pdf': REAL_PDF, 'accounting': self.accounting, 'results': self.results}, file, indent=2, ensure_ascii=False)
        _logger.info('LOAD summary\n%s', '\n'.join(
            f"{r['step']:<55} {r['seconds']:>9.2f}s {r['queries']:>8} q {r['rss_mb']:>6} MB  {r['error'] or r['note']}" for r in self.results))
        failed = [r for r in self.results if r['error']]
        self.assertFalse(failed, '\n'.join(f"{r['step']}: {r['error']}" for r in failed))

    def _bonus_run(self):
        bonus = self.env['srijon.bonus.run'].create({
            'name': 'Eid-ul-Fitr 2026', 'cutoff_date': date(2026, 11, 15), 'religion': 'islam', 'structure_id': self.structure.id})
        bonus.action_generate()
        bonus.action_confirm()
        return bonus

    def _attendance_reports(self):
        Wizard = self.env['srijon.attendance.report']
        expected_rows = {'summary': N, 'leave': N}
        for kind, label in Wizard._fields['report_type'].selection:
            wizard = Wizard.create({'report_type': kind, 'date_from': MONTH[0], 'date_to': MONTH[1]})

            def tables(wizard=wizard, kind=kind):
                result = wizard._get_report_tables()
                rows = sum(len(group['rows']) for table in result for group in table['groups'])
                if kind in expected_rows:
                    assert rows == expected_rows[kind], f'{rows} rows, expected {expected_rows[kind]}'
                if kind == 'job_card':
                    assert len(result) == N, f'{len(result)} job cards, expected {N}'
                if kind == 'manpower':
                    assert len(result[0]['groups']) == 30, f"{len(result[0]['groups'])} days, expected 30"
                return result
            self._measure(f'attendance [{label}] data', tables, lambda t: f'{len(t)} table(s), {sum(len(g["rows"]) for x in t for g in x["groups"])} rows')
            self._measure(f'attendance [{label}] html', *self._html('srijon_hr_attendance_day.report_attendance_tables', wizard.ids))
            self._measure(f'attendance [{label}] excel', wizard.action_export_xlsx, lambda a: a['url'])
            if REAL_PDF and kind == 'job_card':
                self._measure(f'attendance [{label}] PDF', *self._pdf('srijon_hr_attendance_day.report_attendance_tables', wizard.ids))

    def _payroll_reports(self, run):
        Wizard = self.env['srijon.payroll.report']
        for kind, label in Wizard._fields['report_type'].selection:
            wizard = Wizard.create({'report_type': kind, 'run_ids': [(6, 0, run.ids)]})

            def tables(wizard=wizard, kind=kind):
                result = wizard._get_report_tables()
                if kind in ('salary_sheet', 'wage_register'):
                    rows = Wizard._srijon_all_rows(result[0])
                    assert len(rows) == N, f'{len(rows)} rows, expected {N}'
                    net = sum(row.get('r_NET', 0) for row in rows)
                    assert abs(net - run.total_net) < 1, f'net {net} != run total {run.total_net}'
                if kind == 'top_sheet':
                    count = sum(row['count'] for row in result[0]['groups'][0]['rows'])
                    assert count == N, f'top sheet counts {count} employees'
                return result
            self._measure(f'payroll [{label}] data', tables, lambda t: f'{sum(len(g["rows"]) for x in t for g in x["groups"])} rows')
            self._measure(f'payroll [{label}] html', *self._html('srijon_hr_payroll.report_payroll_tables', wizard.ids))
            self._measure(f'payroll [{label}] excel', wizard.action_export_xlsx, lambda a: a['url'])
            if REAL_PDF and kind == 'salary_sheet':
                self._measure(f'payroll [{label}] PDF', *self._pdf('srijon_hr_payroll.report_payroll_tables', wizard.ids))

    def _document_reports(self, run, sheets, bonus):
        last = self.employees[-1]
        self._measure('run salary sheet html', *self._html('srijon_hr_payroll.report_run_salary_sheet', run.ids, [last.name]))
        self._measure('run salary sheet excel', run.action_export_xlsx, lambda a: a['url'])
        if REAL_PDF:
            self._measure('run salary sheet PDF', *self._pdf('srijon_hr_payroll.report_run_salary_sheet', run.ids))
        if sheets:
            self._measure('payment sheet html', *self._html('srijon_hr_payroll.report_payment_sheet', sheets.ids))
            bank = sheets.filtered(lambda s: s.payment_method == 'bank')
            if bank:
                self._measure('bank advice html', *self._html('srijon_hr_payroll.report_bank_advice', bank.ids, ['Sonali Bank']))
        if bonus:
            self._measure('bonus sheet html', *self._html('srijon_hr_payroll.report_bonus_sheet', bonus.ids))
        slips = run.payslip_ids
        self._measure('payslip (Bangla) html', *self._html('srijon_l10n_bd_hr_payroll.report_payslip_bn', slips.ids, ['শ্রমিক']))
        if REAL_PDF:
            self._measure('payslip (Bangla) PDF', *self._pdf('srijon_l10n_bd_hr_payroll.report_payslip_bn', slips.ids))
        self._measure('appointment letter html', *self._html('srijon_hr_garments.report_appointment_letter_bn', self.employees.ids, ['শ্রমিক']))
        self._measure('employee ID card html', *self._html('srijon_hr_garments.report_employee_id_card', self.employees.ids, ['শ্রমিক']))
