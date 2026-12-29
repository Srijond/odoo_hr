from odoo import fields, models

AREAS = [
    ('orders', 'Orders'),
    ('import', 'Import LC'),
    ('export', 'Export LC'),
    ('accounts', 'Accounts'),
    ('store', 'Store'),
    ('hr', 'HR & Attendance'),
    ('payroll', 'Payroll'),
    ('settings', 'Settings'),
]


class FactoryDocument(models.Model):
    """A document people know by name (Buyer Order, Import LC...), shown as one row on the access screens."""

    _name = 'factory.document'
    _description = 'Factory Document'
    _order = 'sequence, id'

    sequence = fields.Integer()
    area = fields.Selection(AREAS, required=True)
    name = fields.Char(required=True, translate=True)
    model = fields.Char(required=True)
    line_models = fields.Char(help="Models of the lines, separated by spaces. They get the same rights as the document.")

    def _get_models(self):
        """Names of the document model and its line models."""
        self.ensure_one()
        return [self.model, *(self.line_models or '').split()]
