{
    'name': 'Srijon Bangladesh HR Localization',
    'version': '20.0.2.0.0',
    'category': 'Human Resources/Localization',
    'summary': 'Bangladesh HR fields (NID, Bangla name, religion, parents), MFS providers, and BD leave types (CL/SL/EL/ML/LWP)',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_hr_attendance_day'],
    'data': [
        'data/srijon_hr_mfs_data.xml',
        'data/hr_work_entry_type_bd_data.xml',
        'views/hr_employee_views.xml',
    ],
    'post_init_hook': '_post_init_hook',
    'installable': True,
    'application': False,
}
