{
    'name': 'Srijon Attendance Device & Punches',
    'version': '20.0.1.0.0',
    'category': 'Human Resources/Attendances',
    'summary': 'Biometric punch devices, raw punch log with duplicate protection, CSV import, and matching to hr.attendance',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_hr_shift', 'hr_attendance'],
    'data': [
        'security/ir.access.csv',
        'views/srijon_attendance_device_views.xml',
        'views/srijon_attendance_punch_views.xml',
        'wizards/srijon_attendance_punch_import_views.xml',
    ],
    'installable': True,
    'application': False,
}
