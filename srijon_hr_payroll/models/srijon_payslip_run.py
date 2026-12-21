from odoo import fields, models
from odoo.exceptions import UserError


class SrijonPayslipRun(models.Model):
    _name = 'srijon.payslip.run'
    _description = 'Payroll Payslip Run'
    _order = 'date_from desc, id desc'

    name = fields.Char(required=True)
    date_from = fields.Date(string='Date From', required=True)
    date_to = fields.Date(string='Date To', required=True)
    structure_id = fields.Many2one('srijon.salary.structure', string='Salary Structure', required=True)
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
    )
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('generated', 'Generated'),
            ('confirmed', 'Confirmed'),
            ('paid', 'Paid'),
            ('closed', 'Closed'),
        ],
        default='draft',
        required=True,
    )
    payslip_ids = fields.One2many('srijon.payslip', 'run_id', string='Payslips')
    precheck_summary = fields.Text(string='Pre-check Summary', readonly=True)
    payslip_count = fields.Integer(compute='_compute_payslip_count', string='Payslips')

    def _compute_payslip_count(self):
        for run in self:
            run.payslip_count = len(run.payslip_ids)

    def _get_target_employees(self):
        self.ensure_one()
        domain = [('company_id', '=', self.company_id.id)]
        if self.department_id:
            domain.append(('department_id', 'child_of', self.department_id.id))
        if self.employee_type_id:
            domain.append(('employee_type_id', '=', self.employee_type_id.id))
        if self.religion:
            domain.append(('religion', '=', self.religion))
        return self.env['hr.employee'].search(domain)

    def action_precheck(self):
        for run in self:
            emps = run._get_target_employees()
            locked = self.env['srijon.attendance.period']._is_date_locked(run.date_to, run.department_id)
            missing_gross = emps.filtered(lambda e: not e.gross_wage)
            missing_mfs = emps.filtered(lambda e: e.payment_method == 'mfs' and not e.mfs_account_no)
            lines = [
                f'Target Employees: {len(emps)}',
                f'Attendance Period Locked: {"YES" if locked else "NO"}',
                f'Missing Gross Wage: {len(missing_gross)}',
                f'Missing MFS Account No: {len(missing_mfs)}',
            ]
            run.precheck_summary = '\n'.join(lines)

    def action_generate_payslips(self):
        slip_model = self.env['srijon.payslip']
        for run in self:
            run.action_precheck()
            emps = run._get_target_employees()
            if not emps:
                raise UserError(self.env._('No employees match the run filters.'))
            for emp in emps:
                slip = slip_model.search([
                    ('employee_id', '=', emp.id),
                    ('date_from', '=', run.date_from),
                    ('date_to', '=', run.date_to),
                    ('structure_id', '=', run.structure_id.id),
                ], limit=1)
                if not slip:
                    slip = slip_model.create({
                        'employee_id': emp.id,
                        'date_from': run.date_from,
                        'date_to': run.date_to,
                        'structure_id': run.structure_id.id,
                        'run_id': run.id,
                    })
                elif not slip.run_id:
                    slip.run_id = run.id
                if slip.state in ('draft', 'generated'):
                    slip.action_compute_sheet()
            run.state = 'generated'

    def action_confirm(self):
        for run in self:
            if not self.env.user.has_group('srijon_hr_payroll.group_srijon_payroll_manager'):
                raise UserError(self.env._('Only Payroll Managers can confirm a payroll run.'))
            run.payslip_ids.filtered(lambda s: s.state == 'generated').action_confirm()
            run.state = 'confirmed'

    def action_mark_paid(self):
        for run in self:
            run.payslip_ids.filtered(lambda s: s.state == 'confirmed').action_mark_paid()
            run.state = 'paid'

    def action_close(self):
        for run in self:
            run.payslip_ids.action_close()
            run.state = 'closed'
