{
    'name': 'Srijon Employee Upload',
    'version': '20.0.1.0.0',
    'category': 'Human Resources/Employees',
    'summary': 'Upload employees from Excel: checks every row, explains each problem and fixes it on the screen',
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_hr_dashboard'],
    'data': [
        'security/ir.access.csv',
        'views/employee_upload_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'srijon_hr_employee_upload/static/src/**/*',
        ],
    },
    'installable': True,
}
