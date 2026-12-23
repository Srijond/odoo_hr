from odoo import api, models


class SrijonAttendanceDay(models.Model):
    _inherit = 'srijon.attendance.day'

    @api.model
    def _get_ot_limit(self, version, shift):
        """The limit of the line / section replaces the shift limit when it is set."""
        return version.department_id.daily_ot_limit or super()._get_ot_limit(version, shift)
