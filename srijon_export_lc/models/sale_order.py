from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    order_type = fields.Selection(
        [('local', 'Local'), ('foreign', 'Foreign (Export)')],
        string='Order Type',
        required=True,
        default='local',
        index=True,
        tracking=True,
    )
    export_lc_id = fields.Many2one(
        'export.lc', string='Export LC / Sales Contract', copy=False, index='btree_not_null', tracking=True,
        domain="[('state', 'in', ('draft', 'opened')), ('company_id', '=', company_id),"
               " ('currency_id', '=', currency_id), ('partner_id', 'parent_of', partner_id)]",
    )

    buyer_style_number = fields.Char(string='Buyer Style No.')
    buyer_collection = fields.Char(string='Buyer Collection / Season')
    total_qty = fields.Float(
        string='Total Quantity',
        compute='_compute_total_qty',
        digits='Product Unit',
    )

    @api.depends('order_line.product_uom_qty', 'order_line.display_type')
    def _compute_total_qty(self):
        for order in self:
            order.total_qty = sum(
                line.product_uom_qty for line in order.order_line if not line.display_type
            )

    @api.onchange('export_lc_id')
    def _onchange_export_lc_id_set_type(self):
        if self.export_lc_id:
            self.order_type = 'foreign'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('export_lc_id'):
                vals['order_type'] = 'foreign'
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('export_lc_id') and 'order_type' not in vals:
            vals = dict(vals, order_type='foreign')
        return super().write(vals)

    @api.constrains('export_lc_id', 'currency_id', 'company_id')
    def _check_export_lc(self):
        for order in self.filtered('export_lc_id'):
            lc = order.export_lc_id
            if (lc.currency_id, lc.company_id) != (order.currency_id, order.company_id):
                raise ValidationError(_('%(order)s and %(lc)s must have the same company and currency.',
                                        order=order.name, lc=lc.display_name))

    def action_create_export_lc(self):
        """Create one Export LC for the selected orders of a buyer."""
        orders = self.filtered(lambda order: not order.export_lc_id and order.state != 'cancel')
        if not orders:
            raise UserError(_('These orders already have an Export LC.'))
        if len(orders.partner_id.commercial_partner_id) > 1 or len(orders.currency_id) > 1 or len(orders.company_id) > 1:
            raise UserError(_('Select orders of one buyer, one currency and one company.'))
        lc_type = self.env['lc.type'].search([], limit=1)
        if not lc_type:
            raise UserError(_('Create an LC Type first (Configuration > LC Types).'))
        company = orders.company_id
        partner = orders.partner_id.commercial_partner_id
        export_lc = self.env['export.lc'].create({
            'partner_id': partner.id,
            'export_type': 'deemed' if partner.country_id and partner.country_id == company.country_id else 'direct',
            'company_id': company.id,
            'currency_id': orders.currency_id.id,
            'lc_type_id': lc_type.id,
            'lc_amount': sum(orders.mapped('amount_total')),
            'btb_limit_percent': company.export_btb_limit_percent,
            'incoterm_id': orders[:1].incoterm.id,
        })
        orders.write({'export_lc_id': export_lc.id, 'order_type': 'foreign'})
        return export_lc._get_records_action(name=_('Export LC'))
