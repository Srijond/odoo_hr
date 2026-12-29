import base64
import csv
import io
from datetime import date, datetime

import openpyxl

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.srijon_hr_employee_upload.tools import cells
from odoo.addons.srijon_hr_employee_upload.tools.columns import COLUMNS, match_headers


def make_xlsx(rows, title_rows=()):
    workbook = openpyxl.Workbook()
    for row in [*title_rows, *rows]:
        workbook.active.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


class EmployeeUploadCommon(TransactionCase):
    HEADERS = ['Emp ID', 'Name', 'Card No', 'Category', 'Section', 'DOJ', 'Gross (BDT)', 'Mobile']

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Upload = cls.env['srijon.employee.upload']
        cls.Employee = cls.env['hr.employee']
        cls.env['hr.department'].create({'name': 'Sewing Test'})

    @classmethod
    def upload(cls, rows, headers=None, **kwargs):
        content = make_xlsx([headers or cls.HEADERS, *rows], **kwargs)
        upload = cls.Upload.browse(cls.Upload.upload_file('list.xlsx', base64.b64encode(content).decode()))
        cls.run_all(upload, 'check_next_rows', 'waiting')
        return upload

    @staticmethod
    def run_all(upload, method, state):
        for _attempt in range(200):
            counts = getattr(upload, method)()
            if not counts[state]:
                return counts
        raise AssertionError(f'{method} never ends')

    def save(self, upload):
        return self.run_all(upload, 'save_next_rows', 'ready')

    def fix(self, upload, group, value):
        upload.set_cells(group['line_ids'], group['column'], value)
        return self.run_all(upload, 'check_next_rows', 'waiting')

    @staticmethod
    def row(code='', name='Rahima Khatun', card='', kind='Worker', section='Sewing Test', joined='25-01-2025', gross=13550, mobile=''):
        return [code, name, card, kind, section, joined, gross, mobile]


@tagged('post_install', '-at_install', 'srijon')
class TestCells(TransactionCase):

    def test_dates(self):
        for value in ('25-01-2025', '25/1/2025', '25.01.25', '2025-01-25', '25 Jan 2025', '25-January-2025', 'January 25, 2025',
                      '25th Jan 2025', '২৫/০১/২০২৫', 45682, '45682', '2025-01-25 00:00:00'):
            self.assertEqual(cells.read_date(self.env, value), date(2025, 1, 25), value)
        self.assertEqual(cells.read_date(self.env, '20-05-60', past_only=True), date(1960, 5, 20))
        with self.assertRaises(cells.CellProblem) as problem:
            cells.read_date(self.env, '05/20/1998')
        self.assertEqual(problem.exception.suggestions, ['20-05-1998'])
        for value in ('31-02-2025', 'yesterday', '1998', '12'):
            with self.assertRaises(cells.CellProblem, msg=value):
                cells.read_date(self.env, value)

    def test_amounts(self):
        for value in (13550, 13550.0, '13,550', '৳ 13550', '13550/-', 'Tk. 13,550.00', '১৩৫৫০', '13550 BDT'):
            self.assertEqual(cells.read_amount(self.env, value), 13550, value)
        self.assertEqual(cells.read_amount(self.env, '1,25,000'), 125000)
        for value in ('12,50', '-500', 'abc', '12.500.00'):
            with self.assertRaises(cells.CellProblem, msg=value):
                cells.read_amount(self.env, value)
        with self.assertRaises(cells.CellProblem) as problem:
            cells.read_amount(self.env, '1355O')
        self.assertEqual(problem.exception.suggestions, ['13550'])

    def test_phones(self):
        for value in ('01712345678', 1712345678, '+880 1712-345678', '8801712345678', '০১৭১২৩৪৫৬৭৮'):
            self.assertEqual(cells.read_phone(self.env, value)[0], '01712345678', value)
        self.assertEqual(cells.read_phone(self.env, '+919876543210')[0], '+919876543210')
        self.assertEqual(cells.read_phone(self.env, '017123456781')[0], '017123456781', 'a Rocket wallet has 12 digits')
        for value in ('0171234567', '01212345678', 'call me', '01712345678, 01812345678'):
            with self.assertRaises(cells.CellProblem, msg=value):
                cells.read_phone(self.env, value)

    def test_long_numbers_changed_by_excel(self):
        self.assertEqual(cells.read_digits(self.env, '19981234567891234'), '19981234567891234')
        for value in (19981234567891200, '1.99812E+16'):
            with self.assertRaises(cells.CellProblem, msg=value):
                cells.read_digits(self.env, value)

    def test_headers(self):
        headers = ['SL', 'Emp. ID', 'NAME', "Father's Name", 'D.O.B', 'Joinning Date', 'Gross Salary (BDT)', 'Bank A/C No', 'Basic', 'নাম বাংলা']
        self.assertEqual(match_headers(headers), {
            'employee_code': 1, 'name': 2, 'father_name': 3, 'birthday': 4, 'contract_date_start': 5, 'gross_wage': 6, 'bank_account': 7})
        self.assertEqual(match_headers([column.label for column in COLUMNS]), {column.key: i for i, column in enumerate(COLUMNS)})


@tagged('post_install', '-at_install', 'srijon')
class TestEmployeeUpload(EmployeeUploadCommon):

    def test_clean_list_with_title_rows(self):
        upload = self.upload(
            [self.row(card='T1001', mobile=1712345678), [None] * 8, self.row(card='T1002', name='Karim Mia', joined=datetime(2025, 3, 15))],
            title_rows=[['ABC Garments Ltd'], ['Employee list']])
        self.assertEqual(upload._get_counts()['ready'], 2, upload.line_ids.mapped('problems'))
        self.assertEqual(upload.line_ids.mapped('row_no'), [4, 6], 'the row numbers are those of Excel')
        self.assertFalse(self.Employee.search([('barcode', '=', 'T1001')]), 'nothing is saved before the user says so')
        self.assertEqual(self.save(upload)['saved'], 2)
        employee = self.Employee.search([('barcode', '=', 'T1001')])
        self.assertEqual(
            (employee.name, employee.gross_wage, employee.contract_date_start, employee.date_version, employee.private_phone, employee.department_id.name),
            ('Rahima Khatun', 13550, date(2025, 1, 25), date(2025, 1, 25), '01712345678', 'Sewing Test'))
        self.assertTrue(employee.employee_code.startswith('W-'))

    def test_same_problem_is_fixed_once_for_all_rows(self):
        upload = self.upload([self.row(card=f'T{i}', name=f'Worker Number {i}', section='Swing Test') for i in range(5)])
        group, = upload.get_result()['groups']
        self.assertEqual((len(group['line_ids']), group['column'], group['suggestions'][0], group['can_create']), (5, 'department_id', 'Sewing Test', True))
        self.assertEqual(self.fix(upload, group, 'Sewing Test')['ready'], 5)

    def test_create_missing_department(self):
        upload = self.upload([self.row(section='Quilting Test')])
        group, = upload.get_result()['groups']
        upload.create_choice(group['line_ids'], group['column'], group['value'])
        self.assertEqual(self.run_all(upload, 'check_next_rows', 'waiting')['ready'], 1)
        self.assertTrue(self.env['hr.department'].search([('name', '=', 'Quilting Test')]))
        with self.assertRaises(UserError):
            upload.create_choice(group['line_ids'], 'employee_type_id', 'Boss')

    def test_repeated_card_in_file(self):
        upload = self.upload([self.row(card='T1'), self.row(card='T1', name='Karim Mia'), self.row(card='T2', name='Salma')])
        groups = upload.get_result()['groups']
        self.assertEqual([len(group['line_ids']) for group in groups], [1, 1])
        self.assertIn('Karim Mia', groups[0]['message'])
        self.assertEqual(self.fix(upload, groups[1], 'T3')['ready'], 3, 'correcting one of them corrects both')

    def test_leave_out_one_of_two_equal_rows(self):
        upload = self.upload([self.row(card='T1'), self.row(card='T1', name='Karim Mia')])
        upload.leave_out(upload.line_ids[1].ids)
        counts = self.run_all(upload, 'check_next_rows', 'waiting')
        self.assertEqual((counts['ready'], counts['left_out']), (1, 1))

    def test_same_nid_is_only_a_warning(self):
        headers = [*self.HEADERS, 'NID']
        upload = self.upload([[*self.row(name='Rahima'), '1234567890'], [*self.row(name='Karim'), '1234567890']], headers=headers)
        self.assertEqual(upload._get_counts()['ready'], 2)
        self.assertEqual({group['level'] for group in upload.get_result()['groups']}, {'warning'})

    def test_child_cannot_be_uploaded(self):
        headers = [*self.HEADERS, 'DOB']
        upload = self.upload([[*self.row(), '01-02-2012'], [*self.row(name='Karim'), '01-02-2009']], headers=headers)
        self.assertEqual([group['level'] for group in upload.get_result()['groups']], ['error', 'warning'])

    def test_missing_column_is_filled_for_all(self):
        headers = [header for header in self.HEADERS if header != 'Category']
        rows = [[value for i, value in enumerate(self.row(name=name)) if i != 3] for name in ('Rahima', 'Karim')]
        upload = self.upload(rows, headers=headers)
        group, = upload.get_result()['groups']
        self.assertEqual((group['column'], len(group['line_ids'])), ('employee_type_id', 2))
        self.assertEqual(self.fix(upload, group, 'Worker')['ready'], 2)

    def test_choose_column(self):
        upload = self.upload([self.row()], headers=['Emp ID', 'Person', *self.HEADERS[2:]])
        self.assertEqual(upload.get_result()['groups'][0]['column'], 'name')
        upload.set_column(1, 'name')
        self.assertEqual(self.run_all(upload, 'check_next_rows', 'waiting')['ready'], 1)

    def test_existing_employees(self):
        self.save(self.upload([self.row(code='T-1', card='T1'), self.row(code='T-2', card='T2', name='Karim Mia')]))
        employee = self.Employee.search([('employee_code', '=', 'T-1')])
        rows = [self.row(code='T-1', card='T1', gross=99000, mobile='01812345678'), self.row(code='T-2', card='T2', name='Karim Mia')]
        upload = self.upload(rows)
        self.assertEqual(upload._get_counts()['exists'], 2, 'the same file twice creates nobody')
        upload.set_update_existing(True)
        counts = self.run_all(upload, 'check_next_rows', 'waiting')
        self.assertEqual((counts['ready'], counts['exists']), (1, 1))
        self.save(upload)
        self.assertEqual((employee.private_phone, employee.gross_wage), ('01812345678', 13550), 'a salary is never changed by an upload')

    def test_never_mix_up_two_people(self):
        self.save(self.upload([self.row(code='T-1', card='T1')]))
        upload = self.upload([
            self.row(code='T-1', name='Jamal Uddin'), self.row(code='T-9', card='T1'), self.row(card='T1', name='Kobir Hossain')])
        self.assertEqual(upload._get_counts()['problem'], 3)
        self.Employee.search([('employee_code', '=', 'T-1')]).active = False
        self.assertIn('archived', self.upload([self.row(code='T-1')]).get_result()['groups'][0]['message'])

    def test_codes_in_file_are_not_given_again(self):
        sequence = self.env.ref('srijon_hr_base.seq_srijon_employee_worker')
        number = sequence.number_next_actual + 40
        self.save(self.upload([self.row(name='Without Code'), self.row(code=f'W-{number:05}', name='With Code')]))
        employee = self.Employee.create({'name': 'Next', 'employee_type_id': self.env.ref('srijon_hr_base.employee_type_worker').id})
        self.assertEqual(employee.employee_code, f'W-{number + 2:05}')

    def test_one_bad_row_does_not_stop_the_others(self):
        Model = self.env.registry['hr.employee']
        original = Model.create

        def create(records, vals_list):
            if any(vals['name'] == 'Bad' for vals in vals_list):
                raise UserError('Not this one')
            return original(records, vals_list)

        self.patch(Model, 'create', create)
        upload = self.upload([self.row(name='Good One'), self.row(name='Bad'), self.row(name='Good Two')])
        counts = self.save(upload)
        self.assertEqual((counts['saved'], counts['problem']), (2, 1))
        self.assertIn('Not this one', upload.get_result()['groups'][0]['message'])

    def test_payment(self):
        headers = [*self.HEADERS, 'Payment Mode', 'bKash No', 'Bank A/C No', 'Bank Name']
        upload = self.upload([
            [*self.row(name='Wallet', card='T1'), 'bKash', 1712345678, '', ''],
            [*self.row(name='Banker', card='T2'), '', '', '1471510012345', 'DBBL'],
            [*self.row(name='No Wallet', card='T3'), 'Nagad', '', '', ''],
        ], headers=headers)
        self.assertEqual([group['level'] for group in upload.get_result()['groups']], ['warning'])
        self.save(upload)
        wallet, banker = (self.Employee.search([('barcode', '=', card)]) for card in ('T1', 'T2'))
        self.assertEqual((wallet.payment_method, wallet.mfs_provider_id.name, wallet.mfs_account_no), ('mfs', 'bKash', '01712345678'))
        self.assertEqual((banker.payment_method, *banker._srijon_payment_account('bank')[:2]), ('bank', 'DBBL', '1471510012345'))

    def test_excel_with_problems_can_be_uploaded_again(self):
        upload = self.upload([self.row(name='Rahima', gross='abc', card='00123'), self.row(name='Karim')])
        content = upload._get_problem_file()
        sheet = openpyxl.load_workbook(io.BytesIO(content))['Employees']
        header = [cell.value for cell in sheet[1]]
        self.assertEqual(sheet.max_row, 2, 'only the row with a problem')
        self.assertIn('Gross Salary', sheet.cell(2, 2).value)
        gross = sheet.cell(2, header.index('Gross Salary *') + 1)
        self.assertTrue(gross.comment and gross.fill.fgColor.rgb.endswith('F8CBAD'))
        gross.value = 13000
        output = io.BytesIO()
        sheet.parent.save(output)
        again = self.Upload.browse(self.Upload.upload_file('fixed.xlsx', base64.b64encode(output.getvalue()).decode()))
        self.assertEqual(self.run_all(again, 'check_next_rows', 'waiting')['ready'], 1)
        self.assertEqual(again.line_ids._get_cell(again._get_positions(), 'barcode'), '00123')

    def test_template_and_csv(self):
        workbook = openpyxl.load_workbook(io.BytesIO(self.Upload._get_template_file()))
        headers = [cell.value for cell in workbook['Employees'][1]]
        self.assertEqual(len(match_headers(headers)), len(COLUMNS))
        guide = {row[0]: row[3] for row in workbook['How to fill'].iter_rows(min_row=2, values_only=True)}
        output = io.StringIO()
        csv.writer(output).writerows([headers, [guide[header.replace(' *', '')] for header in headers]])
        upload = self.Upload.browse(self.Upload.upload_file('list.csv', base64.b64encode(output.getvalue().encode()).decode()))
        upload.check_next_rows()
        columns = {problem['column'] for problem in upload.line_ids.problems}
        self.assertLessEqual(columns, {'department_id', 'job_id', 'default_shift_id'}, 'every example of the guide is a correct value')

    def test_example_sheet(self):
        content = self.Upload._get_template_file()
        with self.assertRaises(UserError, msg='the examples are never uploaded as employees'):
            self.Upload.upload_file('Employee List.xlsx', base64.b64encode(content).decode())
        rows = list(openpyxl.load_workbook(io.BytesIO(content))['Example'].iter_rows(min_row=3, values_only=True))
        for name in ('Sewing', 'Cutting', 'Accounts'):
            self.env['hr.department'].create({'name': name})
        for name in ('Junior Operator', 'Accounts Officer'):
            self.env['hr.job'].create({'name': name})
        self.Employee.search([('barcode', 'like', '000123')]).barcode = False
        upload = self.upload(rows[1:], headers=rows[0])
        self.assertEqual(upload._get_counts()['ready'], 4, upload.line_ids.mapped('problems'))

    def test_unreadable_files(self):
        for name, content in (
            ('old.xls', b'\xd0\xcf\x11\xe0' + b'0' * 50), ('broken.xlsx', b'PK\x03\x04broken'), ('photo.jpg', b'\xff\xd8\xff'),
            ('empty.xlsx', b''), ('header.xlsx', make_xlsx([self.HEADERS]))):
            with self.assertRaises(UserError, msg=name):
                self.Upload.upload_file(name, base64.b64encode(content).decode())

    def test_only_hr_manager(self):
        officer = new_test_user(self.env, 'upload_officer', 'hr.group_hr_user')
        upload = self.upload([self.row()])
        with self.assertRaises(AccessError):
            self.Upload.with_user(officer).upload_file('list.xlsx', '')
        with self.assertRaises(AccessError):
            self.Upload.with_user(officer)._get_template_file()
        with self.assertRaises(AccessError):
            upload.with_user(officer).get_result()
        manager = new_test_user(self.env, 'upload_manager', 'hr.group_hr_manager')
        upload = self.Upload.with_user(manager).browse(self.Upload.with_user(manager).upload_file(
            'list.xlsx', base64.b64encode(make_xlsx([[*self.HEADERS, 'Bank A/C No'], [*self.row(code='W-88888', card='T7'), '123456789']])).decode()))
        self.run_all(upload, 'check_next_rows', 'waiting')
        self.assertEqual(self.save(upload)['saved'], 1, 'the manager needs no other right')
