from odoo import Command
from odoo.tests.common import TransactionCase


class ImportLcCommon(TransactionCase):
    """10,000 USD import LC at 120 BDT, with helpers for every step of the flow."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.bdt, cls.usd = env.ref('base.BDT'), env.ref('base.USD')
        (cls.bdt | cls.usd).active = True
        cls.company = env.company
        cls.company.currency_id = cls.bdt
        env['res.currency.rate'].search([]).unlink()
        cls._set_usd_rate('2026-01-01', 120)
        env['res.config.settings'].create({}).action_auto_setup_lc_accounts()
        cls.bank_journal = env['account.journal'].search(
            [('type', '=', 'bank'), ('company_id', '=', cls.company.id)], limit=1
        )
        stock_account = env['account.account'].create({
            'name': 'Fabric Stock', 'code': '119901', 'account_type': 'asset_current',
        })
        category = env['product.category'].create({
            'name': 'Fabric',
            'property_cost_method': 'average',
            'property_valuation': 'real_time',
            'property_stock_valuation_account_id': stock_account.id,
        })
        cls.fabric = env['product.product'].create({
            'name': 'Fabric', 'is_storable': True, 'categ_id': category.id, 'purchase_ok': True,
        })
        cls.freight, cls.cnf, cls.duty = env['product.product'].create([
            {
                'name': name, 'type': 'service', 'landed_cost_ok': True,
                'split_method_landed_cost': 'by_quantity', 'purchase_ok': True,
            }
            for name in ('Sea Freight', 'C&F Commission', 'Customs Duty')
        ])
        cls.supplier, cls.agent = env['res.partner'].create([{'name': 'Shanghai Tex'}, {'name': 'C&F Agent'}])

    @classmethod
    def _set_usd_rate(cls, date, rate):
        cls.env['res.currency.rate'].create({
            'name': date, 'currency_id': cls.usd.id, 'company_id': cls.company.id, 'inverse_company_rate': rate,
        })

    def _create_lc(self, qty=1000, price=10, po_first=True, **lc_vals):
        pi = self.env['lc.proforma.invoice'].create({
            'pi_number': 'PI-1',
            'partner_id': self.supplier.id,
            'currency_id': self.usd.id,
            'pi_date': '2026-02-01',
            'line_ids': [Command.create({
                'product_id': self.fabric.id, 'uom_id': self.fabric.uom_id.id, 'product_qty': qty, 'price_unit': price,
            })],
        })
        pi.action_confirm()
        if po_first:
            pi.action_create_purchase_order()
        lc = self.env['lc.application'].browse(pi.action_create_lc()['res_id'])
        lc.write({
            'lc_number': f'LC-{pi.id}',
            'application_date': '2026-02-05',
            'issue_date': '2026-02-10',
            'latest_shipment_date': '2026-04-30',
            'expiry_date': '2026-05-20',
            'bank_journal_id': self.bank_journal.id,
            **lc_vals,
        })
        lc.action_submit()
        lc.action_open()
        return pi, lc

    def _create_shipment(self, lc, qty=None, date='2026-03-10'):
        shipment = self.env['lc.shipment'].browse(lc.action_create_shipment()['res_id'])
        shipment.write({'shipment_date': date, 'bl_awb_number': 'BL1'})
        if qty:
            self._set_line(shipment, product_qty=qty)
        shipment.action_book()
        shipment.action_mark_in_transit()
        shipment.action_mark_arrived()
        return shipment

    def _set_line(self, shipment, **vals):
        shipment.write({'line_ids': [Command.update(shipment.line_ids.id, vals)]})

    def _receive(self, order, qty, shipment=None):
        if order.state in ('draft', 'sent'):
            order.button_confirm()
        picking = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        if shipment:
            picking.lc_shipment_id = shipment
        picking.move_ids.write({'quantity': qty, 'picked': True})
        action = picking.button_validate()
        if isinstance(action, dict) and action.get('res_model'):
            self.env[action['res_model']].with_context(**action['context']).create({}).process()
        return picking

    def _create_bill(self, shipment, partner, cost_type, product, qty, price, currency=None):
        line = {'product_id': product.id, 'quantity': qty, 'price_unit': price, 'tax_ids': [Command.clear()]}
        if product.landed_cost_ok:
            line.update(account_id=self.company.lc_clearing_account_id.id, is_landed_costs_line=True)
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': partner.id,
            'invoice_date': '2026-03-20',
            'currency_id': (currency or self.bdt).id,
            'lc_shipment_id': shipment.id,
            'import_cost_type': cost_type,
            'invoice_line_ids': [Command.create(line)],
        })
        bill.action_post()
        return bill

    def _create_supplier_bill(self, shipment, qty=1000):
        return self._create_bill(shipment, self.supplier, 'supplier', self.fabric, qty, 10, self.usd)

    def _clear_customs(self, shipment, **vals):
        clearance = self.env['lc.customs.clearance'].create({
            'shipment_id': shipment.id,
            'cnf_agent_id': self.agent.id,
            'be_number': 'BE1',
            'be_date': '2026-03-22',
            'bank_journal_id': self.bank_journal.id,
            'duty_payment_ref': 'CH1',
            'duty_payment_date': '2026-03-23',
            'duty_line_ids': [
                Command.create({'duty_type': duty_type, 'name': duty_type, 'amount': amount, 'is_recoverable': recoverable})
                for duty_type, amount, recoverable in (('cd', 60000, False), ('vat', 180000, True), ('ait', 60000, True))
            ],
            **vals,
        })
        clearance.action_submit_be()
        clearance.action_mark_assessed()
        clearance.action_mark_duty_paid()
        clearance.action_release()
        return clearance

    def _land_cost(self, shipment):
        cost = self.env['stock.landed.cost'].browse(shipment.action_create_landed_cost()['res_id'])
        cost.account_journal_id = self.company.lc_default_journal_id
        cost.button_validate()
        return cost

    def _import_full_lc(self):
        """PI to supplier bill: 1,200,000 goods + 24,000 freight + 12,000 C&F + 60,000 duty."""
        _pi, lc = self._create_lc(margin_percent=10, actual_margin_paid=120000, bank_charges_amount=5000)
        lc.action_post_margin_charges()
        shipment = self._create_shipment(lc)
        self._clear_customs(shipment).action_post_vat_ait_entry()
        self._receive(lc.purchase_order_ids, 1000, shipment)
        shipment.action_mark_received()
        bill = self._create_supplier_bill(shipment)
        self._create_bill(shipment, self.agent, 'freight', self.freight, 1, 24000)
        self._create_bill(shipment, self.agent, 'cnf', self.cnf, 1, 12000)
        return lc, shipment, bill

    def _settle(self, lc, **vals):
        wizard = self.env['lc.settlement.wizard'].with_context(
            **lc.action_open_settlement_wizard()['context']
        ).create({'settlement_date': '2026-06-10', 'settlement_rate': 122, **vals})
        wizard.action_confirm()
        return wizard

    def _balance(self, account, partner=None):
        domain = [('account_id', '=', account.id), ('parent_state', '=', 'posted')]
        if partner:
            domain.append(('partner_id', '=', partner.id))
        return sum(self.env['account.move.line'].search(domain).mapped('balance'))
