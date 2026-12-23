from odoo import SUPERUSER_ID, api

ENTITLEMENTS = {
    'cl': {'srijon_entitlement': 'yearly', 'srijon_annual_days': 10},
    'sl': {'srijon_entitlement': 'yearly', 'srijon_annual_days': 14},
    'el': {'srijon_entitlement': 'present', 'srijon_present_ratio': 14, 'srijon_min_service_months': 12, 'srijon_max_balance': 40},
    'ml': {'count_days_as': 'calendar', 'include_public_holidays_in_duration': True, 'srijon_include_off_days': True,
           'srijon_max_request_days': 120, 'srijon_max_requests': 2, 'srijon_min_service_months': 6},
    'lwp': {'amount_rate': 0.0},
}


def migrate(cr, version):
    """The first release created the leave types as working time, so they never counted as leave."""
    env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True})
    for code, vals in ENTITLEMENTS.items():
        leave_type = env.ref(f'srijon_l10n_bd_hr.bd_leave_type_{code}', raise_if_not_found=False)
        if leave_type:
            leave_type.write({**vals, 'count_as': 'absence'})
