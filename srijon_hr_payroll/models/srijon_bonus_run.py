from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.addons.srijon_hr_base.tools import VersionTimeline


class SrijonBonusRun(models.Model):
    _name = 'srijon.bonus.run'
    _description = 'Festival Bonus Run'
    _inherit = ['mail.thread', 'srijon.report.table']
    _order = 'cutoff_date desc, id desc'

    name = fields.Char(required=True, tracking=True)
    cutoff_date = fields.Date(
        string='Cut-off Date', required=True, default=fields.Date.context_today, tracking=True,
        help='Service length and salary are taken on this date.')
    structure_id = fields.Many2one(
        'srijon.salary.structure', string='Salary Structure', required=True,
        default=lambda self: self.env['srijon.payslip.run']._default_structure(),
        help='Its rules give the basic, and its accounts are used for the journal entry.')
    department_id = fields.Many2one('hr.department', string='Unit / Department')
    employee_type_id = fields.Many2one('hr.employee.type', string='Employee Type')
    religion = fields.Selection(
        [
            ('islam', 'Islam'),
            ('hinduism', 'Hinduism'),
            ('christianity', 'Christianity'),
            ('buddhism', 'Buddhism'),
            ('other', 'Other'),
        ],
        string='Religion Filter',
        help='e.g. Islam for Eid Bonus, Hinduism for Puja Bonus.',
    )
    bonus_base = fields.Selection([('basic', 'Basic'), ('gross', 'Gross')], string='Bonus On', default='basic', required=True)
    slab_ids = fields.One2many('srijon.bonus.slab', 'run_id', string='Service Slabs', copy=True, default=lambda self: [
        (0, 0, {'min_months': 12, 'percent': 100.0}), (0, 0, {'min_months': 6, 'percent': 50.0})])
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('generated', 'Generated'),
            ('confirmed', 'Confirmed'),
            ('paid', 'Paid'),
        ],
        default='draft',
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    line_ids = fields.One2many('srijon.bonus.run.line', 'run_id', string='Bonus Lines')
    total_amount = fields.Float(compute='_compute_total_amount', store=True, string='Total Bonus')
    move_id = fields.Many2one('account.move', string='Journal Entry', readonly=True, copy=False)

    @api.depends('line_ids.bonus_amount')
    def _compute_total_amount(self):
        for run in self:
            run.total_amount = sum(run.line_ids.mapped('bonus_amount'))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_confirmed(self):
        if any(run.state in ('confirmed', 'paid') for run in self):
            raise UserError(self.env._('Roll the bonus run back before deleting it.'))

    def _get_target_employees(self):
        self.ensure_one()
        domain = [('company_id', '=', self.company_id.id)]
        if self.department_id:
            domain.append(('department_id', 'child_of', self.department_id.id))
        if self.employee_type_id:
            domain.append(('employee_type_id', '=', self.employee_type_id.id))
        else:
            domain += self.structure_id._get_employee_type_domain()
        if self.religion and 'religion' in self.env['hr.employee']._fields:
            domain.append(('religion', '=', self.religion))
        return self.env['hr.employee'].sudo().with_context(active_test=False).search(domain).sudo(False)._srijon_employed_between(
            self.cutoff_date, self.cutoff_date)

    def action_generate(self):
        for run in self:
            if run.state not in ('draft', 'generated'):
                raise UserError(self.env._('Only a draft bonus run can be generated.'))
            employees = run._get_target_employees()
            if not employees:
                raise UserError(self.env._('No employees match the bonus run filters.'))
            run.line_ids.unlink()
            timeline = VersionTimeline(employees)
            slabs = run.slab_ids.sorted('min_months', reverse=True)
            values = []
            for employee in employees:
                version = timeline.at(employee.id, run.cutoff_date)
                start = employee._get_first_contract_date() or version.contract_date_start
                service = relativedelta(run.cutoff_date, start) if start and start <= run.cutoff_date else relativedelta()
                months = service.years * 12 + service.months
                percent = next((slab.percent for slab in slabs if months >= slab.min_months), 0.0) if start else 0.0
                basic = run.structure_id._get_basic(employee, version, run.cutoff_date)
                base = basic if run.bonus_base == 'basic' else version.gross_wage or 0.0
                values.append({
                    'run_id': run.id,
                    'employee_id': employee.id,
                    'department_id': version.department_id.id,
                    'joining_date': start,
                    'service_months': months,
                    'basic_amount': basic,
                    'gross_amount': version.gross_wage or 0.0,
                    'bonus_percent': percent,
                    'bonus_amount': round(base * percent / 100.0),
                    'salary_held': employee.sudo().salary_held_up,
                    'note': False if start else self.env._('No joining date'),
                })
            self.env['srijon.bonus.run.line'].create(values)
            run.state = 'generated'

    def _get_accounts(self):
        """``(expense, payable, journal)``"""
        self.ensure_one()
        structure = self.structure_id
        net_rule = structure.rule_ids.filtered(lambda r: r.category_id.code == 'NET')[:1]
        return (
            structure.bonus_expense_account_id or structure.expense_account_id,
            structure.payable_account_id or net_rule.liability_account_id,
            structure._get_journal(self.company_id),
        )

    def action_confirm(self):
        self.env['srijon.payslip']._check_manager()
        for run in self:
            if run.state != 'generated':
                raise UserError(self.env._('Only a generated bonus run can be confirmed.'))
            if not run.total_amount:
                raise UserError(self.env._('Nobody is eligible in this bonus run.'))
            if self.env['srijon.payslip']._accounting_enabled():
                expense, payable, journal = run._get_accounts()
                if not (expense and payable and journal):
                    raise UserError(self.env._('Set the bonus expense account, the payable account and the journal on the salary structure, or run HR > Settings > Factory Setup.'))
                run.move_id = self.env['account.move'].sudo().with_company(run.company_id).create({
                    'journal_id': journal.id, 'date': run.cutoff_date, 'ref': run.name, 'move_type': 'entry',
                    'line_ids': [
                        (0, 0, {'name': run.name, 'account_id': expense.id, 'debit': run.total_amount, 'credit': 0.0}),
                        (0, 0, {'name': run.name, 'account_id': payable.id, 'debit': 0.0, 'credit': run.total_amount})],
                })
                run.move_id.sudo().action_post()
                run.line_ids.payable_account_id = payable
            run.state = 'confirmed'

    def action_open_rollback(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Rollback Bonus Run'),
            'res_model': 'srijon.payroll.rollback.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_bonus_run_id': self.id},
        }

    def action_rollback(self, reason=False):
        reason = (reason or '').strip()
        if not reason:
            raise UserError(self.env._('Please enter a rollback reason.'))
        for run in self:
            old, reversal = run.state, self.env['account.move']
            if run.line_ids.filtered('paid'):
                raise UserError(self.env._('This bonus is paid. Reverse the payment sheet first.'))
            if old == 'confirmed':
                self.env['srijon.payslip']._check_manager()
                run.line_ids.payment_line_ids.unlink()
                if run.move_id.state == 'posted':
                    reversal = run.move_id.sudo()._reverse_moves(
                        default_values_list=[{'ref': self.env._('Reversal of %(move)s: %(reason)s', move=run.move_id.sudo().name, reason=reason),
                                              'date': run.move_id.sudo().date}], cancel=True)
                run.write({'state': 'generated', 'move_id': False})
            elif old == 'generated':
                run.line_ids.unlink()
                run.state = 'draft'
            else:
                continue
            self.env['srijon.payroll.rollback.log'].sudo().create({
                'bonus_run_id': run.id, 'from_state': old, 'to_state': run.state, 'reason': reason, 'reversal_move_id': reversal.id})

    def action_create_payment_sheets(self):
        self.ensure_one()
        sheets = self.env['srijon.payment.sheet']
        for method, label in sheets._fields['payment_method']._description_selection(self.env):
            sheet = sheets.create({'name': f'{self.name} - {label}', 'bonus_run_id': self.id, 'payment_method': method, 'company_id': self.company_id.id})
            sheet.action_generate_lines()
            if sheet.line_ids:
                sheets |= sheet
            else:
                sheet.unlink()
        if not sheets:
            raise UserError(self.env._('No unpaid bonus. It may already be in a payment sheet.'))
        return {
            'type': 'ir.actions.act_window', 'name': self.env._('Payment Sheets'), 'res_model': 'srijon.payment.sheet',
            'view_mode': 'list,form', 'domain': [('id', 'in', sheets.ids)],
        }

    def _update_paid_state(self):
        for run in self:
            open_lines = run.line_ids.filtered(lambda l: not l.paid and l.bonus_amount > 0 and not l.salary_held)
            run.state = 'confirmed' if open_lines else 'paid'

    # ------------------------------------------------------------ report
    def _get_report_pdf_action(self):
        return self.env.ref('srijon_hr_payroll.action_report_bonus_sheet')

    def _get_report_tables(self):
        self.ensure_one()
        _ = self.env._
        columns = [
            {'key': 'sl', 'label': _('SL'), 'type': 'int', 'width': 6},
            {'key': 'name', 'label': _('Name')},
            {'key': 'code', 'label': _('Code')},
            {'key': 'joining', 'label': _('Joining Date')},
            {'key': 'months', 'label': _('Service (Months)'), 'type': 'int'},
            {'key': 'gross', 'label': _('Gross'), 'type': 'money', 'total': True},
            {'key': 'basic', 'label': _('Basic'), 'type': 'money', 'total': True},
            {'key': 'percent', 'label': _('Bonus %'), 'type': 'num'},
            {'key': 'bonus', 'label': _('Bonus'), 'type': 'money', 'total': True},
            {'key': 'signature', 'label': _('Signature'), 'width': 24},
        ]
        groups, serial = [], 0
        lines_by_department = self.line_ids.grouped('department_id')
        for department in sorted(lines_by_department, key=lambda d: d.complete_name or ''):
            rows = []
            for line in lines_by_department[department].sorted(lambda l: (l.employee_code or '', l.id)):
                serial += 1
                rows.append({
                    'sl': serial, 'name': line.employee_id.name, 'code': line.employee_code or '',
                    'joining': line.joining_date.strftime('%d/%m/%Y') if line.joining_date else '', 'months': line.service_months,
                    'gross': line.gross_amount, 'basic': line.basic_amount, 'percent': line.bonus_percent, 'bonus': line.bonus_amount})
            groups.append({'name': department.complete_name or _('No Department'), 'rows': rows})
        return [{
            'title': _('Bonus Sheet - %s', self.name), 'subtitle': self.cutoff_date.strftime('%d/%m/%Y'), 'columns': columns, 'groups': groups,
            'signatures': [_('Prepared by'), _('HR Manager'), _('Accounts'), _('Approved by')], 'row_style': 'height: 30px;',
        }]


class SrijonBonusSlab(models.Model):
    _name = 'srijon.bonus.slab'
    _description = 'Festival Bonus Service Slab'
    _order = 'min_months desc'

    run_id = fields.Many2one('srijon.bonus.run', required=True, ondelete='cascade')
    min_months = fields.Integer(string='Service from (Months)', required=True)
    percent = fields.Float(string='Bonus %', required=True)


class SrijonBonusRunLine(models.Model):
    _name = 'srijon.bonus.run.line'
    _description = 'Festival Bonus Run Line'
    _order = 'department_id, employee_code, id'

    run_id = fields.Many2one('srijon.bonus.run', required=True, ondelete='cascade', index=True)
    state = fields.Selection(related='run_id.state', string='Run State')
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    employee_code = fields.Char(related='employee_id.employee_code', string='Code', store=True)
    department_id = fields.Many2one('hr.department', string='Department / Line')
    joining_date = fields.Date()
    service_months = fields.Integer(string='Service (Months)')
    basic_amount = fields.Float(string='Basic')
    gross_amount = fields.Float(string='Gross')
    bonus_percent = fields.Float(string='Bonus %')
    bonus_amount = fields.Float(string='Bonus Amount')
    salary_held = fields.Boolean(string='Held')
    paid = fields.Boolean(readonly=True, copy=False)
    payable_account_id = fields.Many2one('account.account', readonly=True)
    payment_line_ids = fields.One2many('srijon.payment.sheet.line', 'bonus_line_id')
    note = fields.Char()

    def write(self, vals):
        if {'bonus_amount', 'bonus_percent', 'basic_amount', 'employee_id'} & vals.keys() and any(l.run_id.state in ('confirmed', 'paid') for l in self):
            raise UserError(self.env._('The bonus run is confirmed. Roll it back to change amounts.'))
        return super().write(vals)

    def _is_payable(self):
        self.ensure_one()
        return self.run_id.state == 'confirmed' and self.bonus_amount > 0 and not self.paid and not self.salary_held

    def _get_payable_amount(self):
        return self.bonus_amount

    def _get_payable_account(self):
        return self.payable_account_id

    def _mark_paid(self):
        self.paid = True
        self.run_id._update_paid_state()

    def _mark_unpaid(self, reason):
        self.paid = False
        for run in self.run_id:
            old = run.state
            run._update_paid_state()
            self.env['srijon.payroll.rollback.log'].sudo().create({
                'bonus_run_id': run.id, 'from_state': old, 'to_state': run.state, 'reason': reason})
