import logging
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)
FOREGROUND_LIMIT = 300
BATCH = 200


class SrijonPayslipRun(models.Model):
    _name = 'srijon.payslip.run'
    _description = 'Payroll Payslip Run'
    _inherit = ['mail.thread', 'srijon.report.table']
    _order = 'date_from desc, id desc'

    name = fields.Char(required=True, tracking=True)
    date_from = fields.Date(string='Date From', required=True, tracking=True)
    date_to = fields.Date(string='Date To', required=True, tracking=True)
    structure_id = fields.Many2one('srijon.salary.structure', string='Salary Structure', required=True, default=lambda self: self._default_structure())
    department_id = fields.Many2one('hr.department', string='Unit / Department')
    employee_type_id = fields.Many2one('hr.employee.type', string='Employee Type')
    grade_ids = fields.Many2many('srijon.hr.grade', string='Grades')
    payment_method = fields.Selection(
        [('bank', 'Bank Transfer'), ('mfs', 'Mobile Banking (MFS)'), ('cash', 'Cash')], string='Payment Method')
    employee_ids = fields.Many2many('hr.employee', string='Only These Employees')
    religion = fields.Selection(
        [
            ('islam', 'Islam'),
            ('hinduism', 'Hinduism'),
            ('christianity', 'Christianity'),
            ('buddhism', 'Buddhism'),
            ('other', 'Other'),
        ],
        string='Religion Filter',
    )
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('generated', 'Generated'),
            ('confirmed', 'Confirmed'),
            ('paid', 'Paid'),
            ('closed', 'Closed'),
        ],
        compute='_compute_state', store=True, tracking=True, copy=False,
    )
    payslip_ids = fields.One2many('srijon.payslip', 'run_id', string='Payslips')
    precheck_summary = fields.Text(string='Pre-check Summary', readonly=True, copy=False)
    payslip_count = fields.Integer(compute='_compute_counts', string='Payslip Count')
    pending_count = fields.Integer(compute='_compute_counts', string='Waiting for Computation')
    exception_count = fields.Integer(compute='_compute_counts', string='With Exceptions')
    held_count = fields.Integer(compute='_compute_counts', string='Salary Held')
    total_net = fields.Float(compute='_compute_counts', string='Total Net Payable')

    @api.model
    def _default_structure(self):
        structure_id = self.env['ir.config_parameter'].sudo().get_int('srijon_hr.default_structure_id')
        structure = self.env['srijon.salary.structure'].browse(structure_id).exists()
        return structure or self.env['srijon.salary.structure'].search(
            [('company_id', 'in', (self.env.company.id, False))], limit=1)

    @api.onchange('date_from')
    def _onchange_date_from(self):
        if self.date_from:
            self.date_to = fields.Date.end_of(self.date_from, 'month')
            if not self.name:
                self.name = self.env._('Salary %s', self.date_from.strftime('%B %Y'))

    @api.depends('payslip_ids.state', 'payslip_ids.net_amount', 'payslip_ids.salary_held')
    def _compute_state(self):
        """The run follows its payslips. Held salaries and zero nets do not keep it open."""
        for run in self:
            slips = run.payslip_ids
            states = set(slips.mapped('state'))
            if not states or 'draft' in states:
                run.state = 'draft'
            elif 'generated' in states:
                run.state = 'generated'
            elif states == {'closed'}:
                run.state = 'closed'
            elif slips.filtered(lambda s: s.state == 'confirmed' and s.net_amount > 0 and not s.salary_held):
                run.state = 'confirmed'
            else:
                run.state = 'paid' if states & {'paid', 'closed'} else 'confirmed'

    @api.depends('payslip_ids.compute_pending', 'payslip_ids.exception_note', 'payslip_ids.net_amount', 'payslip_ids.salary_held')
    def _compute_counts(self):
        Slip = self.env['srijon.payslip']
        data = {run: (count, net) for run, count, net in Slip._read_group(
            [('run_id', 'in', self.ids)], ['run_id'], ['__count', 'net_amount:sum'])}
        count = lambda domain: dict(Slip._read_group([('run_id', 'in', self.ids), *domain], ['run_id'], ['__count']))  # noqa: E731
        pending = count([('compute_pending', '=', True)])
        exceptions = count([('exception_note', '!=', False)])
        held = count([('salary_held', '=', True)])
        for run in self:
            run.payslip_count, run.total_net = data.get(run, (0, 0.0))
            run.pending_count = pending.get(run, 0)
            run.exception_count = exceptions.get(run, 0)
            run.held_count = held.get(run, 0)

    def write(self, vals):
        if {'date_from', 'date_to', 'structure_id', 'company_id'} & vals.keys() and self.payslip_ids:
            raise UserError(self.env._('This run already has payslips. Delete them before changing the period or structure.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_drafts(self):
        self.payslip_ids.unlink()  # refuses confirmed payslips

    # ------------------------------------------------------------ selection
    def _get_target_employees(self):
        """Everyone in service during the period, so employees who left mid-month are paid too."""
        self.ensure_one()
        domain = [('company_id', '=', self.company_id.id)]
        if self.department_id:
            domain.append(('department_id', 'child_of', self.department_id.id))
        if self.employee_type_id:
            domain.append(('employee_type_id', '=', self.employee_type_id.id))
        else:
            domain += self.structure_id._get_employee_type_domain()
        if self.grade_ids:
            domain.append(('grade_id', 'in', self.grade_ids.ids))
        if self.payment_method:
            domain.append(('payment_method', '=', self.payment_method))
        chosen = self.with_context(active_test=False).employee_ids
        if chosen:
            domain.append(('id', 'in', chosen.ids))
        if self.religion and 'religion' in self.env['hr.employee']._fields:
            domain.append(('religion', '=', self.religion))
        # sudo: the employee type is an HR manager field, payroll officers may still filter on it
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search(domain).sudo(False)
        return employees._srijon_employed_between(self.date_from, self.date_to)

    def _get_other_slip_employees(self, employees):
        return self.env['srijon.payslip'].search([
            ('employee_id', 'in', employees.ids), ('run_id', '!=', self.id),
            ('date_from', '<=', self.date_to), ('date_to', '>=', self.date_from)]).employee_id

    def _get_precheck_lines(self, employees):
        """``[(label, count, employees)]`` hook for localizations."""
        _ = self.env._
        sudo_employees = employees.sudo()
        archived = self.env['hr.employee'].with_context(active_test=False).search([
            ('company_id', '=', self.company_id.id), ('active', '=', False),
            ('contract_date_end', '=', False), ('departure_date', '=', False)])
        return [
            (_('Missing gross salary'), sudo_employees.filtered(lambda e: not e.gross_wage)),
            (_('Missing joining date (contract start)'), sudo_employees.filtered(lambda e: not e.contract_date_start)),
            (_('Missing bank / mobile account'), sudo_employees.filtered(
                lambda e: e.payment_method in ('bank', 'mfs') and not e._srijon_payment_account(e.payment_method)[1])),
            (_('Salary held'), sudo_employees.filtered('salary_held_up')),
            (_('Archived without last working day (not paid)'), archived),
        ]

    def action_precheck(self):
        for run in self:
            _ = self.env._
            employees = run._get_target_employees()
            unlocked = self.env['srijon.payslip']._get_unlocked_departments(employees, run.date_from, run.date_to)
            missing_cards = self.env['srijon.attendance.day'].sudo()._count_missing(employees, run.date_from, run.date_to)
            lines = [
                _('Employees: %s', len(employees)),
                _('Attendance locked: %s', _('NO - %s', ', '.join(unlocked[:10])) if unlocked else _('YES')),
                _('Missing job cards: %s', missing_cards),
                _('Already paid in another run: %s', len(run._get_other_slip_employees(employees))),
            ]
            if run.company_id.tz in (False, 'UTC'):
                lines.append(_('WARNING: the company time zone is UTC. Run HR > Settings > Factory Setup, otherwise late and overtime are wrong.'))
            for label, recs in run._get_precheck_lines(employees):
                names = ', '.join(recs[:10].mapped(lambda e: f'{e.employee_code or ""} {e.name}'.strip()))
                lines.append(f'{label}: {len(recs)}' + (f' ({names}{"..." if len(recs) > 10 else ""})' if recs else ''))
            if self.env['srijon.payslip']._accounting_enabled():
                missing = run.structure_id._get_missing_accounts()
                lines.append(_('Accounts not set: %s', ', '.join(missing) or 0))
            run.precheck_summary = '\n'.join(lines)

    # ------------------------------------------------------------ generation
    def action_generate_payslips(self):
        """Create missing payslips and compute the draft ones. Checked payslips are not touched."""
        return self._generate_payslips(recompute=False)

    def action_recompute_all(self):
        return self._generate_payslips(recompute=True)

    def _generate_payslips(self, recompute):
        self.ensure_one()
        employees = self._get_target_employees()
        if not employees:
            raise UserError(self.env._('No employees match the run filters.'))
        busy = self._get_other_slip_employees(employees)
        missing = employees - busy - self.payslip_ids.employee_id
        slips = self.env['srijon.payslip'].create([{
            'employee_id': employee.id, 'date_from': self.date_from, 'date_to': self.date_to,
            'structure_id': self.structure_id.id, 'run_id': self.id} for employee in missing])
        states = ('draft', 'generated') if recompute else ('draft',)
        slips |= self.payslip_ids.filtered(lambda s: s.state in states)
        if not slips:
            raise UserError(self.env._('Nothing to compute. Use "Recompute All" to refresh generated payslips.'))
        slips._check_attendance_locked()
        self.action_precheck()
        slips.compute_pending = True
        if len(slips) > FOREGROUND_LIMIT:
            self.env.ref('srijon_hr_payroll.cron_compute_payslips').sudo()._trigger()
            message = self.env._('%s payslips are being computed in the background. Refresh this page to follow the progress.', len(slips))
        else:
            self._compute_pending(slips)
            message = self.env._('%s payslip(s) computed.', len(slips))
            if busy:
                message += ' ' + self.env._('%s employee(s) skipped: already in another run.', len(busy))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.name, 'message': message, 'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @api.model
    def _compute_pending(self, slips):
        """Compute a batch; when it fails, one by one so a single bad employee does not stop the factory."""
        try:
            with self.env.cr.savepoint():
                slips._compute_slips()
            return
        except Exception:  # noqa: BLE001
            _logger.info('Payslip batch failed, computing one by one', exc_info=True)
        for slip in slips:
            try:
                with self.env.cr.savepoint():
                    slip._compute_slips()
            except Exception as error:  # noqa: BLE001
                _logger.warning('Payslip %s failed', slip.id, exc_info=True)
                slip.write({'compute_pending': False, 'has_error': True, 'exception_note': str(error)[:500]})

    @api.model
    def _cron_compute_payslips(self):
        Slip, cron = self.env['srijon.payslip'], self.env['ir.cron']
        remaining = Slip.search_count([('compute_pending', '=', True)])
        cron._commit_progress(remaining=remaining)
        while slips := Slip.search([('compute_pending', '=', True), ('state', 'in', ('draft', 'generated'))], order='run_id, id', limit=BATCH):
            for company, recs in slips.grouped('company_id').items():
                self.with_company(company)._compute_pending(recs)
            remaining = max(remaining - len(slips), 0)
            if not cron._commit_progress(len(slips), remaining=remaining):
                break

    # ------------------------------------------------------------ workflow
    def action_confirm(self):
        for run in self:
            if run.pending_count:
                raise UserError(self.env._('Payslips are still being computed.'))
            if run.payslip_ids.filtered(lambda s: s.state == 'draft'):
                raise UserError(self.env._('Some payslips are still in draft. Generate them or delete them first.'))
            run.payslip_ids.filtered(lambda s: s.state == 'generated').action_confirm()

    def action_close(self):
        self.payslip_ids._check_manager()
        for run in self:
            if run.state != 'paid':
                raise UserError(self.env._('Pay the run before closing it.'))
            unpaid = run.payslip_ids.filtered(lambda s: s.state == 'confirmed' and s.net_amount > 0)
            if unpaid:
                raise UserError(self.env._('Held salaries must be paid or rolled back before closing: %s', ', '.join(unpaid.employee_id.mapped('name'))))
            run.payslip_ids._write_workflow({'state': 'closed'})

    def action_open_rollback(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Rollback'),
            'res_model': 'srijon.payroll.rollback.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_run_id': self.id},
        }

    def action_view_payslips(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Payslips'),
            'res_model': 'srijon.payslip',
            'view_mode': 'list,form',
            'domain': [('run_id', '=', self.id)] + self.env.context.get('srijon_extra_domain', []),
        }

    def action_create_payment_sheets(self):
        """One sheet per payment method that still has unpaid salaries."""
        self.ensure_one()
        sheets = self.env['srijon.payment.sheet']
        for method, label in self.env['srijon.payment.sheet']._fields['payment_method']._description_selection(self.env):
            sheet = sheets.create({'name': f'{self.name} - {label}', 'run_id': self.id, 'payment_method': method, 'company_id': self.company_id.id})
            sheet.action_generate_lines()
            if sheet.line_ids:
                sheets |= sheet
            else:
                sheet.unlink()
        if not sheets:
            raise UserError(self.env._('No unpaid confirmed payslips. They may already be in a payment sheet.'))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Payment Sheets'),
            'res_model': 'srijon.payment.sheet',
            'view_mode': 'list,form',
            'domain': [('id', 'in', sheets.ids)],
        }

    # ------------------------------------------------------------ report
    def _get_report_pdf_action(self):
        return self.env.ref('srijon_hr_payroll.action_report_salary_sheet')

    def _get_report_tables(self):
        self.ensure_one()
        return [self.env['srijon.payroll.report']._salary_sheet_table(self.payslip_ids, self.name)]
