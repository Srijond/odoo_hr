from odoo import fields, models


class SrijonPayslipInputType(models.Model):
    _name = 'srijon.payslip.input.type'
    _description = 'Payslip Input Type'
    _order = 'code'

    name = fields.Char(required=True)
    code = fields.Char(required=True, index=True)
    note = fields.Text()

    _code_unique = models.Constraint(
        'UNIQUE(code)',
        'Input type code must be unique.',
    )


class SrijonPayslipInput(models.Model):
    _name = 'srijon.payslip.input'
    _description = 'Payslip Manual Input (Arrear / Advance / Recovery)'
    _order = 'date desc, id desc'

    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True)
    input_type_id = fields.Many2one('srijon.payslip.input.type', string='Input Type', required=True)
    code = fields.Char(related='input_type_id.code', store=True, string='Code')
    date = fields.Date(string='Effective Date', required=True, default=fields.Date.today)
    amount = fields.Float(string='Amount', required=True)
    description = fields.Char()
    payslip_id = fields.Many2one('srijon.payslip', string='Applied Payslip', ondelete='set null')
    company_id = fields.Many2one('res.company', related='employee_id.company_id', store=True)
