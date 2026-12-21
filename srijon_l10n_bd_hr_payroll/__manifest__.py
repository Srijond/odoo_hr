{
    'name': 'Srijon Bangladesh Payroll Localization',
    'version': '20.0.1.0.0',
    'category': 'Human Resources/Payroll',
    'summary': 'Bangladesh payroll policies: revenue stamp slabs, Bangla payslip, and wage register reports',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_hr_payroll', 'srijon_l10n_bd_hr'],
    'data': [
        'security/ir.access.csv',
        'data/srijon_revenue_stamp_data.xml',
        'views/srijon_revenue_stamp_views.xml',
        'reports/srijon_bd_payroll_reports.xml',
        'reports/payslip_bn_template.xml',
    ],
    'installable': True,
    'application': False,
}
