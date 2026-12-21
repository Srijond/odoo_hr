{
    'name': 'Srijon HR Garments',
    'version': '20.0.1.0.0',
    'category': 'Human Resources/Garments',
    'summary': 'RMG/Garments HR: Unit/Floor/Section/Line hierarchy, Grades 1-7, eligibility flags, OT limit, Appointment Letter & ID Card',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_l10n_bd_hr'],
    'data': [
        'data/srijon_hr_grade_garments_data.xml',
        'views/hr_department_views.xml',
        'views/hr_employee_views.xml',
        'reports/srijon_garments_reports.xml',
        'reports/appointment_letter_template.xml',
        'reports/id_card_template.xml',
    ],
    'installable': True,
    'application': False,
}
