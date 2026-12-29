from odoo import api, fields, models
from odoo.exceptions import UserError


class SrijonPayrollRollbackWizard(models.TransientModel):
    _name = 'srijon.payroll.rollback.wizard'
    _description = 'Payroll Rollback'

    run_id = fields.Many2one('srijon.payslip.run', readonly=True)
    bonus_run_id = fields.Many2one('srijon.bonus.run', readonly=True)
    payment_sheet_id = fields.Many2one('srijon.payment.sheet', readonly=True)
    payslip_ids = fields.Many2many(
        'srijon.payslip', string='Only These Payslips',
        domain="[('run_id', '=', run_id), ('state', 'in', ('generated', 'confirmed', 'closed'))]",
        help='Empty: the whole run.')
    reason = fields.Text(required=True)
    to_draft = fields.Boolean(
        string='Back to Draft',
        help='Also remove the computed lines, so attendance or salary can be corrected and the payslip generated again.')
    warning = fields.Text(compute='_compute_warning')

    def _get_payslips(self):
        self.ensure_one()
        return self.payslip_ids or self.run_id.payslip_ids

    @api.depends('payslip_ids', 'run_id', 'bonus_run_id', 'payment_sheet_id')
    def _compute_warning(self):
        _ = self.env._
        for wizard in self:
            lines = []
            if wizard.payment_sheet_id:
                lines.append(_('The payment entry is reversed and %s salaries become unpaid again.', len(wizard.payment_sheet_id.line_ids)))
            else:
                if wizard.bonus_run_id:
                    sheets = wizard.bonus_run_id.line_ids.payment_line_ids.sheet_id
                else:
                    slips = wizard._get_payslips()
                    sheets = slips.payment_line_ids.sheet_id
                    paid = slips.filtered(lambda s: s.state == 'paid')
                    if paid:
                        lines.append(_('%s payslip(s) are already paid: reverse their payment sheet first.', len(paid)))
                    if slips.move_id:
                        lines.append(_('A reversal entry will be posted for the confirmed payslips.'))
                exported = sheets.filtered(lambda s: s.state == 'draft' and s.exported_date)
                if exported:
                    lines.append(_('Already printed or sent to the bank: %s. Tell the bank not to use it.', ', '.join(exported.mapped('name'))))
            wizard.warning = '\n'.join(lines)

    def action_apply(self):
        self.ensure_one()
        if not (self.reason or '').strip():
            raise UserError(self.env._('Please enter a reason.'))
        if self.payment_sheet_id:
            self.payment_sheet_id._reverse_payment(self.reason)
        elif self.bonus_run_id:
            self.bonus_run_id.action_rollback(self.reason)
        else:
            slips = self._get_payslips()
            closed = slips.filtered(lambda s: s.state == 'closed')
            if closed:
                self._reopen(closed)
            else:
                slips = slips.filtered(lambda s: s.state != 'draft')
                if not slips:
                    raise UserError(self.env._('Nothing to roll back.'))
                confirmed = slips.filtered(lambda s: s.state == 'confirmed')
                slips.action_rollback(self.reason)
                if self.to_draft and confirmed:
                    confirmed.action_rollback(self.reason)
        return {'type': 'ir.actions.act_window_close'}

    def _reopen(self, slips):
        """Closed is the final state: only an administrator goes back, and only to paid."""
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(self.env._('Only an administrator can reopen closed payslips.'))
        changes = {}
        for slip in slips:
            new = 'paid' if slip.payment_line_ids.sheet_id.filtered(lambda s: s.state == 'paid') or slip.net_amount > 0 else 'confirmed'
            changes[slip] = ('closed', new)
            slip._write_workflow({'state': new})
        slips._log(self.reason, changes)
