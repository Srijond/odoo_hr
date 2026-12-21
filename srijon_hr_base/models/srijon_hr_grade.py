from odoo import fields, models


class SrijonHrGrade(models.Model):
    _name = 'srijon.hr.grade'
    _description = 'Employee Pay Grade'
    _order = 'sequence, code, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        default=lambda self: self.env.company.currency_id,
    )
    min_wage = fields.Monetary(string='Minimum Gross Wage', currency_field='currency_id')
    max_wage = fields.Monetary(string='Maximum Gross Wage', currency_field='currency_id')
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
    )
    active = fields.Boolean(default=True)
    description = fields.Text()

    _code_company_unique = models.Constraint(
        'UNIQUE(code, company_id)',
        'Grade code must be unique per company.',
    )
