from collections import defaultdict

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date, formatLang


class ExportUtilizationDeclaration(models.Model):
    """UD issued by BGMEA / BKMEA: materials that may be imported duty free for an Export LC.

    An amendment is a new version of the whole UD: it is copied, changed and approved like the UD
    itself, and replaces the version before. The changes are the difference between both versions.
    """

    _name = 'export.utilization.declaration'
    _description = 'Utilization Declaration (UD)'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'lc.sequence.mixin', 'lc.state.guard.mixin']
    _order = 'ud_date desc, id desc'

    _sequence_code = 'export.utilization.declaration'
    _manager_group = 'srijon_export_lc.group_export_manager'

    export_lc_id = fields.Many2one(
        'export.lc', string='Export LC', required=True, ondelete='restrict', index=True, tracking=True)
    company_id = fields.Many2one(related='export_lc_id.company_id', store=True, index=True)
    partner_id = fields.Many2one(related='export_lc_id.partner_id', store=True)
    currency_id = fields.Many2one(related='export_lc_id.currency_id')
    ud_number = fields.Char(string='UD No.', copy=False, index='trigram', tracking=True)
    ud_date = fields.Date(string='UD Date', tracking=True)
    amendment_number = fields.Integer(
        string='Amendment Count', help='0 for the original UD. Enter the number of the last amendment for a running UD.')
    amendment_reference = fields.Char(string='Amendment No.', copy=False, tracking=True)
    amendment_date = fields.Date(copy=False, tracking=True)
    previous_id = fields.Many2one(
        'export.utilization.declaration', string='Amends', copy=False, readonly=True, index='btree_not_null',
        ondelete='restrict')
    root_id = fields.Many2one(
        'export.utilization.declaration', string='First Version', copy=False, readonly=True, index='btree_not_null',
        ondelete='restrict')
    version_ids = fields.Many2many(
        'export.utilization.declaration', string='Versions', compute='_compute_version_ids')
    change_html = fields.Html(string='Changes', compute='_compute_change_html', sanitize=False)
    latest_shipment_date = fields.Date(tracking=True)
    expiry_date = fields.Date(tracking=True)
    authority = fields.Selection(
        [('bgmea', 'BGMEA'), ('bkmea', 'BKMEA'), ('bepza', 'BEPZA'), ('bond', 'Customs Bond')],
        required=True, default='bgmea', tracking=True,
    )
    garment_ids = fields.One2many('export.utilization.declaration.garment', 'ud_id', string='Garments', copy=True)
    garment_qty = fields.Float(
        string='Garment Qty', digits='Product Unit', compute='_compute_garment_qty', store=True, readonly=False)
    garment_amount = fields.Monetary(string='Garment Value')
    line_ids = fields.One2many('export.utilization.declaration.line', 'ud_id', string='Materials', copy=True)
    import_lc_ids = fields.Many2many(
        'lc.application', string='Back-to-Back LCs', domain="[('export_lc_id', '=', export_lc_id)]")
    missing_import_lc_ids = fields.Many2many(
        'lc.application', string='Back-to-Back LCs not in the UD', compute='_compute_missing_import_lc_ids')
    notes = fields.Text()
    state = fields.Selection(
        [('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'),
         ('superseded', 'Replaced by Amendment'), ('cancelled', 'Cancelled')],
        string='Status', default='draft', required=True, copy=False, tracking=True,
    )

    @api.depends('name', 'ud_number', 'amendment_number')
    def _compute_display_name(self):
        for declaration in self:
            name = declaration.ud_number or declaration.name
            if declaration.amendment_number:
                name = _('%(ud)s, Amendment %(number)s', ud=name, number=declaration.amendment_number)
            declaration.display_name = name

    @api.depends('root_id')
    def _compute_version_ids(self):
        for declaration in self:
            root = declaration.root_id or declaration._origin
            declaration.version_ids = root and self.search(
                ['|', ('id', '=', root.id), ('root_id', '=', root.id)], order='amendment_number desc, id desc')

    @api.depends('garment_ids.quantity')
    def _compute_garment_qty(self):
        for declaration in self:
            if declaration.garment_ids:
                declaration.garment_qty = sum(declaration.garment_ids.mapped('quantity'))

    @api.depends('import_lc_ids', 'export_lc_id.import_lc_ids.state', 'export_lc_id.ud_ids.import_lc_ids', 'export_lc_id.ud_ids.state')
    def _compute_missing_import_lc_ids(self):
        for declaration in self:
            if declaration.state in ('superseded', 'cancelled'):
                declaration.missing_import_lc_ids = False
                continue
            opened = declaration.export_lc_id.import_lc_ids.filtered(lambda lc: lc.state not in ('draft', 'cancelled'))
            approved = declaration.export_lc_id.ud_ids.filtered(lambda ud: ud.state == 'approved')
            declaration.missing_import_lc_ids = (
                opened - declaration.import_lc_ids._origin - approved.import_lc_ids)

    @api.depends(
        'previous_id', 'latest_shipment_date', 'expiry_date', 'garment_ids.quantity', 'garment_ids.wastage_percent',
        'garment_ids.consumption_ids.quantity', 'line_ids.approved_qty', 'import_lc_ids',
    )
    def _compute_change_html(self):
        for declaration in self:
            declaration.change_html = declaration.previous_id and self.env['ir.qweb']._render(
                'srijon_export_lc.utilization_declaration_changes', {'changes': declaration._get_changes()})

    @api.onchange('export_lc_id')
    def _onchange_export_lc_id(self):
        """Start from what the Export LC already knows: dates, back-to-back LCs and ordered garments."""
        lc = self.export_lc_id
        self.latest_shipment_date = lc.latest_shipment_date
        self.expiry_date = lc.expiry_date
        self.import_lc_ids = lc.import_lc_ids.filtered(lambda import_lc: import_lc.state not in ('draft', 'cancelled'))
        self.garment_ids = [Command.clear()] + [Command.create(vals) for vals in self._prepare_garments(lc)]
        self.garment_amount = sum(lc.sale_order_ids.filtered(lambda order: order.state == 'sale').mapped('amount_untaxed'))

    @api.model
    def _prepare_garments(self, lc):
        quantities = defaultdict(float)
        order_lines = lc.sale_order_ids.filtered(lambda order: order.state == 'sale').order_line.filtered(
            lambda line: line.product_id and not line.is_downpayment)
        for line in order_lines:
            template = line.product_id.product_tmpl_id
            quantities[template, line.order_id.buyer_style_number or ''] += line.product_uom_id._compute_quantity(
                line.product_uom_qty, template.uom_id)
        return [
            {'description': template.name, 'style_numbers': style, 'quantity': quantity, 'uom_id': template.uom_id.id,
             'product_tmpl_ids': [Command.set(template.ids)]}
            for (template, style), quantity in quantities.items()
        ]

    @api.constrains('import_lc_ids', 'export_lc_id')
    def _check_import_lcs(self):
        for declaration in self:
            if any(lc.export_lc_id != declaration.export_lc_id for lc in declaration.import_lc_ids):
                raise ValidationError(_('A UD can only list back-to-back LCs of its own Export LC.'))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft_or_cancelled(self):
        self._ensure_state(('draft', 'cancelled'), _('delete'))

    def action_submit(self):
        self._ensure_state('draft', _('submit'))
        for declaration in self:
            if not declaration.line_ids:
                raise UserError(_('Add at least one material to the UD first.'))
        self._set_state('submitted')

    def action_approve(self):
        self._ensure_state('submitted', _('approve'))
        for declaration in self:
            if not (declaration.ud_number and declaration.ud_date):
                raise UserError(_('Enter the UD No. and UD Date first.'))
            previous = declaration.previous_id
            if previous:
                if not (declaration.amendment_reference and declaration.amendment_date):
                    raise UserError(_('Enter the Amendment No. and Amendment Date first.'))
                previous._ensure_state('approved', _('replace'))
                previous._set_state('superseded')
        self._set_state('approved')

    def action_cancel(self):
        """Cancelling an approved amendment makes the version before valid again."""
        self._check_user_group()
        self._ensure_state(('draft', 'submitted', 'approved'), _('cancel'))
        self.filtered(lambda ud: ud.state == 'approved').previous_id._set_state('approved')
        self._set_state('cancelled')

    def action_reset_to_draft(self):
        self._ensure_state('cancelled', _('reset to draft'))
        self._set_state('draft')

    # ------------------------------------------------------------------ amendments
    def action_create_amendment(self):
        """Open the next version of the UD; an amendment that is already being prepared is reused."""
        self.ensure_one()
        self._ensure_state('approved', _('amend'))
        amendment = self.search([('previous_id', '=', self.id), ('state', 'in', ('draft', 'submitted'))], limit=1)
        if not amendment:
            amendment = self.copy({
                'previous_id': self.id,
                'root_id': (self.root_id or self).id,
                'amendment_number': self.amendment_number + 1,
                'ud_number': self.ud_number,
                'ud_date': self.ud_date,
            })
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': amendment.id,
            'view_mode': 'form',
        }

    def _get_changes(self):
        """[{'label', 'before', 'after'}] between this version and the one before."""
        self.ensure_one()
        before, after = self.previous_id._get_comparable_values(), self._get_comparable_values()
        labels = [*before, *(label for label in after if label not in before)]
        return [
            {'label': label, 'before': before.get(label, ''), 'after': after.get(label, '')}
            for label in labels if before.get(label, '') != after.get(label, '')
        ]

    def _get_comparable_values(self):
        """{label: printed value}. Rows with the same description are added up."""
        def add(label, quantity, uom):
            quantities[label][0] += quantity
            quantities[label][1] = uom.name or ''

        quantities = defaultdict(lambda: [0.0, ''])
        values = {
            _('Latest Shipment Date'): format_date(self.env, self.latest_shipment_date) or '',
            _('Expiry Date'): format_date(self.env, self.expiry_date) or '',
        }
        for garment in self.garment_ids:
            add(_('Garment: %s', garment.description), garment.quantity, garment.uom_id)
            values[_('Wastage: %s', garment.description)] = f'{garment.wastage_percent:g}%'
            for consumption in garment.consumption_ids:
                add(_('Consumption: %(garment)s, %(material)s', garment=garment.description,
                      material=consumption.product_id.display_name), consumption.quantity, consumption.uom_id)
        for line in self.line_ids:
            add(_('Material: %s', line.product_id.display_name), line.approved_qty, line.uom_id)
        for label, (quantity, uom_name) in quantities.items():
            values[label] = f'{formatLang(self.env, quantity, digits=2)} {uom_name}'
        for lc in self.import_lc_ids:
            values[_('Back-to-Back LC: %s', lc.lc_number or lc.name)] = lc.currency_id.format(lc.lc_amount)
        return values

    # ------------------------------------------------------------------ shortcuts while preparing
    def action_add_missing_import_lcs(self):
        self._ensure_state('draft', _('add the back-to-back LCs'))
        for declaration in self:
            declaration.import_lc_ids |= declaration.missing_import_lc_ids

    def action_fill_materials(self):
        """Approved quantity of every material in the consumption; other materials (accessories) stay."""
        self._ensure_state('draft', _('fill the materials'))
        for declaration in self:
            quantities = declaration.garment_ids._get_consumption_by_product()
            if not quantities:
                raise UserError(_('Open a garment and enter its consumption first.'))
            lines = {line.product_id: line for line in declaration.line_ids}
            for product, quantity in quantities.items():
                if product in lines:
                    lines[product].approved_qty = quantity
                else:
                    declaration.line_ids = [Command.create({'product_id': product.id, 'approved_qty': quantity})]


class ExportUtilizationDeclarationGarment(models.Model):
    _name = 'export.utilization.declaration.garment'
    _description = 'UD Garment'
    _order = 'sequence, id'

    ud_id = fields.Many2one('export.utilization.declaration', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    description = fields.Char(string='Garment', required=True)
    style_numbers = fields.Text(string='Style Nos.')
    hs_code = fields.Char(string='HS Code')
    product_tmpl_ids = fields.Many2many(
        'product.template', string='Products', help='Used to count the exported quantity from the shipments.')
    quantity = fields.Float(digits='Product Unit', required=True)
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True, default=lambda self: self.env.ref('uom.product_uom_unit'))
    wastage_percent = fields.Float(string='Wastage %', help='Wastage included in the approved consumption.')
    consumption_ids = fields.One2many(
        'export.utilization.declaration.consumption', 'garment_id', string='Consumption', copy=True)
    exported_qty = fields.Float(string='Exported', digits='Product Unit', compute='_compute_exported_qty')
    balance_qty = fields.Float(string='Can Still Export', digits='Product Unit', compute='_compute_exported_qty')

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'The garment quantity must be positive.')
    _wastage_range = models.Constraint(
        'CHECK(wastage_percent >= 0 AND wastage_percent < 100)', 'The wastage must be between 0 and 100%.')

    @api.depends('description', 'quantity')
    def _compute_display_name(self):
        for garment in self:
            garment.display_name = garment.description

    @api.depends('product_tmpl_ids', 'quantity', 'uom_id', 'ud_id.export_lc_id', 'ud_id.garment_ids.quantity')
    def _compute_exported_qty(self):
        """Shipped quantity of the products. Garments with the same product are filled one after the other."""
        exported = defaultdict(float)
        templates = self.ud_id.garment_ids.product_tmpl_ids | self.product_tmpl_ids
        if templates and self.ud_id.export_lc_id:
            for line in self.env['export.shipment.line'].sudo().search([
                ('shipment_id.export_lc_id', 'in', self.ud_id.export_lc_id.ids),
                ('shipment_id.state', 'in', ('shipped', 'submitted', 'realized')),
                ('product_id.product_tmpl_id', 'in', templates.ids),
            ]):
                template = line.product_id.product_tmpl_id
                exported[line.shipment_id.export_lc_id.id, template.id] += line.uom_id._compute_quantity(
                    line.product_qty, template.uom_id)
        quantities = {}
        for declaration in self.ud_id:
            lc_id = declaration.export_lc_id.id or declaration.export_lc_id._origin.id
            garments = declaration.garment_ids
            for index, garment in enumerate(garments):
                quantity = 0.0
                for template in garment.product_tmpl_ids._origin:
                    key = (lc_id, template.id)
                    is_last = not any(template in later.product_tmpl_ids._origin for later in garments[index + 1:])
                    available = template.uom_id._compute_quantity(exported[key], garment.uom_id, round=False)
                    taken = available if is_last else min(available, max(garment.quantity - quantity, 0.0))
                    quantity += taken
                    exported[key] -= garment.uom_id._compute_quantity(taken, template.uom_id, round=False)
                quantities[garment] = quantity
        for garment in self:
            garment.exported_qty = quantities.get(garment, 0.0)
            garment.balance_qty = garment.quantity - garment.exported_qty

    def _get_consumption_by_product(self):
        """{material: approved quantity} of these garments."""
        quantities = defaultdict(float)
        for consumption in self.consumption_ids:
            quantities[consumption.product_id] += consumption.quantity
        return quantities


class ExportUtilizationDeclarationConsumption(models.Model):
    _name = 'export.utilization.declaration.consumption'
    _description = 'UD Consumption'
    _order = 'sequence, id'

    garment_id = fields.Many2one(
        'export.utilization.declaration.garment', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one(
        'product.product', string='Material', required=True, domain="[('purchase_ok', '=', True)]")
    construction = fields.Char(help='E.g. 210 GSM single jersey.')
    uom_id = fields.Many2one(related='product_id.uom_id')
    quantity = fields.Float(
        string='Approved Qty', digits='Product Unit', required=True, help='For the whole garment quantity, with wastage.')
    qty_per_garment = fields.Float(
        string='Per Garment', digits=(16, 6), compute='_compute_qty_per_garment', help='Approved quantity / garment quantity.')

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'The consumption must be positive.')

    @api.depends('quantity', 'garment_id.quantity')
    def _compute_qty_per_garment(self):
        for consumption in self:
            garment_qty = consumption.garment_id.quantity
            consumption.qty_per_garment = consumption.quantity / garment_qty if garment_qty else 0.0


class ExportUtilizationDeclarationLine(models.Model):
    _name = 'export.utilization.declaration.line'
    _description = 'UD Material'
    _order = 'sequence, id'

    ud_id = fields.Many2one('export.utilization.declaration', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one(
        'product.product', string='Material', required=True, domain="[('purchase_ok', '=', True)]")
    uom_id = fields.Many2one(related='product_id.uom_id')
    approved_qty = fields.Float(string='Approved Qty', digits='Product Unit', required=True)
    hs_code = fields.Char(string='HS Code')
    consumption_qty = fields.Float(
        string='In Consumption', digits='Product Unit', compute='_compute_consumption_qty',
        help='Sum of this material in the consumption of the garments.')
    imported_qty = fields.Float(
        string='Imported', digits='Product Unit', compute='_compute_imported_qty',
        help='Shipped quantity on the back-to-back LCs of this UD, or of the Export LC when the UD lists none.',
    )
    balance_qty = fields.Float(
        string='Can Still Import', digits='Product Unit', compute='_compute_imported_qty')
    used_qty = fields.Float(
        string='Used in Exports', digits='Product Unit', compute='_compute_consumption_qty',
        help='Exported garments x consumption per garment.')
    bond_qty = fields.Float(
        string='Should Be in Bond', digits='Product Unit', compute='_compute_bond_qty',
        help='Imported quantity - quantity used in exports.')

    _approved_qty_positive = models.Constraint('CHECK(approved_qty > 0)', 'The approved quantity must be positive.')
    _product_uniq = models.Constraint('UNIQUE(ud_id, product_id)', 'A material can appear only once in a UD.')

    @api.depends(
        'product_id', 'ud_id.garment_ids.exported_qty', 'ud_id.garment_ids.quantity',
        'ud_id.garment_ids.consumption_ids.quantity', 'ud_id.garment_ids.consumption_ids.product_id',
    )
    def _compute_consumption_qty(self):
        approved, used = defaultdict(float), defaultdict(float)
        for consumption in self.ud_id.garment_ids.consumption_ids:
            garment = consumption.garment_id
            key = (garment.ud_id, consumption.product_id)
            approved[key] += consumption.quantity
            if garment.quantity:
                used[key] += consumption.quantity / garment.quantity * garment.exported_qty
        for line in self:
            line.consumption_qty = approved[line.ud_id, line.product_id]
            line.used_qty = used[line.ud_id, line.product_id]

    @api.depends('imported_qty', 'used_qty')
    def _compute_bond_qty(self):
        for line in self:
            line.bond_qty = line.imported_qty - line.used_qty

    @api.depends('product_id', 'approved_qty', 'ud_id.export_lc_id', 'ud_id.import_lc_ids')
    def _compute_imported_qty(self):
        import_lcs = {
            declaration: (declaration.import_lc_ids or declaration.export_lc_id.import_lc_ids)._origin
            for declaration in self.ud_id
        }
        all_import_lcs = self.env['lc.application'].union(import_lcs.values())
        quantities = defaultdict(float)
        if all_import_lcs and self.product_id:
            for import_lc, product, uom, qty in self.env['lc.shipment.line'].sudo()._read_group(
                [
                    ('shipment_id.lc_id', 'in', all_import_lcs.ids),
                    ('shipment_id.state', 'not in', ('draft', 'cancelled')),
                    ('product_id', 'in', self.product_id.ids),
                ],
                groupby=['shipment_id.lc_id', 'product_id', 'uom_id'],
                aggregates=['product_qty:sum'],
            ):
                quantities[import_lc.id, product.id] += uom._compute_quantity(qty, product.uom_id)
        for line in self:
            line.imported_qty = sum(
                quantities[lc_id, line.product_id.id] for lc_id in import_lcs.get(line.ud_id, all_import_lcs).ids)
            line.balance_qty = line.approved_qty - line.imported_qty
