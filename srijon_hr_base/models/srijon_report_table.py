import io

from odoo import api, models
from odoo.tools.misc import formatLang


class SrijonReportTable(models.AbstractModel):
    """One table definition, two outputs (PDF and Excel).

    Inheriting wizards implement ``_get_report_tables()`` and return a list of dicts::

        {
            'title': str, 'subtitle': str,
            'columns': [{'key': str, 'label': str, 'type': 'text'|'int'|'num'|'money', 'total': bool}],
            'groups': [{'name': str, 'rows': [dict]}],
            'signatures': [str],
        }
    """
    _name = 'srijon.report.table'
    _description = 'Tabular Report (PDF / Excel)'

    def _get_report_tables(self):
        raise NotImplementedError

    def _get_report_pdf_action(self):
        raise NotImplementedError

    def action_print_pdf(self):
        self.ensure_one()
        return self._get_report_pdf_action().report_action(self)

    @api.model
    def _srijon_totals(self, table, rows):
        return {
            col['key']: sum(row.get(col['key']) or 0.0 for row in rows)
            for col in table['columns'] if col.get('total')
        }

    @api.model
    def _srijon_all_rows(self, table):
        return [row for group in table['groups'] for row in group['rows']]

    def _srijon_format(self, col, value):
        if value is None or value is False or value == '':
            return ''
        if col.get('type') == 'int':
            return str(int(round(value)))
        if col.get('type') == 'num':
            return formatLang(self.env, value, digits=2) if value else '-'
        if col.get('type') == 'money':
            digits = 0 if col.get('digits') == 0 else 2
            return formatLang(self.env, value, digits=digits) if value else '-'
        return str(value)

    def action_export_xlsx(self):
        self.ensure_one()
        tables = self._get_report_tables()
        attachment = self.env['ir.attachment'].create({
            'name': '%s.xlsx' % (tables[0]['title'] if tables else self._description).replace('/', '-'),
            'raw': self._srijon_build_xlsx(tables),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name,
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }

    def _srijon_build_xlsx(self, tables):
        import xlsxwriter  # noqa: PLC0415
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        styles = {
            'title': workbook.add_format({'bold': True, 'font_size': 14}),
            'sub': workbook.add_format({'italic': True}),
            'head': workbook.add_format({'bold': True, 'bg_color': '#DDE5EE', 'border': 1, 'text_wrap': True, 'valign': 'vcenter'}),
            'group': workbook.add_format({'bold': True, 'bg_color': '#F2F2F2', 'border': 1}),
            'text': workbook.add_format({'border': 1}),
            'number': workbook.add_format({'border': 1, 'num_format': '#,##0.00'}),
            'int': workbook.add_format({'border': 1, 'num_format': '0'}),
            'total': workbook.add_format({'bold': True, 'border': 1, 'num_format': '#,##0.00', 'bg_color': '#F2F2F2'}),
        }
        used = set()
        for index, table in enumerate(tables, 1):
            name = ''.join(c for c in table['title'] if c not in '[]:*?/\\')[:28] or 'Sheet'
            if name.lower() in used:
                name = f'{name[:25]} {index}'
            used.add(name.lower())
            sheet = workbook.add_worksheet(name)
            cols = table['columns']
            sheet.write_string(0, 0, self.env.company.name, styles['title'])
            sheet.write_string(1, 0, table['title'], styles['title'])
            sheet.write_string(2, 0, table.get('subtitle') or '', styles['sub'])
            for c, col in enumerate(cols):
                sheet.write_string(4, c, col['label'], styles['head'])
                sheet.set_column(c, c, col.get('width') or (24 if c == 1 else 13))
            row_no = 5
            sheet.freeze_panes(5, 2)
            for group in table['groups']:
                if group.get('name'):
                    sheet.merge_range(row_no, 0, row_no, max(len(cols) - 1, 1), group['name'], styles['group'])
                    row_no += 1
                for row in group['rows']:
                    for c, col in enumerate(cols):
                        value = row.get(col['key'])
                        if col.get('type') in ('num', 'money') and value not in (None, False, ''):
                            sheet.write_number(row_no, c, value, styles['number'])
                        elif col.get('type') == 'int' and value not in (None, False, ''):
                            sheet.write_number(row_no, c, value, styles['int'])
                        else:
                            sheet.write_string(row_no, c, str(value or ''), styles['text'])
                    row_no += 1
                if group.get('name') and any(col.get('total') for col in cols):
                    self._srijon_xlsx_total(sheet, row_no, cols, self._srijon_totals(table, group['rows']), self.env._('Subtotal'), styles)
                    row_no += 1
            if any(col.get('total') for col in cols):
                self._srijon_xlsx_total(sheet, row_no, cols, self._srijon_totals(table, self._srijon_all_rows(table)), self.env._('Grand Total'), styles)
        workbook.close()
        return output.getvalue()

    @api.model
    def _srijon_xlsx_total(self, sheet, row_no, cols, totals, label, styles):
        for c, col in enumerate(cols):
            if col.get('total'):
                sheet.write_number(row_no, c, totals[col['key']], styles['total'])
            else:
                sheet.write_string(row_no, c, label if c == 0 else '', styles['total'])
