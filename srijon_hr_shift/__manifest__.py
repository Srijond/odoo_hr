{
    'name': 'Srijon HR Shift & Roster',
    'version': '20.0.2.0.0',
    'category': 'Human Resources/Attendances',
    'summary': 'Shifts (including overnight night shifts), grace/late/OT rules, and employee rosters',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_hr_base', 'hr_attendance'],
    'data': [
        'security/ir.access.csv',
        'data/srijon_hr_shift_data.xml',
        'views/srijon_hr_shift_views.xml',
        'views/srijon_hr_roster_views.xml',
        'views/hr_employee_views.xml',
        'wizards/srijon_hr_roster_wizard_views.xml',
    ],
    'installable': True,
    'application': False,
}
