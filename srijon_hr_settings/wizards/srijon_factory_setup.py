from datetime import date, datetime, time

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

# field of the salary structure: (account name, account type, code to start from)
ACCOUNTS = {
    'expense_account_id': ('Wages and Salaries', 'expense', '600100'),
    'bonus_expense_account_id': ('Festival Bonus', 'expense', '600110'),
    'payable_account_id': ('Wages Payable', 'liability_current', '200100'),
    'deduction_account_id': ('Payroll Deductions Payable', 'liability_current', '200110'),
}
RULE_ACCOUNTS = {
    'STAMP': ('Revenue Stamp Payable', 'liability_current', '200120'),
    'ADV_DED': ('Advance to Employees', 'asset_current', '100500'),
}


class SrijonFactorySetup(models.TransientModel):
    _name = 'srijon.factory.setup'
    _description = 'Factory Setup'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    set_country = fields.Boolean(string='Bangladesh, Dhaka Time, BDT', default=True,
                                 help='The currency is only changed when the company has no journal entries yet.')
    set_calendar = fields.Boolean(string='Friday Weekly Off (48 Hours)', default=True)
    apply_calendar = fields.Boolean(string='Apply to Existing Employees', default=True, help='Only employees on the previous default schedule.')
    default_shift_id = fields.Many2one('srijon.hr.shift', string='Shift for Employees Without One')
    set_accounts = fields.Boolean(string='Salary Journal and Accounts', default=True)
    set_leaves = fields.Boolean(string='Create Leave Entitlements Now', default=True)
    set_holidays = fields.Boolean(string='Public Holidays', default=True)
    holiday_year = fields.Integer(default=lambda self: self._default_holiday_year())
    holiday_ids = fields.One2many('srijon.factory.setup.holiday', 'wizard_id', string='Holidays')

    @api.model
    def _default_holiday_year(self):
        today = fields.Date.context_today(self)
        return today.year + (today.month == 12)

    @api.onchange('holiday_year')
    def _onchange_holiday_year(self):
        year = self.holiday_year
        if not year or not 2000 <= year <= 2100:
            self.holiday_ids = [(5, 0, 0)]
            return
        Leaves = self.env['resource.calendar.leaves']
        existing = Leaves.search([
            ('company_id', '=', self.company_id.id), ('resource_id', '=', False),
            ('date_from', '<=', datetime(year, 12, 31, 23, 59)), ('date_to', '>=', datetime.combine(date(year, 1, 1), time.min))])
        self.holiday_ids = [(5, 0, 0)] + [
            (0, 0, {'date': day, 'name': name})
            for day, name in Leaves._srijon_bd_holidays(date(year, 1, 1), date(year, 12, 31)).items()
            if not any(h.date_from.date() <= day <= h.date_to.date() for h in existing)]

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group('hr.group_hr_manager'):
            raise AccessError(self.env._('Only HR Managers can run the factory setup.'))
        done = [getattr(self.sudo(), f'_apply_{step}')() for step in ('country', 'calendar', 'accounts', 'holidays', 'leaves') if self[f'set_{step}']]
        if self.default_shift_id:
            done.append(self.sudo()._apply_shift())
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Factory Setup Done'), 'message': '; '.join(filter(None, done)), 'type': 'success', 'sticky': True,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def _apply_country(self):
        company = self.company_id
        if company.country_id != self.env.ref('base.bd'):
            company.country_id = self.env.ref('base.bd')
        company.tz = 'Asia/Dhaka'
        currency = self.env.ref('base.BDT')
        # The currency of a company with journal entries cannot be changed.
        if company.currency_id != currency and not self.env['account.move.line'].search_count([('company_id', '=', company.id)], limit=1):
            currency.active = True
            company.currency_id = currency
        versions = self.env['hr.version'].with_context(active_test=False).search([('company_id', '=', company.id), ('tz', '=', 'UTC')])
        if versions:
            versions.write({'tz': 'Asia/Dhaka'})
        return self.env._('time zone Asia/Dhaka, currency %s', company.currency_id.name)

    def _apply_calendar(self):
        company, previous = self.company_id, self.company_id.resource_calendar_id
        calendar = company._srijon_friday_off_calendar()
        count = 0
        if previous != calendar:
            company.resource_calendar_id = calendar
            if self.apply_calendar:
                versions = self.env['hr.version'].search([
                    ('company_id', '=', company.id), ('resource_calendar_id', 'in', (previous.id, False)), ('employee_id', '!=', False)])
                if versions:
                    versions.write({'resource_calendar_id': calendar.id})
                count = len(versions.employee_id)
        return self.env._('Friday off (%s employees updated)', count)

    def _apply_shift(self):
        employees = self.env['hr.employee'].search([('company_id', '=', self.company_id.id), ('default_shift_id', '=', False)])
        if employees:
            employees.write({'default_shift_id': self.default_shift_id.id})
        return self.env._('shift set on %s employees', len(employees))

    def _apply_leaves(self):
        self.env['hr.leave.allocation']._srijon_sync_allocations(
            self.env['hr.employee'].search([('company_id', '=', self.company_id.id)]))
        return self.env._('leave entitlements')

    def _apply_holidays(self):
        Leaves = self.env['resource.calendar.leaves']
        Leaves.create([Leaves._srijon_holiday_vals(self.company_id, line.date, line.name) for line in self.holiday_ids])
        return self.env._('%s holidays', len(self.holiday_ids))

    def _apply_accounts(self):
        company = self.company_id
        if not self.env['account.account'].with_company(company).search_count([('company_ids', 'in', company.ids)], limit=1):
            raise UserError(self.env._('Install a chart of accounts first (Invoicing > Configuration > Settings), or untick "Salary Journal and Accounts".'))
        journal = self.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'general'), ('code', '=', 'SALR')], limit=1)
        journal = journal or self.env['account.journal'].create({
            'name': self.env._('Salary'), 'code': 'SALR', 'type': 'general', 'company_id': company.id})
        structures = self.env['srijon.salary.structure'].with_company(company).search([('company_id', 'in', (company.id, False))])
        for structure in structures:
            vals = {field: self._get_account(*spec).id for field, spec in ACCOUNTS.items() if not structure[field]}
            if not structure.journal_id:
                vals['journal_id'] = journal.id
            structure.write(vals)
            for rule in structure.rule_ids:
                if rule.liability_account_id:
                    continue
                if rule.code in RULE_ACCOUNTS:
                    rule.liability_account_id = self._get_account(*RULE_ACCOUNTS[rule.code])
                elif rule.code in ('ABS_DED', 'LWP_DED'):
                    # Money never earned: it lowers the wage expense, it is not owed to anybody.
                    rule.liability_account_id = structure.expense_account_id
        return self.env._('salary journal and accounts')

    def _get_account(self, name, account_type, code):
        Account = self.env['account.account'].with_company(self.company_id)
        account = Account.search([('name', '=', name), ('account_type', '=', account_type), ('company_ids', 'in', self.company_id.ids)], limit=1)
        if account:
            return account
        while Account.search_count([('code', '=', code), ('company_ids', 'in', self.company_id.ids)], limit=1):
            code = str(int(code) + 1)
        return Account.create({'name': name, 'code': code, 'account_type': account_type, 'company_ids': [(6, 0, self.company_id.ids)]})


class SrijonFactorySetupHoliday(models.TransientModel):
    _name = 'srijon.factory.setup.holiday'
    _description = 'Factory Setup Holiday'
    _order = 'date'

    wizard_id = fields.Many2one('srijon.factory.setup', required=True, ondelete='cascade')
    date = fields.Date(required=True)
    name = fields.Char(required=True)
