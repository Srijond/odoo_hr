import calendar
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import AccessError


class SrijonHrDashboard(models.AbstractModel):
    _name = 'srijon.hr.dashboard'
    _description = 'Srijon Executive HR Dashboard Service'

    @staticmethod
    def _month_bounds(year, month):
        last_day = calendar.monthrange(year, month)[1]
        return date(year, month, 1), date(year, month, last_day)

    @staticmethod
    def _add_months(d, n):
        idx = d.year * 12 + (d.month - 1) + n
        year, month = divmod(idx, 12)
        return date(year, month + 1, 1)

    @api.model
    def get_dashboard_data(self, month=False, department_id=False):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(self.env._('Only HR can open the HR dashboard.'))
        today = fields.Date.context_today(self)
        if month:
            try:
                y, m = str(month).split('-')
                cur_start, cur_end = self._month_bounds(int(y), int(m))
            except (ValueError, TypeError):
                cur_start, cur_end = self._month_bounds(today.year, today.month)
        else:
            cur_start, cur_end = self._month_bounds(today.year, today.month)

        prev_anchor = self._add_months(cur_start, -1)
        prev_start, prev_end = self._month_bounds(prev_anchor.year, prev_anchor.month)

        emp_domain = [('active', '=', True)]
        dept_id = int(department_id) if department_id else False
        if dept_id:
            emp_domain.append(('department_id', 'child_of', dept_id))

        employees = self.env['hr.employee'].search(emp_domain)
        emp_ids = employees.ids

        total_employees = len(employees)
        new_hires = len(employees.filtered(
            lambda e: (e.contract_date_start and cur_start <= e.contract_date_start <= cur_end)
            or (not e.contract_date_start and e.create_date and cur_start <= e.create_date.date() <= cur_end)
        ))
        held_up_count = len(employees.filtered(lambda e: e.salary_held_up))

        # Attendance metrics for selected month
        day_domain = [('date', '>=', cur_start), ('date', '<=', cur_end)]
        if emp_ids:
            day_domain.append(('employee_id', 'in', emp_ids))
        day_counts, total_ot_hours = {}, 0.0
        if emp_ids:
            for status, count, ot_hours in self.env['srijon.attendance.day']._read_group(day_domain, ['status'], ['__count', 'ot_hours:sum']):
                day_counts[status] = count
                total_ot_hours += ot_hours
        total_ot_hours = round(total_ot_hours, 2)
        late_days = day_counts.get('late', 0)
        present_days = day_counts.get('present', 0) + late_days
        absent_days = day_counts.get('absent', 0)
        total_working = present_days + absent_days
        attendance_rate = round((present_days * 100.0 / total_working), 1) if total_working else 0.0

        # Pending adjustments
        adj_domain = [('state', '=', 'submitted')]
        if emp_ids:
            adj_domain.append(('employee_id', 'in', emp_ids))
        pending_adjustments = self.env['srijon.attendance.adjustment'].search_count(adj_domain) if emp_ids else 0

        # Payroll totals for selected month
        slip_domain = [('date_from', '>=', cur_start), ('date_to', '<=', cur_end)]
        if emp_ids:
            slip_domain.append(('employee_id', 'in', emp_ids))
        slips = self.env['srijon.payslip'].search(slip_domain) if emp_ids else self.env['srijon.payslip']
        total_salary = round(sum(slips.mapped('net_amount')), 2)

        # Previous month salary for delta
        prev_slip_domain = [('date_from', '>=', prev_start), ('date_to', '<=', prev_end)]
        if emp_ids:
            prev_slip_domain.append(('employee_id', 'in', emp_ids))
        prev_slips = self.env['srijon.payslip'].search(prev_slip_domain) if emp_ids else self.env['srijon.payslip']
        prev_salary = round(sum(prev_slips.mapped('net_amount')), 2)

        # 6-month salary & headcount trend
        trend_labels = []
        trend_salary = []
        trend_headcount = []
        for i in range(5, -1, -1):
            ms = self._add_months(cur_start, -i)
            m_start, m_end = self._month_bounds(ms.year, ms.month)
            trend_labels.append(ms.strftime('%b %y'))
            m_slips = self.env['srijon.payslip'].search([
                ('date_from', '>=', m_start),
                ('date_to', '<=', m_end),
                ('employee_id', 'in', emp_ids),
            ]) if emp_ids else self.env['srijon.payslip']
            trend_salary.append(round(sum(m_slips.mapped('net_amount')), 2))
            hc = len(employees.filtered(
                lambda e: (e.contract_date_start or (e.create_date.date() if e.create_date else m_end)) <= m_end
            ))
            trend_headcount.append(hc)

        max_trend_salary = max(trend_salary) if any(trend_salary) else 1.0

        # Department distribution
        dept_counts = {}
        for emp in employees:
            dname = emp.department_id.name if emp.department_id else 'Unassigned'
            dept_counts[dname] = dept_counts.get(dname, 0) + 1
        max_dept = max(dept_counts.values()) if dept_counts else 1
        dept_distribution = [
            {'name': name, 'count': cnt, 'pct': round(cnt * 100.0 / max_dept, 1)}
            for name, cnt in sorted(dept_counts.items(), key=lambda x: -x[1])[:8]
        ]

        # Age groups
        age_buckets = {'< 25': 0, '25 - 34': 0, '35 - 44': 0, '45+': 0, 'Unknown': 0}
        for emp in employees:
            if not emp.birthday:
                age_buckets['Unknown'] += 1
                continue
            age = cur_end.year - emp.birthday.year - ((cur_end.month, cur_end.day) < (emp.birthday.month, emp.birthday.day))
            if age < 25:
                age_buckets['< 25'] += 1
            elif age <= 34:
                age_buckets['25 - 34'] += 1
            elif age <= 44:
                age_buckets['35 - 44'] += 1
            else:
                age_buckets['45+'] += 1
        age_groups = [
            {'label': k, 'count': v, 'pct': round(v * 100.0 / max(total_employees, 1), 1)}
            for k, v in age_buckets.items() if v > 0 or k != 'Unknown'
        ]

        # Service length
        svc_buckets = {'< 6m': 0, '6 - 12m': 0, '1 - 3y': 0, '3y+': 0}
        for emp in employees:
            sd = emp.contract_date_start or (emp.create_date.date() if emp.create_date else cur_end)
            months = max(0, (cur_end.year - sd.year) * 12 + (cur_end.month - sd.month))
            if months < 6:
                svc_buckets['< 6m'] += 1
            elif months < 12:
                svc_buckets['6 - 12m'] += 1
            elif months < 36:
                svc_buckets['1 - 3y'] += 1
            else:
                svc_buckets['3y+'] += 1
        service_lengths = [
            {'label': k, 'count': v, 'pct': round(v * 100.0 / max(total_employees, 1), 1)}
            for k, v in svc_buckets.items()
        ]

        # Eligibility table (matching PrismERP BONUS_FLAGS style)
        eligibility = [
            {'label': 'Attendance Bonus', 'count': len(employees.filtered(lambda e: e.is_attendance_bonus))},
            {'label': 'Night Bill', 'count': len(employees.filtered(lambda e: e.is_nightbill))},
            {'label': 'Tiffin Bill', 'count': len(employees.filtered(lambda e: e.is_tiffinbill))},
            {'label': 'OT Eligible', 'count': len(employees.filtered(lambda e: e.is_ot_eligible))},
        ]
        for row in eligibility:
            row['pct'] = round(row['count'] * 100.0 / max(total_employees, 1), 1)

        departments = sorted(
            [
                {'id': d.id, 'name': d.complete_name or d.name}
                for d in self.env['hr.department'].search([])
            ],
            key=lambda x: x['name'],
        )

        return {
            'meta': {
                'month': cur_start.strftime('%Y-%m'),
                'month_label': cur_start.strftime('%B %Y'),
                'generated_at': fields.Datetime.now().strftime('%d %b %Y %I:%M %p'),
            },
            'departments': departments,
            'kpis': {
                'total_employees': total_employees,
                'new_hires': new_hires,
                'attendance_rate': attendance_rate,
                'late_days': late_days,
                'absent_days': absent_days,
                'total_ot_hours': total_ot_hours,
                'total_salary': total_salary,
                'prev_salary': prev_salary,
                'pending_adjustments': pending_adjustments,
                'held_up_count': held_up_count,
            },
            'dept_distribution': dept_distribution,
            'trend': [
                {
                    'label': trend_labels[i],
                    'salary': trend_salary[i],
                    'salary_pct': round(trend_salary[i] * 100.0 / max_trend_salary, 1) if trend_salary[i] else 2.0,
                    'headcount': trend_headcount[i],
                }
                for i in range(6)
            ],
            'age_groups': age_groups,
            'service_lengths': service_lengths,
            'eligibility': eligibility,
        }
