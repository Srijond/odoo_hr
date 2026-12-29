"""The columns of the employee sheet, and how the headers of any other sheet are matched to them."""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

# Headers our own files add. They are never read back.
IGNORED_HEADERS = {'row', 'what to fix'}
FUZZY_HEADER_RATIO = 0.85


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    kind: str  # text, code, digits, name, phone, amount, date, yesno, selection or record
    aliases: tuple = ()  # most specific first
    required: bool = False
    fill_only: bool = False  # an upload fills this field when empty, but never changes it
    can_create: bool = False
    help: str = ''
    example: str = ''


COLUMNS = (
    Column('employee_code', 'Employee Code', 'code', ('employee id', 'emp id', 'emp code', 'employee no', 'id no', 'worker id', 'code', 'id', 'আইডি'),
           help='Leave empty to let the system give the next code.', example='W-00125'),
    Column('name', 'Employee Name', 'name', ('name', 'full name', 'worker name', 'emp name', 'name english', 'নাম'),
           required=True, help='Name in English.', example='Rahima Khatun'),
    Column('name_bn', 'Name (Bangla)', 'name', ('bangla name', 'name in bangla', 'বাংলা নাম'),
           help='Name in Bangla, for ID card and pay slip.', example='রহিমা খাতুন'),
    Column('barcode', 'Card No', 'code', ('badge id', 'badge', 'punch card', 'punch card no', 'card number', 'proximity no', 'rfid', 'কার্ড নং'),
           help='The number the attendance machine sends.', example='00012345'),
    Column('employee_type_id', 'Employee Type', 'record', ('type', 'category', 'worker staff'),
           required=True, fill_only=True, help='Choose from the list.', example='Worker'),
    Column('department_id', 'Department', 'record', ('dept', 'department line', 'section', 'line', 'line no', 'floor', 'বিভাগ', 'সেকশন'),
           fill_only=True, can_create=True, help='Choose from the list. A new one can be created while uploading.', example='Sewing'),
    Column('job_id', 'Designation', 'record', ('job', 'job position', 'job title', 'position', 'post', 'পদবী', 'পদবি'),
           fill_only=True, can_create=True, help='Choose from the list. A new one can be created while uploading.', example='Junior Operator'),
    Column('grade_id', 'Grade', 'record', ('pay grade', 'grade no', 'salary grade', 'গ্রেড'),
           fill_only=True, help='Choose from the list.', example='Grade 4'),
    Column('default_shift_id', 'Shift', 'record', ('default shift', 'shift name', 'শিফট'),
           fill_only=True, help='Choose from the list.', example='General Shift (08:00 - 17:00)'),
    Column('contract_date_start', 'Joining Date', 'date', ('date of joining', 'doj', 'join date', 'contract start date', 'appointment date', 'যোগদানের তারিখ'),
           required=True, fill_only=True, help='Day first: day-month-year.', example='25-01-2025'),
    Column('gross_wage', 'Gross Salary', 'amount', ('gross', 'gross wage', 'total salary', 'salary', 'মোট বেতন', 'বেতন'),
           required=True, fill_only=True, help='Monthly gross in taka.', example='13550'),
    Column('is_ot_eligible', 'OT Allowed', 'yesno', ('ot eligible', 'ot', 'overtime'),
           fill_only=True, help='Yes or No. Empty means Yes.', example='Yes'),
    Column('payment_method', 'Pay By', 'selection', ('payment method', 'payment mode', 'payment type', 'pay mode'),
           help='Cash, Bank Transfer or Mobile Banking (MFS).', example='Mobile Banking (MFS)'),
    Column('mfs_provider_id', 'Mobile Banking Name', 'record', ('mfs provider', 'mfs', 'wallet type', 'mobile banking'),
           help='Choose from the list.', example='bKash'),
    Column('mfs_account_no', 'Mobile Banking No', 'phone', ('mfs account wallet no', 'mfs account no', 'mfs no', 'wallet no', 'bkash no', 'bkash number', 'nagad no', 'rocket no', 'bkash'),
           help='The wallet number.', example='01712345678'),
    Column('bank_name', 'Bank Name', 'text', ('bank',), fill_only=True, example='Dutch-Bangla Bank'),
    Column('bank_account', 'Bank Account No', 'code', ('account no', 'account number', 'bank account', 'bank ac no', 'a c no', 'ac no'),
           fill_only=True, help='Keep the cell as Text, so Excel does not change long numbers.', example='1471510012345'),
    Column('sex', 'Gender', 'selection', ('sex', 'লিঙ্গ'), help='Male or Female.', example='Female'),
    Column('birthday', 'Date of Birth', 'date', ('dob', 'birthday', 'birth date', 'জন্ম তারিখ'), help='Day first: day-month-year.', example='20-05-1998'),
    Column('identification_id', 'NID No', 'digits', ('nid', 'national id', 'national id no', 'nid number', 'identification no', 'জাতীয় পরিচয়পত্র'),
           help='10, 13 or 17 digits. Keep the cell as Text.', example='1998123456789'),
    Column('birth_certificate_no', 'Birth Certificate No', 'digits', ('birth certificate', 'birth reg no', 'birth registration no'), example='19982692512345678'),
    Column('father_name', "Father's Name", 'name', ('father', 'father name', 'fathers name', 'পিতার নাম'), example='Abdul Karim'),
    Column('mother_name', "Mother's Name", 'name', ('mother', 'mother name', 'mothers name', 'মাতার নাম'), example='Amena Begum'),
    Column('marital', 'Marital Status', 'selection', ('married', 'marital'), help='Single, Married, Widower or Divorced.', example='Married'),
    Column('religion', 'Religion', 'selection', ('ধর্ম',), help='Islam, Hinduism, Christianity, Buddhism or Other.', example='Islam'),
    Column('blood_group', 'Blood Group', 'selection', ('blood', 'রক্তের গ্রুপ'), example='B+'),
    Column('private_phone', 'Mobile No', 'phone', ('mobile', 'phone', 'phone no', 'contact no', 'cell no', 'private phone', 'মোবাইল'), example='01712345678'),
    Column('emergency_contact', 'Emergency Contact Name', 'name', ('emergency contact', 'nominee name'), example='Abdul Karim'),
    Column('emergency_phone', 'Emergency Phone', 'phone', ('emergency contact no', 'emergency mobile', 'emergency no'), example='01812345678'),
    Column('private_street', 'Address', 'text', ('present address', 'permanent address', 'private street', 'ঠিকানা'), example='Vill: Kashimpur, Gazipur'),
    Column('birth_district', 'Home District', 'text', ('district', 'birth district', 'জেলা'), example='Mymensingh'),
    Column('etin', 'e-TIN', 'digits', ('tin', 'tin no', 'etin no'), example='123456789012'),
)
COLUMN_BY_KEY = {column.key: column for column in COLUMNS}

# The "Example" sheet of the template: paid in cash, by wallet, by bank, and only the columns that must be filled.
EXAMPLE_ROWS = (
    {
        'employee_code': 'W-00125', 'name': 'Rahima Khatun', 'name_bn': 'রহিমা খাতুন', 'barcode': '00012345', 'employee_type_id': 'Worker',
        'department_id': 'Sewing', 'job_id': 'Junior Operator', 'grade_id': 'Grade 4', 'default_shift_id': 'General Shift (08:00 - 17:00)',
        'contract_date_start': '25-01-2025', 'gross_wage': '14500', 'is_ot_eligible': 'Yes', 'payment_method': 'Cash', 'sex': 'Female',
        'birthday': '20-05-1998', 'identification_id': '1998123456789', 'father_name': 'Abdul Karim', 'mother_name': 'Amena Begum',
        'marital': 'Married', 'religion': 'Islam', 'blood_group': 'B+', 'private_phone': '01712345678', 'emergency_contact': 'Abdul Karim',
        'emergency_phone': '01812345678', 'private_street': 'Vill: Kashimpur, Gazipur', 'birth_district': 'Mymensingh',
    },
    {
        'name': 'Karim Mia', 'barcode': '00012346', 'employee_type_id': 'Worker', 'department_id': 'Cutting', 'contract_date_start': '01-03-2025',
        'gross_wage': '14500', 'payment_method': 'Mobile Banking (MFS)', 'mfs_provider_id': 'bKash', 'mfs_account_no': '01912345678',
        'sex': 'Male', 'birthday': '02-11-1995', 'private_phone': '01912345678',
    },
    {
        'name': 'Nasrin Sultana', 'barcode': '00012347', 'employee_type_id': 'Staff', 'department_id': 'Accounts', 'job_id': 'Accounts Officer',
        'contract_date_start': '10-06-2024', 'gross_wage': '35000', 'is_ot_eligible': 'No', 'payment_method': 'Bank Transfer',
        'bank_name': 'Dutch-Bangla Bank', 'bank_account': '1471510012345', 'sex': 'Female', 'birthday': '15-08-1992',
    },
    {'name': 'Jamal Uddin', 'employee_type_id': 'Worker', 'contract_date_start': '05-07-2025', 'gross_wage': '14500'},
)


def match_key(text):
    """Same key for 'Sewing-Line 1' and 'SEWING LINE  1', and for 'D.O.B' and 'dob'."""
    return re.sub(r'[\s\-_/&,()*:#]+', ' ', re.sub(r"['’.]", '', str(text)).casefold()).strip()


def match_headers(headers):
    """``{column key: position in the file}``. Each header and each column is used once."""
    keys = [match_key(header) for header in headers]
    short_keys = [match_key(re.sub(r'\(.*?\)', '', str(header))) for header in headers]
    names = {column.key: [match_key(column.label), *map(match_key, column.aliases)] for column in COLUMNS}
    matches, free = {}, {i for i, key in enumerate(keys) if key and key not in IGNORED_HEADERS}

    def use(column_key, position):
        matches[column_key] = position
        free.discard(position)

    for candidates in (keys, short_keys):
        # The label of a column wins over an alias of another one: rank 0 first.
        found = sorted(
            (names[column.key].index(candidates[position]), position, column.key)
            for position in free for column in COLUMNS if candidates[position] in names[column.key])
        for _rank, position, column_key in found:
            if column_key not in matches and position in free:
                use(column_key, position)

    similar = sorted((
        (SequenceMatcher(None, keys[position], name).ratio(), position, column.key)
        for position in free for column in COLUMNS if column.key not in matches
        for name in names[column.key] if len(name) > 4), reverse=True)
    for ratio, position, column_key in similar:
        if ratio >= FUZZY_HEADER_RATIO and column_key not in matches and position in free:
            use(column_key, position)
    return matches
