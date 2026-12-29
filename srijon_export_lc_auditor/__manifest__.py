{
    'name': 'Export LC / PI AI Auditor',
    'version': '20.0.1.0.0',
    'category': 'Supply Chain/Export',
    'summary': 'Gemini-powered Export LC / PI document auditor with expert Rubrics, Failure Modes, traces and critique shadowing feedback',
    'description': """
Export LC / PI AI Auditor
=========================
Vertical AI companion addon for Export LC Management (srijon_export_lc):

- No-code Rubrics & Failure Modes library (export.audit.rule) with pass/fail label examples
- Hybrid audit engine: deterministic Python checks + Google Gemini multimodal LLM Judge
- Audit LC vs Proforma Invoice (MT700 drafts) and Pre-Shipment documents (B/L, EXP, Invoice)
- Evidence traces (tag/page/line quote) for every verdict
- Critique Shadowing feedback loop: Agree / Disagree + written expert note
- Export reviewed feedback as JSONL to build a future fine-tuning dataset
    """,
    'author': 'Srijon HR / Custom',
    'license': 'LGPL-3',
    'depends': ['srijon_export_lc'],
    'data': [
        'security/ir.access.csv',
        'data/ir_sequence_data.xml',
        'data/export_audit_rule_data.xml',
        'views/export_audit_rule_views.xml',
        'views/export_audit_run_views.xml',
        'views/export_lc_views.xml',
        'views/export_shipment_views.xml',
        'views/res_config_settings_views.xml',
        'views/export_audit_menus.xml',
    ],
    'installable': True,
}
