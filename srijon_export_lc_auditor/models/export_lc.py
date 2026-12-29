from odoo import api, fields, models


class ExportLc(models.Model):
    _inherit = 'export.lc'

    audit_run_ids = fields.One2many('export.audit.run', 'export_lc_id', string='AI Audit Runs')
    audit_run_count = fields.Integer(compute='_compute_audit_run_count')

    @api.depends('audit_run_ids')
    def _compute_audit_run_count(self):
        for lc in self:
            lc.audit_run_count = len(lc.audit_run_ids)

    def action_run_ai_audit(self):
        self.ensure_one()
        run = self.env['export.audit.run'].create({
            'export_lc_id': self.id,
            'stage': 'lc_vs_pi',
            'company_id': self.company_id.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'export.audit.run',
            'res_id': run.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_view_audit_runs(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'AI Audit Runs',
            'res_model': 'export.audit.run',
            'view_mode': 'list,form',
            'domain': [('export_lc_id', '=', self.id)],
            'context': {'default_export_lc_id': self.id, 'default_stage': 'lc_vs_pi'},
        }
