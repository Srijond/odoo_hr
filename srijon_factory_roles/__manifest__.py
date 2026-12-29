{
    'name': 'Factory Roles',
    'version': '20.0.1.1.0',
    'category': 'Human Resources',
    'summary': 'One job role per user: Merchandiser, Commercial, Accounts, Store, Payroll, Auditor',
    'description': """
Factory Roles
=============
Gives every user the rights of their job with one choice on the user form.

A role is a normal Odoo group that includes the groups of the job, so there is no second permission
system to maintain. In Settings > Users & Companies:

- Factory Roles: what each role can see, create, edit, delete and decide, and which menus it does not need
- User Access: what one user can really do, and rights left over outside the role
- Role History: who changed what, and when
    """,
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_export_lc', 'srijon_hr_dashboard'],
    'data': [
        'security/viewer_groups.xml',
        'security/factory_roles.xml',
        'security/ir.access.csv',
        'data/factory.document.csv',
        'data/factory.decision.csv',
        'views/factory_role_views.xml',
        'views/res_users_views.xml',
        'views/factory_role_log_views.xml',
        'views/lc_shipment_views.xml',
        'views/viewer_menus.xml',
    ],
    'installable': True,
}
