from odoo import api, fields, models


class SrijonWageBoard(models.Model):
    _name = 'srijon.wage.board'
    _description = 'RMG Wage Board'
    _order = 'date_from desc, id desc'

    name = fields.Char(required=True)
    date_from = fields.Date(string='Effective From', required=True)
    active = fields.Boolean(default=True, help='Only active wage boards are used by the payroll.')
    house_rent_percent = fields.Float(string='House Rent (% of Basic)', default=50.0, required=True)
    medical = fields.Float(string='Medical Allowance')
    transport = fields.Float(string='Transport Allowance')
    food = fields.Float(string='Food Allowance')
    company_id = fields.Many2one('res.company', string='Company', help='Empty: every company.')
    line_ids = fields.One2many('srijon.wage.board.line', 'board_id', string='Minimum Wages', copy=True)
    note = fields.Text()

    @api.model
    def _get_for(self, company, on_date):
        boards = self.sudo().search([('company_id', 'in', (company.id, False))], order='date_from desc, company_id, id desc')
        # Months before the first known board use that board.
        return boards.filtered(lambda b: b.date_from <= on_date)[:1] or boards[-1:]

    @api.model
    def _split(self, payslip, gross, prorata=1.0):
        """Split a gross salary: the allowances are fixed, house rent is a share of basic, basic is the rest.

        The house rent takes the rounding difference, so the heads always add up to the gross.
        """
        board = self._get_for(payslip.employee_id.company_id, payslip.date_to)
        ratio = 1.0 + board.house_rent_percent / 100.0
        fixed = {code: round(amount * prorata, 2) for code, amount in (
            ('MED', board.medical), ('CONV', board.transport), ('FOOD', board.food))}
        if gross <= sum(fixed.values()):
            fixed = dict.fromkeys(fixed, 0.0)
        rest = round(gross - sum(fixed.values()), 2)
        basic = round(rest / ratio, 2)
        return {'BASIC': basic, 'HR': round(rest - basic, 2), **fixed}


class SrijonWageBoardLine(models.Model):
    _name = 'srijon.wage.board.line'
    _description = 'RMG Minimum Wage by Grade'
    _order = 'min_gross desc'

    board_id = fields.Many2one('srijon.wage.board', required=True, ondelete='cascade')
    grade_id = fields.Many2one('srijon.hr.grade', required=True)
    min_gross = fields.Float(string='Minimum Gross', required=True)
