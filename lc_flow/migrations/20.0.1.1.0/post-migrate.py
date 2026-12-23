from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Link landed cost lines created before 20.0.1.1.0 to their source, so they are not landed a second time."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    costs = env['stock.landed.cost'].search([('lc_shipment_id', '!=', False), ('state', '!=', 'cancel')])
    for shipment, shipment_costs in costs.grouped('lc_shipment_id').items():
        bill_lines = shipment._get_unlanded_bill_lines()
        clearance = shipment._get_active_clearances()[:1]
        for cost_line in shipment_costs.cost_lines.filtered(
            lambda line: not line.vendor_bill_line_id and not line.customs_clearance_id
        ):
            currency = cost_line.currency_id
            source = bill_lines.filtered(
                lambda line: line.product_id == cost_line.product_id
                and currency.compare_amounts(line.balance, cost_line.price_unit) == 0
            )[:1]
            if source:
                cost_line.vendor_bill_line_id = source
                bill_lines -= source
            elif clearance and 'Customs Duty' in (cost_line.name or ''):
                cost_line.customs_clearance_id = clearance
