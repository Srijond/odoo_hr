from datetime import date

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.safe_eval import safe_eval


class SrijonPayslipWorkedDay(models.Model):
    _name = 'srijon.payslip.worked.day'
    _description = 'Payslip Worked Days Summary'
    _order = 'code'

    payslip_id = fields.Many2one('srijon.payslip', required=True, ondelete='cascade')
    code = fields.Char(required=True)
    name = fields.Char(required=True)
    number_of_days = fields.Float(string='Days')
    number_of_hours = fields.Float(string='Hours')


class SrijonPayslipLine(models.Model):
    _name = 'srijon.payslip.line'
    _description = 'Payslip Line'
    _order = 'sequence, code'

    payslip_id = fields.Many2one('srijon.payslip', required=True, ondelete='cascade')
    rule_id = fields.Many2one('srijon.salary.rule', string='Salary Rule')
    category_id = fields.Many2one('srijon.salary.rule.category', string='Category')
    category_code = fields.Char(related='category_id.code', store=True)
    sequence = fields.Integer(default=10)
    code = fields.Char(required=True)
    name = fields.Char(required=True)
    amount = fields.Float(string='Amount', digits=(16, 2))
    expense_account_id = fields.Many2one('account.account', string='Debit Account')
    liability_account_id = fields.Many2one('account.account', string='Credit Account')


class SrijonPayslip(models.Model):
    _name = 'srijon.payslip'
    _description = 'Employee Payslip'
    _order = 'date_from desc, employee_id'

    name = fields.Char(string='Reference', compute='_compute_name', store=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True)
    employee_code = fields.Char(related='employee_id.employee_code', store=True, string='Code')
    department_id = fields.Many2one('hr.department', related='employee_id.department_id', store=True, string='Department / Line')
    version_id = fields.Many2one('hr.version', string='Contract Version')
    structure_id = fields.Many2one('srijon.salary.structure', string='Salary Structure', required=True)
    run_id = fields.Many2one('srijon.payslip.run', string='Payslip Run', ondelete='set null')
    company_id = fields.Many2one('res.company', related='employee_id.company_id', store=True)
    currency_id = fields.Many2one('res.currency', related='company_id.currency_id')
    date_from = fields.Date(string='Date From', required=True)
    date_to = fields.Date(string='Date To', required=True)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('generated', 'Generated'),
            ('confirmed', 'Confirmed'),
            ('paid', 'Paid'),
            ('closed', 'Closed'),
        ],
        default='draft',
        required=True,
        index=True,
    )
    worked_day_ids = fields.One2many('srijon.payslip.worked.day', 'payslip_id', string='Worked Days')
    line_ids = fields.One2many('srijon.payslip.line', 'payslip_id', string='Salary Lines')
    basic_amount = fields.Float(string='Basic', compute='_compute_totals', store=True)
    gross_amount = fields.Float(string='Gross', compute='_compute_totals', store=True)
    net_amount = fields.Float(string='Net Payable', compute='_compute_totals', store=True)
    move_id = fields.Many2one('account.move', string='Journal Entry', readonly=True, copy=False)
    rollback_reason = fields.Text(string='Rollback Reason')
    exception_note = fields.Char(string='Exception Flag')

    _employee_period_unique = models.Constraint(
        'UNIQUE(employee_id, date_from, date_to, structure_id)',
        'An employee cannot have duplicate payslips for the same period and structure.',
    )

    @api.depends('employee_id', 'date_from', 'date_to')
    def _compute_name(self):
        for slip in self:
            emp = slip.employee_id.name or 'Employee'
            period = slip.date_from.strftime('%b %Y') if slip.date_from else ''
            slip.name = f'{emp} - {period}'.strip(' -')

    @api.depends('line_ids.amount', 'line_ids.category_code', 'line_ids.code')
    def _compute_totals(self):
        for slip in self:
            basic = 0.0
            gross = 0.0
            net = 0.0
            for line in slip.line_ids:
                if line.code == 'BASIC' or line.category_code == 'BASIC':
                    basic += line.amount
                if line.code == 'GROSS' or line.category_code == 'GROSS':
                    gross += line.amount
                if line.code == 'NET' or line.category_code == 'NET':
                    net += line.amount
            slip.basic_amount = round(basic, 2)
            slip.gross_amount = round(gross, 2)
            slip.net_amount = round(net, 2)

    def _get_worked_days_dict(self):
        self.ensure_one()
        days = self.env['srijon.attendance.day'].search([
            ('employee_id', '=', self.employee_id.id),
            ('date', '>=', self.date_from),
            ('date', '<=', self.date_to),
        ])
        present = len(days.filtered(lambda d: d.status in ('present', 'late')))
        late = len(days.filtered(lambda d: d.status == 'late'))
        absent = len(days.filtered(lambda d: d.status == 'absent'))
        leave = len(days.filtered(lambda d: d.status == 'leave'))
        weekend = len(days.filtered(lambda d: d.status == 'weekend'))
        holiday = len(days.filtered(lambda d: d.status == 'holiday'))
        night_days = len(days.filtered(lambda d: d.is_night_shift_day and d.status in ('present', 'late')))
        ot_hours = round(sum(days.mapped('ot_hours')), 2)
        worked_hours = round(sum(days.mapped('worked_hours')), 2)

        policy = self.env['srijon.attendance.policy'].search([], limit=1)
        late_absent = 0
        if policy and policy.late_to_absent_ratio > 0:
            late_absent = late // policy.late_to_absent_ratio

        return {
            'P': {'name': 'Present', 'days': present, 'hours': worked_hours},
            'LATE': {'name': 'Late Arrivals', 'days': late, 'hours': 0.0},
            'LATE_A': {'name': 'Late-Absent Deduction Days', 'days': late_absent, 'hours': 0.0},
            'A': {'name': 'Absent', 'days': absent, 'hours': 0.0},
            'PL': {'name': 'Paid Leave', 'days': leave, 'hours': 0.0},
            'WO': {'name': 'Weekly Off', 'days': weekend, 'hours': 0.0},
            'H': {'name': 'Public Holiday', 'days': holiday, 'hours': 0.0},
            'OT': {'name': 'Overtime Hours', 'days': 0.0, 'hours': ot_hours},
            'NIGHT': {'name': 'Night Shift Days', 'days': night_days, 'hours': 0.0},
        }

    def _get_inputs_dict(self):
        self.ensure_one()
        inputs = self.env['srijon.payslip.input'].search([
            ('employee_id', '=', self.employee_id.id),
            ('date', '>=', self.date_from),
            ('date', '<=', self.date_to),
        ])
        data = {}
        for inp in inputs:
            data[inp.code] = data.get(inp.code, 0.0) + inp.amount
        return data, inputs

    def _get_prorata_factor(self):
        self.ensure_one()
        total_days = (self.date_to - self.date_from).days + 1
        if total_days <= 0:
            return 1.0
        dep_date = getattr(self.employee_id, 'departure_date', False)
        if dep_date and self.date_from <= dep_date < self.date_to:
            active_days = (dep_date - self.date_from).days + 1
            return max(0.0, min(1.0, active_days / total_days))
        return 1.0

    def action_compute_sheet(self):
        for slip in self:
            if slip.state not in ('draft', 'generated'):
                raise UserError(self.env._('Only draft or generated payslips can be recomputed.'))
            slip.version_id = slip.employee_id.version_id
            slip.worked_day_ids.unlink()
            slip.line_ids.unlink()

            wd_dict = slip._get_worked_days_dict()
            wd_cmds = []
            for code, info in wd_dict.items():
                wd_cmds.append((0, 0, {
                    'code': code,
                    'name': info['name'],
                    'number_of_days': info['days'],
                    'number_of_hours': info['hours'],
                }))
            slip.worked_day_ids = wd_cmds

            inputs_dict, input_recs = slip._get_inputs_dict()
            if input_recs:
                input_recs.write({'payslip_id': slip.id})

            prorata = slip._get_prorata_factor()
            gross_base = (slip.employee_id.gross_wage or 0.0) * prorata
            categories = {}
            rules_val = {}
            localdict = {
                'employee': slip.employee_id,
                'version': slip.version_id,
                'worked_days': wd_dict,
                'inputs': inputs_dict,
                'categories': categories,
                'rules': rules_val,
                'gross': gross_base,
                'basic': 0.0,
                'prorata': prorata,
                'payslip': slip,
                'env': self.env,
                'result': 0.0,
            }

            line_cmds = []
            for rule in slip.structure_id.rule_ids.filtered(lambda r: r.active).sorted('sequence'):
                amount = 0.0
                if rule.calculation_type == 'fixed':
                    amount = rule.amount_fixed
                elif rule.calculation_type == 'percentage':
                    base_val = rules_val.get(rule.percentage_base_code, 0.0)
                    amount = base_val * (rule.amount_percentage / 100.0)
                elif rule.calculation_type == 'python' and rule.formula:
                    localdict['result'] = 0.0
                    safe_eval(rule.formula, localdict, mode='exec')
                    amount = float(localdict.get('result') or 0.0)

                amount = round(amount, 2)
                rules_val[rule.code] = amount
                cat_code = rule.category_id.code
                categories[cat_code] = categories.get(cat_code, 0.0) + amount
                if rule.is_basic or rule.code == 'BASIC':
                    localdict['basic'] = amount

                if rule.appears_on_payslip:
                    line_cmds.append((0, 0, {
                        'rule_id': rule.id,
                        'category_id': rule.category_id.id,
                        'sequence': rule.sequence,
                        'code': rule.code,
                        'name': rule.name,
                        'amount': amount,
                        'expense_account_id': rule.expense_account_id.id,
                        'liability_account_id': rule.liability_account_id.id,
                    }))

            slip.line_ids = line_cmds
            exc = []
            if wd_dict['P']['days'] == 0 and slip.structure_id.code != 'FESTIVAL_BONUS':
                exc.append('Zero present days')
            slip.write({
                'state': 'generated',
                'exception_note': ', '.join(exc) if exc else False,
            })

    def _create_accounting_move(self):
        self.ensure_one()
        journal = self.structure_id.journal_id
        if not journal:
            journal = self.env['account.journal'].search([
                ('type', '=', 'general'),
                ('company_id', '=', self.company_id.id),
            ], limit=1)
        if not journal:
            return False

        move_lines = []
        total_debit = 0.0
        total_credit = 0.0
        for line in self.line_ids:
            if not line.amount:
                continue
            if line.expense_account_id and line.liability_account_id:
                amt = abs(line.amount)
                if line.amount > 0:
                    move_lines.append((0, 0, {
                        'name': f'{self.employee_id.name}: {line.name}',
                        'account_id': line.expense_account_id.id,
                        'debit': amt,
                        'credit': 0.0,
                    }))
                    move_lines.append((0, 0, {
                        'name': f'{self.employee_id.name}: {line.name}',
                        'account_id': line.liability_account_id.id,
                        'debit': 0.0,
                        'credit': amt,
                    }))
                else:
                    move_lines.append((0, 0, {
                        'name': f'{self.employee_id.name}: {line.name}',
                        'account_id': line.liability_account_id.id,
                        'debit': amt,
                        'credit': 0.0,
                    }))
                    move_lines.append((0, 0, {
                        'name': f'{self.employee_id.name}: {line.name}',
                        'account_id': line.expense_account_id.id,
                        'debit': 0.0,
                        'credit': amt,
                    }))
                total_debit += amt
                total_credit += amt

        if not move_lines:
            return False

        move = self.env['account.move'].create({
            'journal_id': journal.id,
            'date': self.date_to,
            'ref': self.name,
            'move_type': 'entry',
            'line_ids': move_lines,
        })
        move.action_post()
        self.move_id = move.id
        return move

    def action_confirm(self):
        for slip in self:
            if slip.state != 'generated':
                raise UserError(self.env._('Only generated payslips can be confirmed.'))
            slip._create_accounting_move()
            slip.state = 'confirmed'

    def action_rollback(self, reason=False):
        log_model = self.env['srijon.payroll.rollback.log']
        for slip in self:
            reason_txt = reason or slip.rollback_reason
            if not reason_txt:
                raise UserError(self.env._('Please enter a Rollback Reason before rolling back.'))

            old_state = slip.state
            reversal = False
            if old_state == 'generated':
                slip.line_ids.unlink()
                slip.worked_day_ids.unlink()
                new_state = 'draft'
            elif old_state == 'confirmed':
                if not self.env.user.has_group('srijon_hr_payroll.group_srijon_payroll_manager'):
                    raise UserError(self.env._('Only Payroll Managers can rollback a confirmed payslip.'))
                if slip.move_id and slip.move_id.state == 'posted':
                    reversed_moves = slip.move_id._reverse_moves(
                        default_values_list=[{'ref': f'Reversal of {slip.move_id.name}: {reason_txt}'}],
                        cancel=True,
                    )
                    reversal = reversed_moves[:1]
                new_state = 'generated'
            elif old_state == 'paid':
                raise UserError(self.env._('Paid payslips cannot be rolled back directly. Reverse payment first or adjust via next month arrear input.'))
            elif old_state == 'closed':
                raise UserError(self.env._('Closed payslips require Admin reopen before rollback.'))
            else:
                continue

            slip.write({'state': new_state, 'rollback_reason': False})
            log_model.create({
                'payslip_id': slip.id,
                'run_id': slip.run_id.id if slip.run_id else False,
                'employee_id': slip.employee_id.id,
                'from_state': old_state,
                'to_state': new_state,
                'reason': reason_txt,
                'reversal_move_id': reversal.id if reversal else False,
            })

    def action_mark_paid(self):
        self.write({'state': 'paid'})

    def action_close(self):
        self.write({'state': 'closed'})
