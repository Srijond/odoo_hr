from odoo.tests import new_test_user

ROLES = (
    'merchandiser', 'commercial_officer', 'commercial_manager', 'accounts',
    'store', 'payroll_officer', 'payroll_manager', 'auditor',
)


def create_role_users(env):
    """One user per factory role: ``{role: user}``."""
    return {
        role: new_test_user(env, f'role_{role}', groups=f'srijon_factory_roles.role_{role}')
        for role in ROLES
    }
