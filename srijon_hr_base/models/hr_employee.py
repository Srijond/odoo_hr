from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError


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
        default=lambda self: self.env['ir.config_parameter'].sudo().get_int('srijon_hr.default_notice_period', 30),
        tracking=True,
    )
    salary_held_up = fields.Boolean(
        string='Salary Held Up',
        default=False,
        tracking=True,
        groups='hr.group_hr_user',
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
        groups='hr.group_hr_user',
    )
    mfs_provider_id = fields.Many2one(
        'srijon.hr.mfs.provider',
        string='MFS Provider',
        tracking=True,
        groups='hr.group_hr_user',
    )
    mfs_account_no = fields.Char(
        string='MFS Account / Wallet No.',
        tracking=True,
        groups='hr.group_hr_user',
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
        groups='hr.group_hr_user',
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
        params = self.env['ir.config_parameter'].sudo()
        auto_code = params.get_bool('srijon_hr.auto_employee_code', True)
        probation_months = params.get_int('srijon_hr.default_probation_months', 3)
        for vals in vals_list:
            if auto_code and not vals.get('employee_code') and vals.get('employee_type_id'):
                vals['employee_code'] = self._srijon_next_code(vals['employee_type_id'])
            if probation_months and not vals.get('probation_end') and vals.get('contract_date_start'):
                vals['probation_end'] = fields.Date.to_date(vals['contract_date_start']) + relativedelta(months=probation_months)
        employees = super().create(vals_list)
        if params.get_bool('srijon_hr.birthday_mandatory') and not self.env.context.get('install_mode'):
            missing = employees.filtered(lambda e: not e.birthday)
            if missing:
                raise ValidationError(self.env._('Date of birth is mandatory: %s', ', '.join(missing.mapped('name'))))
        return employees

    def write(self, vals):
        result = super().write(vals)
        if vals.get('employee_type_id') and self.env['ir.config_parameter'].sudo().get_bool('srijon_hr.auto_employee_code', True):
            for employee in self.filtered(lambda e: not e.employee_code):
                code = self._srijon_next_code(vals['employee_type_id'])
                if code:
                    employee.employee_code = code
        return result

    @api.model
    def _srijon_next_code(self, employee_type_id):
        sequence = self.env['hr.employee.type'].sudo().browse(employee_type_id).sequence_id
        return sequence.next_by_id() if sequence else False

    @api.model
    def get_import_templates(self):
        return [{
            'label': self.env._('Srijon Employee Import Template (Excel)'),
            'template': '/srijon_hr_base/static/xls/srijon_employee_import.xlsx',
        }]
