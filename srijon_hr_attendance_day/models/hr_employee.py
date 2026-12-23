from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    attendance_exempt = fields.Boolean(
        string='No Punch Required',
        tracking=True,
        help='Counted present on every working day without punches (e.g. senior management).',
    )

    def _srijon_employed_between(self, date_from, date_to):
        """Employees with at least one day of service in the period.

        Archived employees are kept only when their last working day is known, otherwise nobody
        can tell whether they worked in the period.
        """
        result = self.browse()
        for employee in self.sudo():
            versions = employee.with_context(active_test=False).version_ids
            version = versions.filtered(lambda v: v.date_version <= date_to)[-1:] or versions[:1]
            start = version.contract_date_start
            ends = [d for d in (version.contract_date_end, version.departure_date) if d]
            if not employee.active and not ends:
                continue
            if (not start or start <= date_to) and (not ends or min(ends) >= date_from):
                result |= employee
        return self.browse(result.ids)
