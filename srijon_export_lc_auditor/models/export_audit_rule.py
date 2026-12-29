from odoo import fields, models


class ExportAuditRule(models.Model):
    """Expert-owned Rubric & Failure Mode definition for Export LC / PI auditing."""

    _name = 'export.audit.rule'
    _description = 'Export LC Audit Rule (Rubric & Failure Mode)'
    _order = 'sequence, code'

    sequence = fields.Integer(default=10)
    code = fields.Char(string='Rule ID', required=True, index=True, copy=False)
    name = fields.Char(string='Title', required=True)
    active = fields.Boolean(default=True)
    stage = fields.Selection(
        [
            ('lc_vs_pi', 'LC vs PI (Pre-Acceptance)'),
            ('pre_shipment', 'Pre-Shipment (Before Bank)'),
            ('both', 'Both Stages'),
        ],
        required=True,
        default='lc_vs_pi',
    )
    category = fields.Selection(
        [
            ('party', 'Party & Bank Names'),
            ('amount_tolerance', 'Amount & Tolerance'),
            ('dates', 'Dates & Buffer'),
            ('clauses_46a_47a', '46A / 47A Clauses'),
            ('transport', 'Transport (B/L or AWB)'),
            ('customs_ud', 'Customs, REX & UD'),
            ('banking', 'Banking & Charges'),
        ],
        required=True,
        default='clauses_46a_47a',
    )
    check_engine = fields.Selection(
        [
            ('python', 'Deterministic Python Check'),
            ('llm_judge', 'Gemini AI Judge'),
        ],
        string='Engine',
        required=True,
        default='llm_judge',
    )
    mt700_tags = fields.Char(
        string='MT700 Tags',
        help='Comma-separated SWIFT MT700 tags inspected by this rule (e.g. 46A, 47A, 43P).',
    )
    severity = fields.Selection(
        [
            ('critical', 'CRITICAL'),
            ('high', 'HIGH'),
            ('warning', 'WARNING'),
        ],
        required=True,
        default='high',
    )
    rubric = fields.Text(
        string='Rubric (What Good Looks Like)',
        required=True,
    )
    failure_mode = fields.Text(
        string='Failure Mode (Common Traps)',
        required=True,
    )
    expert_note = fields.Text(
        string='Expert Note / Advice',
        help='Why this discrepancy matters at the bank and how to resolve it.',
    )
    pass_example = fields.Text(string='Pass Example (Label)')
    fail_example = fields.Text(string='Fail Example (Label)')

    _code_uniq = models.Constraint(
        'unique(code)',
        'Each Audit Rule must have a unique Rule ID.',
    )

    def _to_prompt_dict(self):
        self.ensure_one()
        return {
            'rule_id': self.code,
            'name': self.name,
            'category': self.category,
            'mt700_tags': [t.strip() for t in (self.mt700_tags or '').split(',') if t.strip()],
            'severity': self.severity.upper(),
            'rubric': self.rubric,
            'failure_mode': self.failure_mode,
            'expert_note': self.expert_note or '',
            'labels': {
                'pass_example': self.pass_example or '',
                'fail_example': self.fail_example or '',
            },
        }
