from odoo import api, fields, models


class SrijonRevenueStampSlab(models.Model):
    _name = 'srijon.revenue.stamp.slab'
    _description = 'Revenue Stamp Deduction Slab'
    _order = 'start_from, id'

    start_from = fields.Float(string='From Amount', required=True)
    end_to = fields.Float(string='To Amount (0 = No Limit)', default=0.0)
    deduction_amount = fields.Float(string='Stamp Deduction', required=True, default=10.0)
    active = fields.Boolean(default=True)

    @api.model
    def get_stamp_amount(self, net_amount):
        if not self.env['ir.config_parameter'].sudo().get_bool('srijon_hr.revenue_stamp_enabled', True):
            return 0.0
        for slab in self.search([('active', '=', True)]):
            upper_ok = (slab.end_to == 0.0) or (net_amount <= slab.end_to)
            if net_amount >= slab.start_from and upper_ok:
                return slab.deduction_amount
        return 0.0
