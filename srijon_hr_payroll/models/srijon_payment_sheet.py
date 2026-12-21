from odoo import api, fields, models


class SrijonPaymentSheet(models.Model):
    _name = 'srijon.payment.sheet'
    _description = 'Payroll Payment Sheet'
    _order = 'id desc'

    name = fields.Char(required=True)
    run_id = fields.Many2one('srijon.payslip.run', string='Payslip Run', required=True)
    payment_method = fields.Selection(
        [
            ('bank', 'Bank Transfer'),
            ('mfs', 'Mobile Banking (MFS)'),
            ('cash', 'Cash'),
        ],
        string='Payment Method',
        required=True,
    )
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('paid', 'Paid'),
        ],
        default='draft',
        required=True,
    )
    line_ids = fields.One2many('srijon.payment.sheet.line', 'sheet_id', string='Payment Lines')
    total_amount = fields.Float(compute='_compute_total_amount', store=True, string='Total Amount')

    @api.depends('line_ids.amount')
    def _compute_total_amount(self):
        for sheet in self:
            sheet.total_amount = round(sum(sheet.line_ids.mapped('amount')), 2)

    def action_generate_lines(self):
        for sheet in self:
            sheet.line_ids.unlink()
            slips = sheet.run_id.payslip_ids.filtered(
                lambda s: s.state in ('confirmed', 'paid')
                and s.employee_id.payment_method == sheet.payment_method
                and not s.employee_id.salary_held_up
                and s.net_amount > 0
            )
            cmds = []
            for slip in slips:
                account_ref = ''
                if sheet.payment_method == 'mfs':
                    prov = slip.employee_id.mfs_provider_id.name or 'MFS'
                    account_ref = f'{prov}: {slip.employee_id.mfs_account_no or ""}'
                elif sheet.payment_method == 'bank' and slip.employee_id.bank_account_ids:
                    account_ref = slip.employee_id.bank_account_ids[0].acc_number or ''
                cmds.append((0, 0, {
                    'payslip_id': slip.id,
                    'employee_id': slip.employee_id.id,
                    'account_ref': account_ref,
                    'amount': slip.net_amount,
                }))
            sheet.line_ids = cmds

    def action_mark_paid(self):
        for sheet in self:
            sheet.line_ids.mapped('payslip_id').action_mark_paid()
            sheet.state = 'paid'


class SrijonPaymentSheetLine(models.Model):
    _name = 'srijon.payment.sheet.line'
    _description = 'Payroll Payment Sheet Line'

    sheet_id = fields.Many2one('srijon.payment.sheet', required=True, ondelete='cascade')
    payslip_id = fields.Many2one('srijon.payslip', string='Payslip', required=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    employee_code = fields.Char(related='employee_id.employee_code', string='Code')
    account_ref = fields.Char(string='Account / Wallet')
    amount = fields.Float(string='Net Amount')
