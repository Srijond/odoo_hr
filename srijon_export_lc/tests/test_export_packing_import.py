import io

import openpyxl

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools.binary import BinaryBytes

from .common import ExportLcCommon

HEADER = ['Carton', 'Country Group', 'Color', 'GSP', 'Sub-Order', 'S', 'M', 'L', 'Total']
ROWS = [
    ['PACKING LIST'],
    ['Order', 'COL-9001'],
    HEADER,
    ['1-3', 'DE,AT', '40010', '016', 'SUB-1', 10, 20, 10, 40],  # per carton
    ['4', 'DE,AT', '40010', '016', 'SUB-1', 10, 20, 10, 40],
    ['5', 'CH,NO', '40010', '066', 'SUB-2', 5, None, None, 5],  # mixed carton
    [None, 'CH,NO', '40010', '082', 'SUB-2', None, 5, 5, 10],
    ['Total', None, None, None, None, 45, 85, 45, 175],
    ['Country Group', 'Color', 'S', 'M', 'L', 'Total'],  # summary, must not be counted again
    ['DE,AT', '40010', 40, 80, 40, 160],
    ['Entire Weight Gross', None, '57.55 kg'],
    ['Entire Weight Net', None, '50.03 kg'],
    ['Size', '60x40x30'],
]


@tagged('post_install', '-at_install', 'export_lc')
class TestExportPackingImport(ExportLcCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        color, size = cls.env['product.attribute'].create([
            {'name': 'Colour', 'value_ids': [Command.create({'name': '40010 Navy'})]},
            {'name': 'Size', 'value_ids': [Command.create({'name': name, 'sequence': index})
                                          for index, name in enumerate(('S', 'M', 'L'))]},
        ])
        cls.pullover = cls.env['product.template'].create({
            'name': 'Pullover', 'is_storable': True, 'taxes_id': [Command.clear()],
            'attribute_line_ids': [
                Command.create({'attribute_id': attribute.id, 'value_ids': [Command.set(attribute.value_ids.ids)]})
                for attribute in (color, size)],
        })

    def _create_pullover_order(self, number='9001', quantities=(45, 85, 45)):
        order = self.env['sale.order'].create({
            'partner_id': self.buyer.id, 'currency_id': self.usd.id, 'client_order_ref': number,
            'buyer_style_number': 'ST-323', 'buyer_collection': '2026100',
            'order_line': [
                Command.create({'product_id': product.id, 'product_uom_qty': quantity, 'price_unit': 5.7,
                                'tax_ids': [Command.clear()]})
                for product, quantity in zip(self.pullover.product_variant_ids, quantities)],
        })
        order.action_confirm()
        return order

    def _make_xlsx(self, rows):
        workbook, stream = openpyxl.Workbook(), io.BytesIO()
        for row in rows:
            workbook.active.append(row)
        workbook.save(stream)
        return BinaryBytes(stream.getvalue())

    def _upload(self, shipment, rows=None):
        action = shipment.action_import_packing_list()
        form = Form(self.env[action['res_model']].with_context(
            **action['context'], default_packing_filename='packing.xlsx'))
        form.packing_file = self._make_xlsx(rows or ROWS)
        return form

    def test_import(self):
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order()))
        form = self._upload(shipment)
        self.assertFalse(form.warning_text)
        self.assertEqual((form.total_cartons, form.total_qty), (5, 175))
        self.assertFalse(form.has_difference)
        form.save().action_apply()
        self.assertRecordValues(shipment, [{
            'total_cartons': 5, 'total_net_weight': 50.03, 'total_gross_weight': 57.55, 'has_country_groups': True}])
        self.assertAlmostEqual(shipment.total_cbm, 0.36)
        lines = shipment.packing_line_ids
        self.assertEqual(len(lines), 6, 'cartons 1 to 4 are one range')
        self.assertEqual((lines[0].carton_from, lines[0].carton_to, lines[0].sub_order_number), (1, 4, 'SUB-1'))
        self.assertEqual(set(lines.filtered(lambda line: line.carton_from == 5).mapped('gsp_code')), {'066', '082'})
        shipment.action_confirm()
        shipment.action_mark_shipped()

    def test_country_groups_and_matrix_in_print(self):
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order()))
        self._upload(shipment).save().action_apply()
        summary = {row['country_group']: (row['quantity'], row['amount']) for row in shipment._get_country_group_summary()}
        self.assertEqual(summary, {'DE,AT': (160, 912.0), 'CH,NO': (15, 85.5)})
        self.assertAlmostEqual(sum(amount for _qty, amount in summary.values()), shipment.amount_total)
        matrix = shipment.packing_line_ids._get_size_matrix()
        self.assertEqual(matrix['sizes'], ['S', 'M', 'L'])
        self.assertEqual(matrix['rows'][0]['quantities'], {'S': 10, 'M': 20, 'L': 10})
        self.assertEqual(sum(row['total_qty'] for row in matrix['rows']), 175)
        self.assertEqual([row['is_first_of_carton'] for row in matrix['rows']], [True, True, False])
        Report = self.env['ir.actions.report']
        invoice, packing_list = (
            Report._render_qweb_html(f'srijon_export_lc.report_{name}', shipment.ids)[0].decode()
            for name in ('commercial_invoice', 'packing_list'))
        for text in ('DE,AT', 'CH,NO', 'ST-323', '2026100'):
            self.assertIn(text, invoice)
        self.assertIn('SUB-2', packing_list)
        shipment.is_invoice_by_country_group = False
        self.assertFalse(shipment._get_country_group_summary())

    def test_rounding_keeps_invoice_value(self):
        order = self._create_pullover_order()
        shipment = self._create_shipment(self._create_export_lc(order))
        shipment.line_ids.price_unit = 5.777
        self._upload(shipment).save().action_apply()
        total = sum(row['amount'] for row in shipment._get_country_group_summary())
        self.assertAlmostEqual(total, shipment.amount_total, places=2)

    def test_short_packing_updates_invoice(self):
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order(quantities=(50, 85, 45))))
        form = self._upload(shipment)
        self.assertTrue(form.has_difference)
        form.is_update_invoice_qty = True
        form.save().action_apply()
        self.assertEqual(shipment.line_ids.mapped('product_qty'), [45, 85, 45])

    def test_difference_is_not_hidden(self):
        """Without the tick the invoice stays, and shipping is refused until both agree."""
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order(quantities=(50, 85, 45))))
        self._upload(shipment).save().action_apply()
        self.assertEqual(shipment.line_ids[0].product_qty, 50)
        shipment.action_confirm()
        with self.assertRaises(UserError):
            shipment.action_mark_shipped()

    def test_two_orders_start_at_carton_one(self):
        orders = self._create_pullover_order() | self._create_pullover_order('9002')
        shipment = self._create_shipment(self._create_export_lc(orders))
        for order in orders:
            form = self._upload(shipment)
            self.assertEqual(form.order_id, orders[0], 'found by the PO number in the file')
            form.order_id = order
            form.save().action_apply()
        self.assertEqual((shipment.total_cartons, len(shipment.packing_line_ids)), (10, 12))
        form = self._upload(shipment)
        form.order_id = orders[0]
        form.save().action_apply()
        self.assertEqual(shipment.total_cartons, 10, 'a second import replaces only its own order')

    def test_wrong_rows_are_reported(self):
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order()))
        rows = [list(row) for row in ROWS]
        rows[4][8] = 41
        self.assertIn('Carton 4', self._upload(shipment, rows).warning_text)
        rows[4][8], rows[7][8] = 40, 176
        self.assertIn('176', self._upload(shipment, rows).warning_text)
        form = self._upload(shipment, [['PACKING LIST'], ['nothing here']])
        self.assertFalse(form.is_read)
        self.assertIn('No carton table', form.warning_text)

    def test_export_user_can_import(self):
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order()))
        user = new_test_user(self.env, 'export_packer', groups='srijon_export_lc.group_export_user')
        self._upload(shipment.with_user(user)).save().action_apply()
        self.assertEqual(shipment.total_cartons, 5)
        self.assertTrue(shipment.with_user(user)._get_country_group_summary())

    def test_range_totals(self):
        """A range row may show the pieces of all its cartons; the grand total tells which one it is."""
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order()))
        rows = [list(row) for row in ROWS]
        rows[3] = ['1-3', 'DE,AT', '40010', '016', 'SUB-1', 30, 60, 30, 120]
        form = self._upload(shipment, rows)
        self.assertFalse(form.warning_text)
        self.assertEqual(form.total_qty, 175)
        form.save().action_apply()
        self.assertEqual(shipment.packing_line_ids[0].qty_per_carton, 10)
        rows = [row for row in ROWS if row[0] != 'Total']
        self.assertIn('per carton', self._upload(shipment, rows).warning_text)

    def test_unknown_size_must_be_matched(self):
        shipment = self._create_shipment(self._create_export_lc(self._create_pullover_order()))
        rows = [list(row) for row in ROWS]
        rows[2] = ['XL' if label == 'L' else label for label in HEADER]
        form = self._upload(shipment, rows)
        with self.assertRaisesRegex(UserError, 'XL'):
            form.save().action_apply()
