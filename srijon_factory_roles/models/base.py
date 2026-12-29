from odoo import api, models

# Stock users may open the order of a receipt or delivery, so its amounts are hidden as well.
PRICED_MODELS = {
    'product.template', 'product.product', 'stock.quant', 'stock.move', 'stock.move.line', 'stock.lot',
    'purchase.order', 'purchase.order.line', 'sale.order', 'sale.order.line',
}
PRICE_FIELDS = {
    'list_price', 'lst_price', 'standard_price', 'price_unit', 'base_unit_price', 'tax_string',
    'avg_cost', 'total_value', 'value', 'seller_ids', 'variant_seller_ids',
    'price_subtotal', 'price_total', 'price_tax', 'discount',
    'amount_untaxed', 'amount_tax', 'amount_total', 'amount_total_cc', 'tax_totals',
}


class Base(models.AbstractModel):
    """Views show each role only what it can use. The real protection stays in ir.access."""

    _inherit = 'base'

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return key + (self._is_view_read_only(view_type), self._is_price_hidden())

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if self._is_view_read_only(view_type):
            self._remove_workflow_buttons(arch)
        if self._is_price_hidden():
            self._hide_prices(arch)
        return arch, view

    @api.model
    def _is_view_read_only(self, view_type):
        """A read-only user would only get an access error from the workflow buttons."""
        user = self.env.user
        return (
            view_type == 'form'
            and (user.has_group('srijon_factory_roles.group_lc_viewer')
                 or user.has_group('srijon_factory_roles.group_payroll_viewer'))
            and not self.has_access('write')
        )

    @api.model
    def _is_price_hidden(self):
        return self._name in PRICED_MODELS and self.env.user.has_group('srijon_factory_roles.role_store')

    @api.model
    def _remove_workflow_buttons(self, arch):
        for button in arch.xpath('//header//button'):
            button.getparent().remove(button)

    @api.model
    def _hide_prices(self, arch):
        for field in arch.xpath('//field'):
            if field.get('name') in PRICE_FIELDS:
                field.set('invisible', '1')
                field.set('column_invisible', '1')
        for label in arch.xpath('//label'):
            if label.get('for') in PRICE_FIELDS:
                label.set('invisible', '1')
