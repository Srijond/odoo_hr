from odoo import http
from odoo.http import request
from odoo.http.stream import content_disposition

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


class EmployeeUploadController(http.Controller):

    @http.route('/srijon_hr/employee_upload/template', type='http', auth='user')
    def download_template(self):
        return self._send_excel(request.env['srijon.employee.upload']._get_template_file(), 'Employee List.xlsx')

    @http.route('/srijon_hr/employee_upload/<model("srijon.employee.upload"):upload>/problems', type='http', auth='user')
    def download_problems(self, upload):
        upload.check_access('read')
        return self._send_excel(upload._get_problem_file(), 'Employees to fix.xlsx')

    def _send_excel(self, content, file_name):
        return request.make_response(content, [
            ('Content-Type', XLSX),
            ('Content-Disposition', content_disposition(file_name)),
        ])
