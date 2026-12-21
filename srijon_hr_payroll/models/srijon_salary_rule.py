from odoo import fields, models


class SrijonSalaryRuleCategory(models.Model):
    _name = 'srijon.salary.rule.category'
    _description = 'Salary Rule Category'
    _order = 'sequence, code'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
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
    amount_percentage = fields.Float(string='Percentage (%)')
    percentage_base_code = fields.Char(string='Percentage Base Rule Code', default='BASIC')
    formula = fields.Text(
        string='Python Formula',
        help='Assign the result to variable `result`. Available: employee, version, worked_days, inputs, categories, rules, gross, basic, env, payslip.',
    )
    expense_account_id = fields.Many2one('account.account', string='Debit Account (Expense)')
    liability_account_id = fields.Many2one('account.account', string='Credit Account (Payable/Liability)')
    note = fields.Text()

    _code_structure_unique = models.Constraint(
        'UNIQUE(code, structure_id)',
        'Rule code must be unique within a salary structure.',
    )


class SrijonSalaryStructure(models.Model):
    _name = 'srijon.salary.structure'
    _description = 'Salary Structure'
    _order = 'sequence, code'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    journal_id = fields.Many2one(
        'account.journal',
        string='Payroll Journal',
        domain="[('type', '=', 'general')]",
    )
    rule_ids = fields.One2many('srijon.salary.rule', 'structure_id', string='Salary Rules')
    note = fields.Text()

    _code_company_unique = models.Constraint(
        'UNIQUE(code, company_id)',
        'Salary structure code must be unique per company.',
    )
