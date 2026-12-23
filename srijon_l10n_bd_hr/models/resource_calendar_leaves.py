import csv
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from odoo import api, models
from odoo.tools.misc import file_open


class ResourceCalendarLeaves(models.Model):
    _inherit = 'resource.calendar.leaves'

    @api.model
    def _srijon_bd_holidays(self, start_date, end_date):
        """Government holidays as ``{date: name}``. Hill-district-only holidays are not in the file."""
        holidays = {}
        with file_open('srijon_l10n_bd_hr/data/public_holidays_bd.csv') as csv_file:
            for row in csv.DictReader(csv_file):
                day = date.fromisoformat(row['date'])
                if start_date <= day <= end_date:
                    holidays[day] = ' / '.join(filter(None, [holidays.get(day), row['holiday']]))
        return holidays

    @api.model
    def _srijon_holiday_vals(self, company, day, name):
        tz = ZoneInfo(company.tz or 'UTC')
        return {
            'name': name,
            'date_from': datetime.combine(day, time.min, tz).astimezone(UTC).replace(tzinfo=None),
            'date_to': datetime.combine(day, time.max.replace(microsecond=0), tz).astimezone(UTC).replace(tzinfo=None),
            'company_id': company.id,
            'calendar_id': False,
        }

    def _prepare_public_holidays_data(self, start_date, end_date):
        """Odoo ships no list for Bangladesh: add ours to the standard "Load Public Holidays" wizard."""
        result = super()._prepare_public_holidays_data(start_date, end_date)
        for company in self.env.companies.filtered(lambda c: c.country_code == 'BD'):
            holidays = self._srijon_bd_holidays(start_date, end_date)
            if not holidays:
                continue
            result['companies_without_public_holidays'] -= company
            existing = self.search([
                ('company_id', '=', company.id), ('resource_id', '=', False),
                ('date_from', '<=', datetime.combine(end_date, time.max)), ('date_to', '>=', datetime.combine(start_date, time.min)),
            ])
            values = [self._srijon_holiday_vals(company, day, name) for day, name in holidays.items()]
            values = [v for v in values if not any(
                e.date_from <= v['date_to'] and e.date_to >= v['date_from'] for e in existing)]
            if values:
                result['prepared_public_holidays'][company.id] = values
            else:
                result['companies_with_all_existing_holidays'] |= company
        return result
