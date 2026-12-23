from . import models


def _post_init_hook(env):
    """A new database starts in UTC: put Bangladeshi companies in Dhaka time.

    Punch times and shift hours are read in the company time zone.
    """
    env['res.company'].search([])._srijon_set_dhaka_time()
