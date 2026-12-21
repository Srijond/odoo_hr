from odoo import fields, models


class SrijonHrMfsProvider(models.Model):
    _name = 'srijon.hr.mfs.provider'
    _description = 'Mobile Financial Service (MFS) Provider'
    _order = 'sequence, name'

    name = fields.Char(required=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _code_unique = models.Constraint(
        'UNIQUE(code)',
        'MFS provider code must be unique.',
    )
