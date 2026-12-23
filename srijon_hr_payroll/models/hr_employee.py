from odoo import models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def write(self, vals):
        result = super().write(vals)
        if 'salary_held_up' in vals:
            self.env['srijon.payslip'].sudo().search([
                ('employee_id', 'in', self.ids),
                ('state', 'in', ('draft', 'generated', 'confirmed')),
            ]).write({'salary_held': vals['salary_held_up']})
        return result

    def _srijon_payment_account(self, method):
        """``(bank or provider, account number, account holder)`` to pay the salary to."""
        self.ensure_one()
        employee = self.sudo()
        if method == 'mfs':
            return employee.mfs_provider_id.name or '', employee.mfs_account_no or '', employee.name
        if method == 'bank':
            account = employee.primary_bank_account_id or employee.bank_account_ids[:1]
            return account.bank_name or '', account.account_number or '', account.holder_name or employee.name
        return '', '', employee.name
