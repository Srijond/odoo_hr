{
    'name': 'Srijon Garments Payroll',
    'version': '20.0.1.0.0',
    'category': 'Human Resources/Payroll',
    'summary': 'Garments payroll rules: gross breakdown, OT 2x, attendance bonus, night/tiffin/shift allowance configs, and salary sheet report',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_l10n_bd_hr_payroll', 'srijon_hr_garments'],
    'data': [
        'security/ir.access.csv',
        'data/srijon_garments_allowance_data.xml',
        'data/srijon_garments_structure_data.xml',
        'views/srijon_garments_allowance_views.xml',
        'reports/srijon_garments_payroll_reports.xml',
        'reports/salary_sheet_template.xml',
    ],
    'installable': True,
    'application': False,
}
