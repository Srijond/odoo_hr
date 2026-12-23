from odoo import fields, models


class SrijonPayrollReport(models.TransientModel):
    _inherit = 'srijon.payroll.report'

    report_type = fields.Selection(selection_add=[('wage_register', 'Wage Register (Labour Act)')], ondelete={'wage_register': 'cascade'})

    def _tables_wage_register(self, slips):
        """Salary sheet with the identity columns the labour inspector asks for."""
        _ = self.env._
        table = self._salary_sheet_table(slips, self._names())
        table['title'] = _('Wage Register')
        position = next(i for i, col in enumerate(table['columns']) if col['key'] == 'present')
        table['columns'][position:position] = [
            {'key': 'father', 'label': _("Father's Name")},
            {'key': 'grade', 'label': _('Grade')},
            {'key': 'joining', 'label': _('Joining Date')},
        ]

        def row(slip):
            employee, version = slip.employee_id.sudo(), slip.version_id.sudo()
            return {
                **self._slip_row(slip), 'father': employee.father_name or '', 'grade': version.grade_id.name or '',
                'joining': version.contract_date_start.strftime('%d/%m/%Y') if version.contract_date_start else ''}
        table['groups'] = self._grouped_rows(slips, row)
        return [table]
