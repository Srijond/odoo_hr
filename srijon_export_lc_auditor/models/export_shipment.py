from odoo import api, fields, models


class ExportShipment(models.Model):
    _inherit = 'export.shipment'

    audit_run_ids = fields.One2many('export.audit.run', 'shipment_id', string='AI Audit Runs')
    audit_run_count = fields.Integer(compute='_compute_audit_run_count')

    @api.depends('audit_run_ids')
    def _compute_audit_run_count(self):
        for shipment in self:
            shipment.audit_run_count = len(shipment.audit_run_ids)

    def action_run_ai_audit(self):
        self.ensure_one()
        run = self.env['export.audit.run'].create({
            'export_lc_id': self.export_lc_id.id,
            'shipment_id': self.id,
            'stage': 'pre_shipment',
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
            'name': 'AI Clause Audits',
            'res_model': 'export.audit.run',
            'view_mode': 'list,form',
            'domain': [('shipment_id', '=', self.id)],
            'context': {
                'default_shipment_id': self.id,
                'default_export_lc_id': self.export_lc_id.id,
                'default_stage': 'pre_shipment',
            },
        }
