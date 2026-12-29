from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Odoo offers only the leave types of the company's country when that country has any."""
    env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True})
    for code in ('cl', 'sl', 'el', 'ml', 'lwp'):
        leave_type = env.ref(f'srijon_l10n_bd_hr.bd_leave_type_{code}', raise_if_not_found=False)
        if leave_type and not leave_type.country_id:
            leave_type.country_id = env.ref('base.bd')
