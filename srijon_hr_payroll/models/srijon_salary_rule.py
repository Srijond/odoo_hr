from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.safe_eval import safe_eval, test_python_expr


class SrijonSalaryRuleCategory(models.Model):
    _name = 'srijon.salary.rule.category'
    _description = 'Salary Rule Category'
    _order = 'sequence, code'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True, index=True,
        help='DED: deductions. GROSS: subtotal, never posted. NET: amount payable. Anything else: earnings.')
    sequence = fields.Integer(default=10)
    note = fields.Text()

    _code_unique = models.Constraint(
        'UNIQUE(code)',
        'Salary rule category code must be unique.',
    )


class SrijonSalaryRule(models.Model):
    _name = 'srijon.salary.rule'
    _description = 'Salary Rule'
    _order = 'sequence, code'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    category_id = fields.Many2one('srijon.salary.rule.category', string='Category', required=True)
    structure_id = fields.Many2one('srijon.salary.structure', string='Salary Structure', ondelete='cascade')
    active = fields.Boolean(default=True)
    is_basic = fields.Boolean(string='Is Basic', default=False)
    appears_on_payslip = fields.Boolean(string='Appears on Payslip', default=True)
    calculation_type = fields.Selection(
        [
            ('fixed', 'Fixed Amount'),
            ('percentage', 'Percentage'),
            ('python', 'Python Formula'),
        ],
        string='Calculation Type',
        default='fixed',
        required=True,
    )
    amount_fixed = fields.Float(string='Fixed Amount')
    prorate = fields.Boolean(
        string='Prorate', default=True,
        help='Reduce the fixed amount for employees who joined or left during the month.')
    amount_percentage = fields.Float(string='Percentage (%)')
    percentage_base_code = fields.Char(string='Percentage Base Rule Code', default='BASIC')
    formula = fields.Text(
        string='Python Formula',
        help='Assign the amount to `result` (deductions are negative). Available: employee, version, worked_days, inputs, '
             'categories, rules, gross and basic (prorated), gross_full and basic_full (full month), prorata, '
             'param(key, default) and flag(key, default) for HR settings, env, payslip.',
    )
    expense_account_id = fields.Many2one(
        'account.account', string='Expense Account',
        help='Earnings: debited. Empty: the expense account of the structure.')
    liability_account_id = fields.Many2one(
        'account.account', string='Liability Account',
        help='Deductions and net payable: credited. Empty: the accounts of the structure.')
    note = fields.Text()

    _code_structure_unique = models.Constraint(
        'UNIQUE(code, structure_id)',
        'Rule code must be unique within a salary structure.',
    )

    @api.constrains('formula', 'calculation_type')
    def _check_formula(self):
        for rule in self.filtered(lambda r: r.calculation_type == 'python' and r.formula):
            message = test_python_expr(expr=rule.formula.strip(), mode='exec')
            if message:
                raise ValidationError(self.env._('Rule %(rule)s: %(error)s', rule=rule.code, error=message))

    def _compute_amount(self, localdict):
        self.ensure_one()
        if self.calculation_type == 'fixed':
            return self.amount_fixed * (localdict['prorata'] if self.prorate else 1.0)
        if self.calculation_type == 'percentage':
            return localdict['rules'].get(self.percentage_base_code, 0.0) * self.amount_percentage / 100.0
        if not self.formula:
            return 0.0
        localdict['result'] = 0.0
        try:
            safe_eval(self.formula.strip(), localdict, mode='exec')
        except Exception as error:
            raise UserError(self.env._(
                'Salary rule %(rule)s failed for %(employee)s: %(error)s',
                rule=self.code, employee=localdict['employee'].name, error=error)) from error
        return float(localdict.get('result') or 0.0)

    def _get_account(self):
        """Account of the rule's journal item. False for subtotals, empty when it is not set up."""
        self.ensure_one()
        code, structure = self.category_id.code, self.structure_id
        if code == 'GROSS':
            return False
        if code == 'NET':
            return self.liability_account_id or structure.payable_account_id
        if code == 'DED':
            return self.liability_account_id or structure.deduction_account_id
        return self.expense_account_id or structure.expense_account_id


class SrijonSalaryStructure(models.Model):
    _name = 'srijon.salary.structure'
    _description = 'Salary Structure'
    _order = 'sequence, code'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    employee_type_ids = fields.Many2many(
        'hr.employee.type', string='Employee Types',
        help='Employees paid with this structure. Empty: everyone not covered by another structure.')
    journal_id = fields.Many2one(
        'account.journal',
        string='Payroll Journal',
        domain="[('type', '=', 'general')]",
    )
    expense_account_id = fields.Many2one('account.account', string='Wages Expense Account')
    deduction_account_id = fields.Many2one('account.account', string='Deductions Account')
    payable_account_id = fields.Many2one('account.account', string='Wages Payable Account')
    bonus_expense_account_id = fields.Many2one('account.account', string='Festival Bonus Expense Account')
    rule_ids = fields.One2many('srijon.salary.rule', 'structure_id', string='Salary Rules')
    note = fields.Text()

    _code_company_unique = models.Constraint(
        'UNIQUE(code, company_id)',
        'Salary structure code must be unique per company.',
    )

    def _get_employee_type_domain(self):
        self.ensure_one()
        if self.employee_type_ids:
            return [('employee_type_id', 'in', self.employee_type_ids.ids)]
        others = self.search([('id', '!=', self.id), ('company_id', 'in', (self.company_id.id, False))]).employee_type_ids
        return ['|', ('employee_type_id', '=', False), ('employee_type_id', 'not in', others.ids)] if others else []

    def _get_journal(self, company):
        self.ensure_one()
        if self.journal_id:
            return self.journal_id
        journal_id = self.env['ir.config_parameter'].sudo().get_int('srijon_hr.default_payroll_journal_id')
        journal = self.env['account.journal'].browse(journal_id).exists()
        if journal.company_id == company:
            return journal
        return self.env['account.journal'].search([('type', '=', 'general'), ('company_id', '=', company.id)], limit=1)

    def _get_missing_accounts(self):
        """Names of the active rules without an account."""
        self.ensure_one()
        return [rule.name for rule in self.rule_ids.filtered('active')
                if rule.category_id.code != 'GROSS' and not rule._get_account()]

    def _get_basic(self, employee, version, on_date):
        """Full-month basic of an employee, from the structure's own rules."""
        self.ensure_one()
        payslip = self.env['srijon.payslip'].new({
            'employee_id': employee.id, 'structure_id': self.id,
            'date_from': on_date.replace(day=1), 'date_to': on_date})
        localdict = payslip._get_localdict(version, version.gross_wage or 0.0, 1.0, payslip._empty_worked_days(), {})
        for rule in self.rule_ids.filtered('active').sorted('sequence'):
            amount = round(rule._compute_amount(localdict), 2)
            localdict['rules'][rule.code] = amount
            if rule.is_basic or rule.code == 'BASIC':
                return amount
        return version.gross_wage or 0.0
