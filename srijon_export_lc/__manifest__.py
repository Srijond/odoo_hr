{
    'name': 'Export LC Management',
    'version': '20.0.1.3.0',
    'category': 'Supply Chain/Export',
    'summary': 'Master LC, back-to-back limit, export shipment, bank submission, proceeds realization and cash incentive',
    'description': """
Export LC Management
====================
Export side of Import & LC, for Bangladesh garments exporters:

- Sales Contract / Export LC with amendments, linked to Sales Orders
- Back-to-back import LCs against a limit of the Export LC
- Utilization Declaration (UD) with amendment history, consumption per garment, wastage, BTB list and bond balance
- Commercial invoice, packing list, EXP form and B/L per shipment
- Export LC filled from the MT700 file of the bank, for review before saving
- Packing list import (PDF, Excel) with cartons, sizes, country groups and sub-orders
- Document check: LC, EXP, shipping bill, B/L or AWB and packing list compared before submission
- Bank submission, acceptance, maturity and bill purchase (FDBP)
- Proceeds realization: ERQ, BTB fund, charges, short payment, exchange difference, PRC
- Cash incentive claims
- Deemed export (fabric / accessories to local garments) with the same flow
    """,
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['lc_flow', 'sale_stock'],
    'data': [
        'security/export_lc_security.xml',
        'security/ir.access.csv',
        'data/ir_sequence_data.xml',
        'data/export_realization_head_data.xml',
        'data/export_document_template_data.xml',
        'report/export_report_actions.xml',
        'report/export_shipment_templates.xml',
        'report/export_bank_templates.xml',
        'report/export_lc_statement_templates.xml',
        'report/export_utilization_declaration_templates.xml',
        'wizard/export_lc_import_views.xml',
        'wizard/export_packing_import_views.xml',
        'views/shipment_document_check_template.xml',
        'views/export_config_views.xml',
        'views/export_lc_amendment_views.xml',
        'views/export_utilization_declaration_views.xml',
        'views/export_cash_incentive_views.xml',
        'views/export_proceeds_realization_views.xml',
        'views/export_bank_submission_views.xml',
        'views/export_shipment_views.xml',
        'views/export_lc_views.xml',
        'views/export_analysis_views.xml',
        'views/sale_order_views.xml',
        'views/res_partner_views.xml',
        'views/lc_application_views.xml',
        'views/stock_picking_views.xml',
        'views/res_config_settings_views.xml',
        'views/export_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'srijon_export_lc/static/src/list/export_lc_list.js',
            'srijon_export_lc/static/src/list/export_lc_list.scss',
        ],
    },
    'installable': True,
}
