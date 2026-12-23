from odoo import fields, models


class HrWorkEntryType(models.Model):
    _inherit = 'hr.work.entry.type'

    srijon_entitlement = fields.Selection(
        [
            ('yearly', 'Fixed days per calendar year'),
            ('present', 'Earned from days actually present'),
        ],
        string='Automatic Entitlement',
        help='Allocations of this type are created and kept up to date automatically every night.',
    )
    srijon_annual_days = fields.Float(string='Days per Year')
    srijon_prorate_joiners = fields.Boolean(string='Prorate in Joining Year', default=True)
    srijon_present_ratio = fields.Float(
        string='Present Days per Leave Day',
        help='E.g. 18: one day of leave for every 18 days present on the job card.',
    )
    srijon_min_service_months = fields.Integer(string='Minimum Service (Months)')
    srijon_max_balance = fields.Float(string='Maximum Balance (Days)', help='0: no limit.')
    srijon_max_request_days = fields.Integer(string='Maximum Days per Request', help='Calendar days. 0: no limit.')
    srijon_max_requests = fields.Integer(string='Maximum Number of Requests', help='In the whole service. 0: no limit.')
    srijon_include_off_days = fields.Boolean(
        string='Counts Weekly Off and Holidays',
        help='Weekly off days and holidays inside the leave are shown as leave on the job card.',
    )
