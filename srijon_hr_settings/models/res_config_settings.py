from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # 1. UI & Layout
    srijon_menu_layout = fields.Selection(
        [
            ('left_drawer', 'Left Navigation Drawer'),
            ('top_bar', 'Standard Odoo Top Bar'),
        ],
        string='Menu Layout',
        default='left_drawer',
        config_parameter='srijon_hr.menu_layout',
    )
    srijon_chatter_default_hidden = fields.Boolean(
        string='Hide Chatter by Default',
        default=True,
        config_parameter='srijon_hr.chatter_default_hidden',
    )

    # 2. Employee & HR
    srijon_auto_employee_code = fields.Boolean(
        string='Auto-generate Employee Code',
        default=True,
        config_parameter='srijon_hr.auto_employee_code',
    )
    srijon_default_notice_period = fields.Integer(
        string='Default Notice Period (Days)',
        default=30,
        config_parameter='srijon_hr.default_notice_period',
    )
    srijon_default_probation_months = fields.Integer(
        string='Default Probation Period (Months)',
        default=3,
        config_parameter='srijon_hr.default_probation_months',
    )
    srijon_birthday_mandatory = fields.Boolean(
        string='Birthday Mandatory',
        default=False,
        config_parameter='srijon_hr.birthday_mandatory',
    )

    # 3. Attendance & Shift
    srijon_default_daily_ot_limit = fields.Float(
        string='Default Daily OT Limit (Hours)',
        default=2.0,
        config_parameter='srijon_hr.default_daily_ot_limit',
    )
    srijon_default_ot_rounding = fields.Integer(
        string='Default OT Rounding Step (Minutes)',
        default=30,
        config_parameter='srijon_hr.default_ot_rounding',
    )

    srijon_duplicate_punch_minutes = fields.Integer(
        string='Ignore Repeated Punch Within (Minutes)',
        default=1,
        config_parameter='srijon_hr.duplicate_punch_minutes',
    )

    # 4. Payroll, BD & Garments
    srijon_default_structure_id = fields.Many2one(
        'srijon.salary.structure',
        string='Default Salary Structure',
        config_parameter='srijon_hr.default_structure_id',
    )
    srijon_default_payroll_journal_id = fields.Many2one(
        'account.journal',
        string='Default Payroll Journal',
        domain="[('type', '=', 'general')]",
        config_parameter='srijon_hr.default_payroll_journal_id',
    )
    srijon_ot_basis_hours = fields.Float(
        string='OT Calculation Basis (Hours)',
        default=208.0,
        config_parameter='srijon_hr.ot_basis_hours',
    )
    srijon_absent_basis_days = fields.Integer(
        string='Absent Deduction Basis (Days)',
        default=30,
        config_parameter='srijon_hr.absent_basis_days',
    )
    srijon_attendance_bonus_amount = fields.Float(
        string='Attendance Bonus Amount (BDT)',
        default=450.0,
        config_parameter='srijon_hr.attendance_bonus_amount',
    )
    srijon_night_bill_rate = fields.Float(
        string='Night Bill Rate / Night (BDT)',
        default=50.0,
        config_parameter='srijon_hr.night_bill_rate',
    )
    srijon_tiffin_bill_rate = fields.Float(
        string='Tiffin Bill Rate / Day (BDT)',
        default=30.0,
        config_parameter='srijon_hr.tiffin_bill_rate',
    )
    srijon_revenue_stamp_enabled = fields.Boolean(
        string='Enable Revenue Stamp Deduction',
        default=True,
        config_parameter='srijon_hr.revenue_stamp_enabled',
    )
    srijon_absent_on_gross = fields.Boolean(
        string='Deduct Absence from Gross',
        default=False,
        config_parameter='srijon_hr.absent_on_gross',
    )
    srijon_require_attendance_lock = fields.Boolean(
        string='Payroll Requires Locked Attendance',
        default=True,
        config_parameter='srijon_hr.require_attendance_lock',
    )
    srijon_payroll_accounting = fields.Boolean(
        string='Post Payroll to Accounting',
        default=True,
        config_parameter='srijon_hr.payroll_accounting',
    )
    srijon_net_variation_percent = fields.Float(
        string='Flag Net Pay Change Above (%)',
        default=20.0,
        config_parameter='srijon_hr.net_variation_percent',
    )
