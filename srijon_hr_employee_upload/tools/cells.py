"""Turn one Excel cell, as people really type it, into a clean value or into a problem they can understand."""
import re
from datetime import date, datetime, timedelta

BANGLA_DIGITS = str.maketrans('০১২৩৪৫৬৭৮৯', '0123456789')
EXCEL_ERRORS = ('#N/A', '#REF!', '#VALUE!', '#NAME?', '#DIV/0!', '#NUM!', '#NULL!')
EXCEL_EXACT_DIGITS = 15  # Excel replaces every digit after the 15th by 0
EXCEL_FIRST_DAY = date(1899, 12, 30)
EXCEL_DAYS = range(7000, 80000)  # 1919 to 2119
DATE_FORMATS = ('%d-%m-%Y', '%d-%m-%y', '%Y-%m-%d', '%d-%b-%Y', '%d-%b-%y', '%d-%B-%Y', '%d-%B-%y', '%b-%d-%Y', '%B-%d-%Y')
AMOUNT = re.compile(r'\d+(\.\d+)?|\d{1,3}(,\d{2,3})*,\d{3}(\.\d+)?')
YES = {'yes', 'y', 'true', '1', 'হ্যাঁ'}
NO = {'no', 'n', 'false', '0', 'না'}


class CellProblem(Exception):
    """What is wrong with a cell, how to fix it, and values that would be right."""

    def __init__(self, message, fix='', suggestions=()):
        super().__init__(message)
        self.message, self.fix, self.suggestions = message, fix, list(suggestions)


def cell_text(value):
    """The cell as the user sees it, without the spaces nobody sees."""
    if value is None or value is False:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return ' '.join(str(value).replace('\u200b', '').replace('\ufeff', '').split())


def read_text(env, value):
    text = cell_text(value)
    if text.upper() in EXCEL_ERRORS:
        raise CellProblem(
            env._('The Excel formula in this cell is broken.'),
            env._('Type the value itself instead of the formula.'))
    return text


def read_code(env, value):
    """Codes and account numbers: Excel must not have changed their digits."""
    text = read_text(env, value).translate(BANGLA_DIGITS)
    too_long = isinstance(value, (int, float)) and len(str(abs(int(value)))) > EXCEL_EXACT_DIGITS
    if too_long or re.fullmatch(r'\d(\.\d+)?E\+\d+', text, re.IGNORECASE):
        raise CellProblem(
            env._('Excel has changed the last digits of this long number.'),
            env._('Type the number again from the paper. In Excel, first set the cell format to Text.'))
    return text


def read_digits(env, value):
    text = re.sub(r'[\s-]', '', read_code(env, value))
    if not text.isdigit():
        raise CellProblem(env._('This must contain digits only.'), env._('Remove the letters and signs.'))
    return text


def read_amount(env, value):
    text = read_text(env, value).translate(BANGLA_DIGITS)
    number = re.sub(r'৳|/[-=]|\b(tk|bdt|taka)\b\.?|\s', '', text, flags=re.IGNORECASE)
    if not AMOUNT.fullmatch(number):
        guess = number.translate(str.maketrans('OoIl', '0011'))
        raise CellProblem(
            env._('This is not a correct amount.'), env._('Write digits only, for example 13550.'),
            [guess] if AMOUNT.fullmatch(guess) else [])
    return float(number.replace(',', ''))


def read_date(env, value, past_only=False):
    """Day first, as written in Bangladesh. Returns a date."""
    text = read_text(env, value).translate(BANGLA_DIGITS)
    number = float(text) if re.fullmatch(r'\d{4,5}(\.\d+)?', text) else None
    if number and int(number) in EXCEL_DAYS:
        return EXCEL_FIRST_DAY + timedelta(days=int(number))
    text = re.sub(r'[T ]\d{1,2}:\d{2}.*$', '', text)
    parts = re.sub(r'[\s/.,-]+', '-', re.sub(r'(?<=\d)(st|nd|rd|th)\b', '', text, flags=re.IGNORECASE)).strip('-')
    for date_format in DATE_FORMATS:
        try:
            result = datetime.strptime(parts, date_format).date()
        except ValueError:
            continue
        if past_only and result > date.today() and '%y' in date_format:
            result = result.replace(year=result.year - 100)
        return result
    try:
        month_first = [datetime.strptime(parts, '%m-%d-%Y').strftime('%d-%m-%Y')]
    except ValueError:
        month_first = []
    raise CellProblem(
        env._('This is not a correct date.'), env._('Write the day first: day-month-year, for example 25-01-2025.'), month_first)


def read_phone(env, value):
    """``(phone, corrected)``: a Bangladeshi mobile number as 01XXXXXXXXX, or a foreign number starting with +."""
    text = read_code(env, value)
    number = re.sub(r'[\s\-().]', '', text)
    if number.startswith('+') and not number.startswith('+880') and number[1:].isdigit() and 8 <= len(number) <= 16:
        return number, False
    digits = re.sub(r'^(\+?880|00880)(?=0?1)', '', number)
    if re.fullmatch(r'1[3-9]\d{8,9}', digits):
        digits = '0' + digits
    # Rocket wallets have one extra digit at the end.
    if not re.fullmatch(r'01[3-9]\d{8,9}', digits):
        if digits.isdigit():
            raise CellProblem(
                env._('This mobile number has %s digits, or starts wrongly.', len(digits)),
                env._('A mobile number has 11 digits and starts with 013 to 019, for example 01712345678.'))
        raise CellProblem(env._('This is not a mobile number.'), env._('Write one number with 11 digits, for example 01712345678.'))
    return digits, digits != text


def read_yes_no(env, value):
    text = read_text(env, value).casefold()
    if text not in YES | NO:
        raise CellProblem(env._('This must be Yes or No.'), env._('Choose Yes or No.'), ['Yes', 'No'])
    return text in YES
