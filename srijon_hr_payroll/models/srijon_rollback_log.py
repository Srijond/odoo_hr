from odoo import api, fields, models
from odoo.exceptions import UserError


class SrijonPayrollRollbackLog(models.Model):
    _name = 'srijon.payroll.rollback.log'
    _description = 'Payroll Rollback Audit Log'
    _order = 'rollback_date desc, id desc'

    payslip_id = fields.Many2one('srijon.payslip', string='Payslip', ondelete='set null')
    run_id = fields.Many2one('srijon.payslip.run', string='Payslip Run', ondelete='set null')
    bonus_run_id = fields.Many2one('srijon.bonus.run', string='Bonus Run', ondelete='set null')
    employee_id = fields.Many2one('hr.employee', string='Employee')
    from_state = fields.Char(string='Previous State', required=True)
    to_state = fields.Char(string='New State', required=True)
    reason = fields.Text(required=True)
    reversal_move_id = fields.Many2one('account.move', string='Reversal Journal Entry', readonly=True)
    user_id = fields.Many2one('res.users', string='Rolled Back By', default=lambda self: self.env.uid, readonly=True)
    rollback_date = fields.Datetime(string='Date', default=fields.Datetime.now, readonly=True)

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._('The rollback log cannot be changed.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(self.env._('The rollback log cannot be deleted.'))
