from odoo import fields, models
from odoo.exceptions import UserError


class SrijonBonusRun(models.Model):
    _name = 'srijon.bonus.run'
    _description = 'Festival Bonus Run'
    _order = 'cutoff_date desc, id desc'

    name = fields.Char(required=True)
    cutoff_date = fields.Date(string='Cut-off Date', required=True, default=fields.Date.today)
    department_id = fields.Many2one('hr.department', string='Unit / Department')
    employee_type_id = fields.Many2one('hr.employee.type', string='Employee Type')
    religion = fields.Selection(
        [
            ('islam', 'Islam'),
            ('hinduism', 'Hinduism'),
            ('christianity', 'Christianity'),
            ('buddhism', 'Buddhism'),
            ('other', 'Other'),
        ],
        string='Religion Filter',
        help='e.g. Islam for Eid Bonus, Hinduism for Puja Bonus.',
    )
    full_bonus_months = fields.Integer(string='Months for 100% Basic', default=12)
    half_bonus_months = fields.Integer(string='Months for 50% Basic', default=6)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('generated', 'Generated'),
            ('confirmed', 'Confirmed'),
            ('paid', 'Paid'),
        ],
        default='draft',
        required=True,
    )
    line_ids = fields.One2many('srijon.bonus.run.line', 'run_id', string='Bonus Lines')

    def _service_months(self, emp):
        start_date = emp.contract_date_start or (emp.create_date.date() if emp.create_date else self.cutoff_date)
        if not start_date or start_date > self.cutoff_date:
            return 0
        return (self.cutoff_date.year - start_date.year) * 12 + (self.cutoff_date.month - start_date.month)

    def _estimate_basic(self, emp):
        gross = emp.gross_wage or 0.0
        if gross > 2450.0:
            return round((gross - 2450.0) / 1.5, 2)
        return round(gross, 2)

    def action_generate(self):
        for run in self:
            domain = [('company_id', '=', run.company_id.id)]
            if run.department_id:
                domain.append(('department_id', 'child_of', run.department_id.id))
            if run.employee_type_id:
                domain.append(('employee_type_id', '=', run.employee_type_id.id))
            if run.religion:
                domain.append(('religion', '=', run.religion))
            employees = self.env['hr.employee'].search(domain)
            if not employees:
                raise UserError(self.env._('No employees match the bonus run filters.'))

            run.line_ids.unlink()
            cmds = []
            for emp in employees:
                months = run._service_months(emp)
                if months >= run.full_bonus_months:
                    pct = 100.0
                elif months >= run.half_bonus_months:
                    pct = 50.0
                else:
                    pct = 0.0
                basic = run._estimate_basic(emp)
                bonus_amt = round(basic * (pct / 100.0), 2)
                cmds.append((0, 0, {
                    'employee_id': emp.id,
                    'service_months': months,
                    'basic_amount': basic,
                    'bonus_percent': pct,
                    'bonus_amount': bonus_amt,
                }))
            run.line_ids = cmds
            run.state = 'generated'

    def action_confirm(self):
        if not self.env.user.has_group('srijon_hr_payroll.group_srijon_payroll_manager'):
            raise UserError(self.env._('Only Payroll Managers can confirm a bonus run.'))
        self.write({'state': 'confirmed'})

    def action_mark_paid(self):
        self.write({'state': 'paid'})


class SrijonBonusRunLine(models.Model):
    _name = 'srijon.bonus.run.line'
    _description = 'Festival Bonus Run Line'

    run_id = fields.Many2one('srijon.bonus.run', required=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    employee_code = fields.Char(related='employee_id.employee_code', string='Code')
    service_months = fields.Integer(string='Service (Months)')
    basic_amount = fields.Float(string='Basic')
    bonus_percent = fields.Float(string='Bonus %')
    bonus_amount = fields.Float(string='Bonus Amount')
