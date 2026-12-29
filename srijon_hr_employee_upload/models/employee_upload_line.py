from odoo import fields, models


class EmployeeUploadLine(models.Model):
    _name = 'srijon.employee.upload.line'
    _description = 'Employee Upload Row'
    _order = 'row_no, id'

    upload_id = fields.Many2one('srijon.employee.upload', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='upload_id.company_id', store=True)
    row_no = fields.Integer(string='Row', help='Row number in the uploaded file.')
    cells = fields.Json(help='{position in the file: value}')
    state = fields.Selection([
        ('waiting', 'Not checked yet'),
        ('ready', 'Ready to save'),
        ('problem', 'Has a problem'),
        ('exists', 'Already in the system'),
        ('left_out', 'Left out'),
        ('saved', 'Saved'),
    ], default='waiting', required=True, index=True)
    problems = fields.Json()
    notes = fields.Json()
    employee_id = fields.Many2one('hr.employee', ondelete='set null')

    def _get_cell(self, positions, key):
        return self.cells.get(str(positions[key])) if key in positions else None

    def _get_problems(self):
        return self.problems or []  # an empty list is stored as nothing
