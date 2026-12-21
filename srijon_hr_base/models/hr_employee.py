from odoo import api, fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    employee_code = fields.Char(
        string='Employee Code',
        copy=False,
        index=True,
        tracking=True,
        help='Unique employee identifier generated from the Employee Type sequence.',
    )
    confirmation_date = fields.Date(
        string='Confirmation Date',
        tracking=True,
    )
    probation_end = fields.Date(
        string='Probation End Date',
        tracking=True,
    )
    notice_period = fields.Integer(
        string='Notice Period (Days)',
        default=30,
        tracking=True,
    )
    salary_held_up = fields.Boolean(
        string='Salary Held Up',
        default=False,
        tracking=True,
        help='When enabled, this employee is excluded from payroll payment sheets.',
    )
    payment_method = fields.Selection(
        [
            ('bank', 'Bank Transfer'),
            ('cash', 'Cash'),
            ('mfs', 'Mobile Banking (MFS)'),
        ],
        string='Payment Method',
        default='cash',
        tracking=True,
    )
    mfs_provider_id = fields.Many2one(
        'srijon.hr.mfs.provider',
        string='MFS Provider',
        tracking=True,
    )
    mfs_account_no = fields.Char(
        string='MFS Account / Wallet No.',
        tracking=True,
    )
    grade_id = fields.Many2one(
        'srijon.hr.grade',
        related='version_id.grade_id',
        readonly=False,
        inherited=True,
        string='Pay Grade',
    )
    gross_wage = fields.Monetary(
        related='version_id.gross_wage',
        readonly=False,
        inherited=True,
        string='Gross Salary',
    )
    is_ot_eligible = fields.Boolean(
        related='version_id.is_ot_eligible',
        readonly=False,
        inherited=True,
        string='OT Eligible',
    )

    _employee_code_company_unique = models.Constraint(
        'UNIQUE(employee_code, company_id)',
        'Employee code must be unique per company.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('employee_code') and vals.get('employee_type_id'):
                emp_type = self.env['hr.employee.type'].browse(vals['employee_type_id'])
                if emp_type.sequence_id:
                    vals['employee_code'] = emp_type.sequence_id.next_by_id()
        return super().create(vals_list)
