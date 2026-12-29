from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class SrijonPaymentSheet(models.Model):
    _name = 'srijon.payment.sheet'
    _description = 'Payroll Payment Sheet'
    _inherit = ['mail.thread', 'srijon.report.table', 'srijon.payroll.workflow.mixin']
    _order = 'id desc'

    name = fields.Char(required=True)
    run_id = fields.Many2one('srijon.payslip.run', string='Payslip Run', index=True)
    bonus_run_id = fields.Many2one('srijon.bonus.run', string='Bonus Run', index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    department_id = fields.Many2one('hr.department', string='Unit / Department')
    payment_method = fields.Selection(
        [
            ('bank', 'Bank Transfer'),
            ('mfs', 'Mobile Banking (MFS)'),
            ('cash', 'Cash'),
        ],
        string='Payment Method',
        required=True,
    )
    payment_date = fields.Date(default=fields.Date.context_today, required=True)
    journal_id = fields.Many2one(
        'account.journal', string='Paid From',
        domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', company_id)]",
        help='Bank or cash journal credited when the sheet is paid.')
    advice_reference = fields.Char(string='Advice Reference', help='Printed on the letter to the bank.')
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('paid', 'Paid'),
        ],
        default='draft',
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    exported_date = fields.Datetime(string='Sent to Bank / Printed', readonly=True, copy=False)
    move_id = fields.Many2one('account.move', string='Payment Entry', readonly=True, copy=False)
    line_ids = fields.One2many('srijon.payment.sheet.line', 'sheet_id', string='Payment Lines')
    total_amount = fields.Float(compute='_compute_total_amount', store=True, string='Total Amount')
    missing_account_count = fields.Integer(compute='_compute_total_amount', store=True, string='Without Account')

    @api.depends('line_ids.amount', 'line_ids.account_no', 'payment_method')
    def _compute_total_amount(self):
        for sheet in self:
            sheet.total_amount = round(sum(sheet.line_ids.mapped('amount')), 2)
            sheet.missing_account_count = 0 if sheet.payment_method == 'cash' else len(sheet.line_ids.filtered(lambda l: not l.account_no))

    @api.constrains('run_id', 'bonus_run_id')
    def _check_source(self):
        for sheet in self:
            if bool(sheet.run_id) == bool(sheet.bonus_run_id):
                raise ValidationError(self.env._('Select either a payslip run or a bonus run.'))

    def write(self, vals):
        if {'line_ids', 'run_id', 'bonus_run_id', 'payment_method', 'payment_date', 'journal_id', 'company_id'} & vals.keys() and 'paid' in self.mapped('state'):
            raise UserError(self.env._('A paid sheet cannot be changed. Reverse the payment first.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_paid(self):
        if 'paid' in self.mapped('state'):
            raise UserError(self.env._('A paid sheet cannot be deleted. Reverse the payment first.'))

    def action_generate_lines(self):
        """Unpaid, not held, and not already in another sheet."""
        for sheet in self:
            if sheet.state != 'draft':
                raise UserError(self.env._('Only a draft sheet can be regenerated.'))
            sheet.line_ids.unlink()
            sheet.exported_date = False
            source = sheet.run_id.payslip_ids if sheet.run_id else sheet.bonus_run_id.line_ids
            payable = source.filtered(lambda r: r._is_payable() and not r.payment_line_ids
                                      and (r.employee_id.sudo().payment_method or 'cash') == sheet.payment_method)
            if sheet.department_id:
                departments = self.env['hr.department'].search([('id', 'child_of', sheet.department_id.id)])
                payable = payable.filtered(lambda r: r.department_id in departments)
            values = []
            for record in payable:
                provider, account_no, holder = record.employee_id._srijon_payment_account(sheet.payment_method)
                values.append({
                    'sheet_id': sheet.id,
                    'payslip_id': record.id if sheet.run_id else False,
                    'bonus_line_id': False if sheet.run_id else record.id,
                    'employee_id': record.employee_id.id,
                    'department_id': record.department_id.id,
                    'bank_name': provider,
                    'account_no': account_no,
                    'holder_name': holder,
                    'amount': record._get_payable_amount(),
                })
            self.env['srijon.payment.sheet.line'].create(values)

    def action_mark_paid(self):
        for sheet in self:
            if sheet.state != 'draft':
                continue
            if not sheet.line_ids:
                raise UserError(self.env._('The sheet %s has no lines.', sheet.name))
            if sheet.missing_account_count:
                raise UserError(self.env._('%s employee(s) have no account number. Complete it on the employee and regenerate the lines, or change their payment method.', sheet.missing_account_count))
            sources = sheet.line_ids.payslip_id if sheet.run_id else sheet.line_ids.bonus_line_id
            if len(sources.filtered(lambda r: r._is_payable())) != len(sheet.line_ids):
                raise UserError(self.env._('Some salaries were rolled back, held or changed since the lines were generated. Regenerate the lines.'))
            if any(round(l.amount - (l.payslip_id or l.bonus_line_id)._get_payable_amount(), 2) for l in sheet.line_ids):
                raise UserError(self.env._('Some amounts changed since the lines were generated. Regenerate the lines.'))
            if self.env['srijon.payslip']._accounting_enabled():
                sheet._create_payment_move()
            sources._mark_paid()
            sheet._write_workflow({'state': 'paid'})

    def _create_payment_move(self):
        self.ensure_one()
        if not self.journal_id.default_account_id:
            raise UserError(self.env._('Select the bank or cash journal the salaries are paid from (with an account).'))
        totals = {}
        for line in self.line_ids:
            account = (line.payslip_id or line.bonus_line_id)._get_payable_account()
            if account:
                totals[account] = totals.get(account, 0.0) + line.amount
        total = round(sum(totals.values()), 2)
        if not total:
            return  # confirmed while accounting was disabled
        move = self.env['account.move'].sudo().with_company(self.company_id).create({
            'journal_id': self.journal_id.id, 'date': self.payment_date, 'ref': self.name, 'move_type': 'entry',
            'line_ids': [(0, 0, {'name': self.name, 'account_id': account.id, 'debit': round(amount, 2), 'credit': 0.0})
                         for account, amount in totals.items()]
            + [(0, 0, {'name': self.name, 'account_id': self.journal_id.default_account_id.id, 'debit': 0.0, 'credit': total})],
        })
        move.action_post()
        self._write_workflow({'move_id': move.id})

    def action_open_reverse(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Reverse Payment'),
            'res_model': 'srijon.payroll.rollback.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_payment_sheet_id': self.id},
        }

    def _reverse_payment(self, reason):
        self.env['srijon.payslip']._check_manager()
        for sheet in self.filtered(lambda s: s.state == 'paid'):
            if sheet.move_id.state == 'posted':
                sheet.move_id.sudo()._reverse_moves(
                    default_values_list=[{'ref': self.env._('Reversal of %(move)s: %(reason)s', move=sheet.move_id.sudo().name, reason=reason),
                                          'date': sheet.move_id.sudo().date}], cancel=True)
            (sheet.line_ids.payslip_id if sheet.run_id else sheet.line_ids.bonus_line_id)._mark_unpaid(reason)
            sheet._write_workflow({'state': 'draft', 'move_id': False, 'exported_date': False})
            sheet.message_post(body=self.env._('Payment reversed: %s', reason))

    # ------------------------------------------------------------ report
    def _get_report_pdf_action(self):
        return self.env.ref('srijon_hr_payroll.action_report_payment_sheet')

    def action_print_pdf(self):
        self.exported_date = fields.Datetime.now()
        return super().action_print_pdf()

    def action_export_xlsx(self):
        self.exported_date = fields.Datetime.now()
        return super().action_export_xlsx()

    def action_print_advice(self):
        self.ensure_one()
        if self.missing_account_count:
            raise UserError(self.env._('%s employee(s) have no account number.', self.missing_account_count))
        self.exported_date = fields.Datetime.now()
        return self.env.ref('srijon_hr_payroll.action_report_bank_advice').report_action(self)

    def _get_report_tables(self):
        self.ensure_one()
        _ = self.env._
        columns = [
            {'key': 'sl', 'label': _('SL'), 'type': 'int', 'width': 6},
            {'key': 'name', 'label': _('Name')},
            {'key': 'code', 'label': _('Code')},
            {'key': 'line', 'label': _('Line')},
        ]
        if self.payment_method != 'cash':
            columns += [
                {'key': 'holder', 'label': _('Account Holder'), 'width': 24},
                {'key': 'bank', 'label': _('Bank') if self.payment_method == 'bank' else _('Provider'), 'width': 20},
                {'key': 'account', 'label': _('Account No.'), 'width': 20},
            ]
        columns.append({'key': 'amount', 'label': _('Amount'), 'type': 'money', 'total': True})
        if self.payment_method == 'cash':
            columns.append({'key': 'signature', 'label': _('Signature / Thumb'), 'width': 24})
        rows = [{
            'sl': index, 'name': line.employee_id.name, 'code': line.employee_code or '', 'line': line.department_id.name or '',
            'holder': line.holder_name or '', 'bank': line.bank_name or '', 'account': line.account_no or '', 'amount': line.amount,
        } for index, line in enumerate(self.line_ids, 1)]
        return [{
            'title': self.name,
            'subtitle': self.payment_date.strftime('%d/%m/%Y'),
            'columns': columns,
            'groups': [{'name': False, 'rows': rows}],
            'signatures': [_('Prepared by'), _('Accounts'), _('Approved by')],
            'row_style': 'height: 34px;' if self.payment_method == 'cash' else '',
        }]

    def _get_amount_in_words(self):
        self.ensure_one()
        return self.company_id.currency_id.amount_to_text(self.total_amount)


class SrijonPaymentSheetLine(models.Model):
    _name = 'srijon.payment.sheet.line'
    _description = 'Payroll Payment Sheet Line'
    _order = 'department_id, employee_code, id'

    sheet_id = fields.Many2one('srijon.payment.sheet', required=True, ondelete='cascade', index=True)
    payslip_id = fields.Many2one('srijon.payslip', string='Payslip', index=True)
    bonus_line_id = fields.Many2one('srijon.bonus.run.line', string='Bonus Line', index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    employee_code = fields.Char(related='employee_id.employee_code', string='Code', store=True)
    department_id = fields.Many2one('hr.department', string='Department / Line')
    bank_name = fields.Char(string='Bank / Provider')
    account_no = fields.Char(string='Account / Wallet')
    holder_name = fields.Char(string='Account Holder')
    amount = fields.Float(string='Net Amount')

    _payslip_once = models.UniqueIndex('(payslip_id) WHERE payslip_id IS NOT NULL', 'This payslip is already in another payment sheet.')
    _bonus_once = models.UniqueIndex('(bonus_line_id) WHERE bonus_line_id IS NOT NULL', 'This bonus is already in another payment sheet.')


class SrijonPayslip(models.Model):
    _inherit = 'srijon.payslip'

    def _is_payable(self):
        self.ensure_one()
        return self.state == 'confirmed' and self.net_amount > 0 and not self.salary_held

    def _get_payable_amount(self):
        return self.net_amount

    def _get_payable_account(self):
        return self.line_ids.filtered(lambda l: l.category_code == 'NET').account_id[:1]
