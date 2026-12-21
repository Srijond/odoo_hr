{
    'name': 'Srijon HR Dashboard',
    'version': '20.0.1.0.0',
    'category': 'Human Resources',
    'summary': 'Modern executive HR, Attendance & Payroll dashboard set as home page',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': [
        'srijon_hr_base',
        'srijon_hr_garments',
        'srijon_hr_shift',
        'srijon_hr_attendance_device',
        'srijon_hr_attendance_day',
        'srijon_hr_payroll',
        'srijon_l10n_bd_hr_payroll',
        'srijon_hr_garments_payroll',
        'hr_holidays',
    ],
    'data': [
        'security/ir.access.csv',
        'views/srijon_hr_dashboard_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'srijon_hr_dashboard/static/src/scss/hr_dashboard.scss',
            'srijon_hr_dashboard/static/src/js/hr_dashboard.js',
            'srijon_hr_dashboard/static/src/xml/hr_dashboard.xml',
        ],
    },
    'installable': True,
    'application': True,
}
