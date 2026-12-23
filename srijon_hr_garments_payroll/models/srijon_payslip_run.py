from odoo import models


class SrijonPayslipRun(models.Model):
    _inherit = 'srijon.payslip.run'

    def _get_precheck_lines(self, employees):
        lines = super()._get_precheck_lines(employees)
        board = self.env['srijon.wage.board']._get_for(self.company_id, self.date_to)
        minimum = {line.grade_id: line.min_gross for line in board.line_ids}
        below = employees.sudo().filtered(lambda e: e.gross_wage and e.gross_wage < minimum.get(e.grade_id, 0.0))
        lines.append((self.env._('Below the minimum wage (%s)', board.name or '-'), below))
        return lines
