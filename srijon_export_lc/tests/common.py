from odoo import Command

from odoo.addons.lc_flow.tests.common import ImportLcCommon


class ExportLcCommon(ImportLcCommon):
    """10,000 USD Export LC booked at 120 BDT: 600 red + 400 blue shirts at 10 USD."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        color, size = env['product.attribute'].create([
            {'name': 'Colour', 'value_ids': [Command.create({'name': name}) for name in ('Red', 'Blue')]},
            {'name': 'Size', 'value_ids': [Command.create({'name': 'M'}), Command.create({'name': 'L'})]},
        ])
        cls.style = env['product.template'].create({
            'name': 'Polo Shirt', 'is_storable': True, 'list_price': 10, 'taxes_id': [Command.clear()],
            'attribute_line_ids': [
                Command.create({'attribute_id': color.id, 'value_ids': [Command.set(color.value_ids.ids)]}),
                Command.create({'attribute_id': size.id, 'value_ids': [Command.set(size.value_ids.ids)]}),
            ],
        })
        cls.red, cls.blue = cls.style.product_variant_ids[0], cls.style.product_variant_ids[2]
        location = env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1).lot_stock_id
        for product in cls.red | cls.blue:
            env['stock.quant']._update_available_quantity(product, location, 1000)
        cls.buyer = env['res.partner'].create({'name': 'H&M', 'country_id': env.ref('base.se').id})
        cls.our_bank = env['res.partner'].create({'name': 'City Bank'})
        cls.head = {
            name: env.ref(f'srijon_export_lc.head_{name}')
            for name in ('bill_purchase', 'btb_fund', 'erq', 'bank_charge', 'short_realization', 'bdt_account')
        }

    def _create_order(self, partner=None):
        order = self.env['sale.order'].create({
            'partner_id': (partner or self.buyer).id,
            'currency_id': self.usd.id,
            'client_order_ref': 'PO-77',
            'order_line': [
                Command.create({'product_id': product.id, 'product_uom_qty': qty, 'price_unit': 10, 'tax_ids': [Command.clear()]})
                for product, qty in ((self.red, 600), (self.blue, 400))
            ],
        })
        order.action_confirm()
        return order

    def _create_export_lc(self, order=None, **vals):
        order = order or self._create_order()
        lc = self.env['export.lc'].browse(order.action_create_export_lc()['res_id'])
        lc.write({
            'lc_number': f'ELC-{order[:1].id}', 'issue_date': '2026-02-01', 'latest_shipment_date': '2026-04-30',
            'expiry_date': '2026-05-31', 'lien_bank_id': self.our_bank.id, **vals,
        })
        lc.action_activate()
        return lc

    def _create_shipment(self, lc, quantities=None, date='2026-03-10'):
        shipment = self.env['export.shipment'].browse(lc.action_create_shipment()['res_id'])
        for line, qty in zip(shipment.line_ids, quantities or ()):
            line.product_qty = qty
        shipment.write({'exp_number': f'EXP-{shipment.id}', 'bl_awb_number': 'BL9', 'shipment_date': date})
        return shipment

    def _ship(self, lc, quantities=None, date='2026-03-10'):
        shipment = self._create_shipment(lc, quantities, date)
        shipment.action_confirm()
        shipment.action_mark_shipped()
        return shipment

    def _submit(self, shipments):
        shipments.document_ids.is_ready = True
        submission = self.env['export.bank.submission'].browse(shipments.action_submit_to_bank()['res_id'])
        submission.write({'submission_date': '2026-03-20', 'bank_reference': f'FDBC-{submission.id}'})
        submission.action_submit()
        return submission

    def _realize(self, submission, amounts, rate=122, date='2026-04-20'):
        """amounts: {head name: USD}"""
        realization = self.env['export.proceeds.realization'].create({
            'submission_id': submission.id,
            'realization_date': date,
            'exchange_rate': rate,
            'amount_currency': sum(amounts.values()),
            'line_ids': [
                Command.create({'head_id': self.head[name].id, 'amount_currency': amount})
                for name, amount in amounts.items()
            ],
        })
        realization.action_post()
        return realization

    def _open_btb(self, export_lc, amount):
        _pi, import_lc = self._create_import_lc(qty=amount / 10, export_lc_id=export_lc.id)
        return import_lc

    def _create_import_lc(self, **kwargs):
        return super()._create_lc(**kwargs)

    def _head_balance(self, name):
        return self._balance(self.head[name].with_company(self.company).account_id)

    def _amend(self, lc, amendment_type, **vals):
        amendment = self.env['export.lc.amendment'].create({
            'lc_id': lc.id, 'amendment_type': amendment_type, 'reason': 'Buyer request', **vals,
        })
        amendment.action_approve()
        amendment.action_apply()
        return amendment
