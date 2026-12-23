from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged

from .common import ExportLcCommon


@tagged('post_install', '-at_install', 'export_lc')
class TestExportUtilizationDeclaration(ExportLcCommon):

    def setUp(self):
        super().setUp()
        self.lc = self._create_export_lc()
        self.UD = self.env['export.utilization.declaration']

    def _create_ud(self, garment_quantities=(1000,), consumption=400, **vals):
        return self.UD.create({
            'export_lc_id': self.lc.id, 'ud_number': 'UD-1', 'ud_date': '2026-02-15',
            'latest_shipment_date': '2026-04-30', 'expiry_date': '2026-05-31',
            'garment_ids': [Command.create({
                'description': f'Polo {index}', 'quantity': quantity, 'wastage_percent': 29,
                'product_tmpl_ids': [Command.set(self.style.ids)],
                'consumption_ids': [Command.create({'product_id': self.fabric.id, 'quantity': consumption})],
            }) for index, quantity in enumerate(garment_quantities)],
            **vals,
        })

    def _approve(self, declaration, **vals):
        declaration.write(vals)
        declaration.action_submit()
        declaration.action_approve()
        return declaration

    def _amend_ud(self, declaration):
        return self.UD.browse(declaration.action_create_amendment()['res_id'])

    def _book(self, import_lc):
        shipment = self.env['lc.shipment'].browse(import_lc.action_create_shipment()['res_id'])
        shipment.shipment_date = '2026-03-01'
        shipment.action_book()

    def test_new_ud_starts_from_export_lc(self):
        import_lc = self._open_btb(self.lc, 1000)
        form = Form(self.UD)
        form.export_lc_id = self.lc
        declaration = form.save()
        self.assertEqual(declaration.import_lc_ids, import_lc)
        self.assertEqual(declaration.latest_shipment_date, self.lc.latest_shipment_date)
        self.assertRecordValues(declaration.garment_ids, [
            {'description': 'Polo Shirt', 'quantity': 1000, 'product_tmpl_ids': self.style.ids}])
        self.assertEqual((declaration.garment_qty, declaration.garment_amount), (1000, 10000))

    def test_consumption_and_bond_balance(self):
        import_lc = self._open_btb(self.lc, 3000)
        declaration = self._create_ud(import_lc_ids=[Command.set(import_lc.ids)])
        self.assertAlmostEqual(declaration.garment_ids.consumption_ids.qty_per_garment, 0.4)
        declaration.action_fill_materials()
        self._book(import_lc)
        self._ship(self.lc, quantities=(300, 200))
        self.env.invalidate_all()
        self.assertRecordValues(declaration.garment_ids, [{'exported_qty': 500, 'balance_qty': 500}])
        self.assertRecordValues(declaration.line_ids, [{
            'approved_qty': 400, 'consumption_qty': 400, 'imported_qty': 300, 'balance_qty': 100,
            'used_qty': 200, 'bond_qty': 100}])

    def test_fill_materials_keeps_accessories(self):
        declaration = self._create_ud(garment_quantities=(600, 400))
        zipper = self.fabric.copy({'name': 'Zipper'})
        declaration.line_ids = [
            Command.create({'product_id': zipper.id, 'approved_qty': 5}),
            Command.create({'product_id': self.fabric.id, 'approved_qty': 1}),
        ]
        declaration.action_fill_materials()
        self.assertEqual(declaration.line_ids.mapped('approved_qty'), [5, 800])

    def test_same_product_in_two_garments_counts_once(self):
        declaration = self._create_ud(garment_quantities=(400, 300))
        self._ship(self.lc)
        self.assertRecordValues(declaration.garment_ids, [
            {'exported_qty': 400, 'balance_qty': 0}, {'exported_qty': 600, 'balance_qty': -300}])

    def test_amendment(self):
        declaration = self._create_ud()
        declaration.action_fill_materials()
        self._approve(declaration)
        amendment = self._amend_ud(declaration)
        self.assertEqual(self._amend_ud(declaration), amendment, 'an open amendment is reused')
        self.assertRecordValues(amendment, [{
            'state': 'draft', 'amendment_number': 1, 'ud_number': 'UD-1', 'previous_id': declaration.id,
            'root_id': declaration.id}])
        self.assertFalse(amendment._get_changes())
        amendment.latest_shipment_date = '2026-06-30'
        amendment.garment_ids.consumption_ids.quantity = 420
        amendment.action_fill_materials()
        amendment.garment_ids = [Command.create({'description': 'T-shirt', 'quantity': 50})]
        self.assertEqual(declaration.garment_ids.consumption_ids.quantity, 400, 'the approved version is untouched')
        labels = [change['label'] for change in amendment._get_changes()]
        self.assertEqual(labels[0], 'Latest Shipment Date')
        self.assertIn('Garment: T-shirt', labels)
        self.assertEqual(len([label for label in labels if 'Fabric' in label or self.fabric.name in label]), 2)
        self.assertIn('T-shirt', amendment.change_html)
        amendment.action_submit()
        with self.assertRaisesRegex(UserError, 'Amendment No'):
            amendment.action_approve()
        amendment.write({'amendment_reference': 'AM-001', 'amendment_date': '2026-03-01'})
        amendment.action_approve()
        self.assertEqual((declaration.state, amendment.state), ('superseded', 'approved'))
        second = self._approve(self._amend_ud(amendment), amendment_reference='AM-002', amendment_date='2026-03-05')
        self.assertEqual(second.version_ids, second | amendment | declaration)
        self.assertEqual(declaration.version_ids, second.version_ids)
        second.action_cancel()
        self.assertEqual(amendment.state, 'approved', 'the version before is valid again')

    def test_running_ud_can_start_at_an_amendment(self):
        declaration = self._create_ud(amendment_number=14)
        declaration.action_fill_materials()
        self._approve(declaration)
        self.assertEqual(self._amend_ud(declaration).amendment_number, 15)

    def test_missing_import_lc(self):
        declaration = self._create_ud()
        declaration.action_fill_materials()
        self._approve(declaration)
        import_lc = self._open_btb(self.lc, 1000)
        self.env.invalidate_all()
        self.assertEqual(declaration.missing_import_lc_ids, import_lc)
        amendment = self._amend_ud(declaration)
        amendment.action_add_missing_import_lcs()
        self.assertEqual(amendment.import_lc_ids, import_lc)
        self.assertFalse(amendment.missing_import_lc_ids)
        self._approve(amendment, amendment_reference='AM-1', amendment_date='2026-03-01')
        other_lc = self._create_export_lc()
        with self.assertRaises(ValidationError):
            amendment.export_lc_id = other_lc

    def test_shipment_date_is_checked_against_current_version(self):
        declaration = self._create_ud(latest_shipment_date='2026-03-01')
        declaration.action_fill_materials()
        self._approve(declaration)
        shipment = self._create_shipment(self.lc)

        def get_status():
            return next(c['status'] for c in shipment._get_document_checks() if 'under the UD' in c['label'])
        self.assertEqual(get_status(), 'mismatch')
        self._approve(self._amend_ud(declaration), latest_shipment_date='2026-04-30', amendment_reference='AM-1',
                      amendment_date='2026-03-01')
        self.assertEqual(get_status(), 'match')

    def test_export_user_and_report(self):
        user = new_test_user(self.env, 'ud_user', groups='srijon_export_lc.group_export_user')
        declaration = self._create_ud(import_lc_ids=[Command.set(self._open_btb(self.lc, 1000).ids)])
        declaration = declaration.with_user(user)
        declaration.action_fill_materials()
        self._approve(declaration)
        amendment = self._approve(self._amend_ud(declaration).with_user(user), amendment_reference='AM-77', amendment_date='2026-03-01')
        html = self.env['ir.actions.report'].with_user(user)._render_qweb_html(
            'srijon_export_lc.report_utilization_declaration', amendment.ids)[0].decode()
        for text in ('UD-1', 'AM-77', '0.400000', '29<'):
            self.assertIn(text, html)
