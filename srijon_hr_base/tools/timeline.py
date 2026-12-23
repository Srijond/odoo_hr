from bisect import bisect_right


class VersionTimeline:
    """In-memory lookup of the ``hr.version`` in effect per employee and date.

    ``hr.employee._get_version()`` filters a recordset on every call, which is too slow for
    thousands of employees times 31 days. This loads all versions once.
    """

    def __init__(self, employees):
        self.employees = employees.sudo().with_context(active_test=False)
        self._dates = {}
        self._versions = {}
        versions = employees.env['hr.version'].sudo().with_context(active_test=False).search(
            [('employee_id', 'in', employees.ids)], order='date_version, id')
        by_employee = versions.grouped('employee_id')
        for employee in self.employees:
            recs = by_employee.get(employee, versions.browse())
            recs = recs.filtered('active') or recs
            self._dates[employee.id] = [v.date_version for v in recs]
            self._versions[employee.id] = list(recs)
        self._empty = versions.browse()

    def at(self, employee_id, date):
        versions = self._versions.get(employee_id)
        if not versions:
            return self._empty
        index = bisect_right(self._dates[employee_id], date) - 1
        return versions[max(index, 0)]

    def employed_on(self, employee_id, date):
        """False before joining, or after the contract end / last working day."""
        version = self.at(employee_id, date)
        if not version:
            return False
        if version.contract_date_start and date < version.contract_date_start:
            return False
        ends = [d for d in (version.contract_date_end, version.departure_date) if d]
        return not ends or date <= min(ends)
