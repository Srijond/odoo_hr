from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

# Marks the writes of the workflow itself. An object cannot be sent by RPC, unlike a boolean context key.
WORKFLOW_TOKEN = object()


class LcSequenceMixin(models.AbstractModel):
    """Reusable mixin for sequence-based document references."""

    _name = 'lc.sequence.mixin'
    _description = 'LC Sequence Mixin'

    _sequence_code = None

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        index='trigram',
        default=lambda self: _('New'),
    )

    @api.model_create_multi
    def create(self, vals_list):
        if self._sequence_code:
            new_label = _('New')
            for vals in vals_list:
                if not vals.get('name') or vals.get('name') == new_label:
                    company_id = vals.get('company_id') or self.env.company.id
                    vals['name'] = (
                        self.env['ir.sequence']
                        .with_company(company_id)
                        .next_by_code(self._sequence_code)
                        or new_label
                    )
        return super().create(vals_list)


class LcCompanyCurrencyMixin(models.AbstractModel):
    """Reusable mixin providing company, transaction currency, and conversion helpers."""

    _name = 'lc.company.currency.mixin'
    _description = 'LC Company and Currency Mixin'

    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        index=True,
        default=lambda self: self.env.company,
    )
    company_currency_id = fields.Many2one(
        'res.currency',
        string='Company Currency',
        related='company_id.currency_id',
        readonly=True,
    )
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        required=True,
        default=lambda self: self.env.company.currency_id,
    )

    def _convert_to_company_currency(self, amount, date=None):
        """Convert an amount from record currency to company currency."""
        self.ensure_one()
        if not amount:
            return 0.0
        target_currency = self.company_currency_id
        if not self.currency_id or not target_currency or self.currency_id == target_currency:
            return amount
        return self.currency_id._convert(
            amount,
            target_currency,
            self.company_id,
            date or fields.Date.context_today(self),
        )


class LcStateGuardMixin(models.AbstractModel):
    """Workflow preconditions, and the server side protection of the workflow.

    Hiding a button does not protect its method, and a readonly field can still be written by RPC. So:

    * decisions call ``_check_user_group()``;
    * ``_workflow_fields`` only change through ``_set_state()`` / ``_write_workflow()``;
    * ``_locked_terms`` only change in ``_editable_terms_states``.

    Managers may still write these fields directly, e.g. to import running LCs.
    """

    _name = 'lc.state.guard.mixin'
    _description = 'LC State Guard Mixin'

    _manager_group = 'lc_flow.group_lc_manager'
    _workflow_fields = frozenset({'state'})
    _locked_terms = frozenset()
    _editable_terms_states = ('draft',)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if self._is_workflow_protected():
            # Checked on the records: a value can also come from a default_* context key.
            for fname in self._workflow_fields:
                field = self._fields[fname]
                initial = field.default(self) if field.default else False
                if any(record[fname] and record[fname] != initial for record in records):
                    self._raise_protected_fields({fname})
        return records

    def write(self, vals):
        self._check_protected_fields(vals)
        return super().write(vals)

    def _is_workflow_protected(self):
        return not (
            self.env.su
            or self.env.context.get('lc_workflow') is WORKFLOW_TOKEN
            or self.env.user.has_group(self._manager_group)
        )

    def _check_protected_fields(self, vals):
        protected = self._workflow_fields & vals.keys()
        if any(record.state not in self._editable_terms_states for record in self):
            protected |= self._locked_terms & vals.keys()
        if protected and self._is_workflow_protected():
            self._raise_protected_fields(protected)

    def _raise_protected_fields(self, fnames):
        labels = self.fields_get(fnames, ['string'])
        raise AccessError(_(
            'You cannot change %(fields)s directly. Use the buttons of the document, or ask %(group)s.',
            fields=', '.join(sorted(label['string'] for label in labels.values())),
            group=self._get_group_name(self._manager_group),
        ))

    def _write_workflow(self, vals):
        """Write the protected fields. Only for workflow methods that checked the rights and the state."""
        return self.with_context(lc_workflow=WORKFLOW_TOKEN).write(vals)

    def _set_state(self, state, **vals):
        return self._write_workflow({'state': state, **vals})

    @api.model
    def _get_group_name(self, group):
        return self.env.ref(group).sudo().name

    def _check_user_group(self, group=None):
        """Server side counterpart of ``groups`` on a button; the default is the manager of the document."""
        group = group or self._manager_group
        if not self.env.su and not self.env.user.has_group(group):
            raise AccessError(_('Only %s can do this.', self._get_group_name(group)))

    def _ensure_state(self, allowed_states, action_label):
        """Raise UserError if any record is outside allowed_states."""
        if isinstance(allowed_states, str):
            allowed_states = (allowed_states,)
        invalid = self.filtered(lambda r: r.state not in allowed_states)
        if invalid:
            names = ', '.join(invalid.mapped('display_name'))
            raise UserError(
                _('Cannot %(action)s for %(records)s in their current state.')
                % {'action': action_label, 'records': names}
            )


class LcTradeLineMixin(models.AbstractModel):
    """Shared product/quantity/price line structure for Indent, PI, and Shipment lines."""

    _name = 'lc.trade.line.mixin'
    _description = 'LC Trade Document Line Mixin'
    _order = 'sequence, id'

    sequence = fields.Integer(string='Sequence', default=10)
    product_id = fields.Many2one(
        'product.product',
        string='Product',
        required=True,
        domain=[('purchase_ok', '=', True)],
        ondelete='restrict',
    )
    name = fields.Text(
        string='Description',
        compute='_compute_product_defaults',
        store=True,
        readonly=False,
    )
    uom_id = fields.Many2one(
        'uom.uom',
        string='Unit',
        compute='_compute_product_defaults',
        store=True,
        readonly=False,
        required=True,
        ondelete='restrict',
    )
    product_qty = fields.Float(
        string='Quantity',
        digits='Product Unit',
        required=True,
        default=1.0,
    )
    price_unit = fields.Float(
        string='Unit Price',
        digits='Product Price',
        required=True,
        default=0.0,
    )
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        readonly=True,
    )
    price_subtotal = fields.Monetary(
        string='Subtotal',
        compute='_compute_price_subtotal',
        store=True,
        currency_field='currency_id',
    )

    @api.depends('product_id')
    def _compute_product_defaults(self):
        for line in self:
            if line.product_id:
                if not line.name:
                    line.name = line.product_id.display_name
                if not line.uom_id:
                    line.uom_id = line.product_id.uom_id

    @api.depends('product_qty', 'price_unit')
    def _compute_price_subtotal(self):
        for line in self:
            line.price_subtotal = line.product_qty * line.price_unit

    @api.constrains('product_qty', 'price_unit')
    def _check_positive_qty_and_price(self):
        for line in self:
            if line.product_qty <= 0:
                raise ValidationError(_('Line quantity must be greater than zero.'))
            if line.price_unit < 0:
                raise ValidationError(_('Line unit price cannot be negative.'))

    def _prepare_base_line_vals(self):
        """Return portable field dict for copying lines across trade documents."""
        self.ensure_one()
        return {
            'sequence': self.sequence,
            'product_id': self.product_id.id,
            'name': self.name or self.product_id.display_name,
            'uom_id': self.uom_id.id,
            'product_qty': self.product_qty,
            'price_unit': self.price_unit,
        }
