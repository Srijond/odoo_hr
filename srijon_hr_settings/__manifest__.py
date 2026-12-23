{
    'name': 'Srijon HR & Payroll Settings',
    'version': '20.0.2.0.0',
    'category': 'Human Resources',
    'summary': 'Centralized settings page for Srijon UI, HR, Attendance, Shift/OT, Payroll, BD & Garments policies',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': [
        'base_setup',
        'srijon_hr_base',
        'srijon_hr_attendance_day',
        'srijon_hr_payroll',
        'srijon_hr_dashboard',
        'srijon_ui_theme',
    ],
    'data': [
        'security/ir.access.csv',
        'wizards/srijon_factory_setup_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'installable': True,
    'application': False,
}
