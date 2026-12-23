from collections import defaultdict
from datetime import date

from odoo import api, fields, models
from odoo.tools import float_compare


class HrLeaveAllocation(models.Model):
    _inherit = 'hr.leave.allocation'

    srijon_auto = fields.Boolean(string='Automatic Entitlement', readonly=True, copy=False)
    srijon_opening_days = fields.Float(
        string='Opening Balance (Days)',
        help='Earned before the job cards of this system started (from the previous software).',
    )

    @api.model
    def _srijon_sync_allocations(self, employees=None, today=None):
        """Create the yearly allocations and refresh the earned leave ones.

        Earned leave is recomputed from the actual present days instead of accrued by events, so an
        attendance corrected later always ends up in the balance.
        """
        today = today or fields.Date.context_today(self)
        allocations = self.sudo().with_context(
            tracking_disable=True, mail_activity_automation_skip=True, mail_create_nosubscribe=True)
        types = self.env['hr.work.entry.type'].sudo().search([('srijon_entitlement', '!=', False)])
        if employees is None:
            employees = self.env['hr.employee'].search([])
        employees = employees.sudo().filtered('active')
        for leave_type in types:
            targets = employees
            if leave_type.country_id:
                targets = employees.filtered(lambda e: e.company_id.country_id == leave_type.country_id)
            if leave_type.srijon_entitlement == 'yearly':
                allocations._srijon_sync_yearly(leave_type, targets, today)
            else:
                allocations._srijon_sync_present(leave_type, targets, today)

    def _srijon_sync_yearly(self, leave_type, employees, today):
        year_start, year_end = date(today.year, 1, 1), date(today.year, 12, 31)
        # Any allocation of the year counts, so a manual one is never doubled.
        done = self.search([
            ('work_entry_type_id', '=', leave_type.id), ('state', '!=', 'refuse'),
            ('employee_id', 'in', employees.ids),
            ('date_from', '>=', year_start), ('date_from', '<=', year_end),
        ]).employee_id
        vals_list = []
        for employee in employees - done:
            start = year_start
            joined = employee._get_first_contract_date()
            if joined and joined > today:
                continue
            days = leave_type.srijon_annual_days
            if joined and joined > year_start:
                start = joined
                if leave_type.srijon_prorate_joiners:
                    share = ((year_end - joined).days + 1) / ((year_end - year_start).days + 1)
                    days = round(days * share * 2) / 2
            if days:
                vals_list.append({
                    'name': f'{leave_type.name} {today.year}',
                    'employee_id': employee.id,
                    'work_entry_type_id': leave_type.id,
                    'number_of_days': days,
                    'date_from': start,
                    'date_to': year_end,
                    'srijon_auto': True,
                })
        self.create(vals_list)._srijon_validate()

    def _srijon_sync_present(self, leave_type, employees, today):
        if not leave_type.srijon_present_ratio:
            return
        existing = self.search([
            ('work_entry_type_id', '=', leave_type.id), ('state', '=', 'validate'),
            ('srijon_auto', '=', True), ('employee_id', 'in', employees.ids)])
        by_employee = {a.employee_id: a for a in existing}
        present = defaultdict(float)
        for employee, count, half in self.env['srijon.attendance.day'].sudo()._read_group(
            [('employee_id', 'in', employees.ids), ('status', 'in', ('present', 'late')), ('date', '<=', today)],
            ['employee_id'], ['__count', 'leave_days:sum'],
        ):
            present[employee] = count - half
        vals_list = []
        for employee in employees:
            joined = employee._get_first_contract_date()
            if not joined or fields.Date.add(joined, months=leave_type.srijon_min_service_months) > today:
                continue
            allocation = by_employee.get(employee, self.browse())
            days = round(allocation.srijon_opening_days + present[employee] / leave_type.srijon_present_ratio, 2)
            if leave_type.srijon_max_balance:
                days = min(days, allocation.leaves_taken + leave_type.srijon_max_balance)
            if allocation:
                if float_compare(allocation.number_of_days, days, precision_digits=2):
                    allocation.number_of_days = days
            else:
                vals_list.append({
                    'name': leave_type.name,
                    'employee_id': employee.id,
                    'work_entry_type_id': leave_type.id,
                    'number_of_days': days,
                    'date_from': joined,
                    'srijon_auto': True,
                })
        self.create(vals_list)._srijon_validate()

    def _srijon_validate(self):
        self.filtered(lambda a: a.state != 'validate')._action_validate()
