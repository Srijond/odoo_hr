from odoo import models


class SrijonPayslip(models.Model):
    _inherit = 'srijon.payslip'

    def _get_extra_localdict(self, days):
        return {**super()._get_extra_localdict(days), 'allowance': self._get_day_allowances(days)}

    def _get_day_allowances(self, days):
        """Night bill, tiffin bill and shift allowance, earned day by day from shift, hours and designation.

        The configuration of the shift decides. Without one the default rate of the HR settings is
        used: any night shift day for the night bill, 10 hours at work for the tiffin bill.
        """
        self.ensure_one()
        params = self.env['ir.config_parameter'].sudo()
        configs = {}
        for key, model in (('night', 'srijon.night.bill.config'), ('tiffin', 'srijon.tiffin.bill.config'), ('shift', 'srijon.shift.allowance.config')):
            configs[key] = self.env[model].search([]).grouped('shift_id')
        night_rate = params.get_float('srijon_hr.night_bill_rate', 50.0)
        tiffin_rate = params.get_float('srijon_hr.tiffin_bill_rate', 30.0)
        result = {'NIGHT': 0.0, 'TIFFIN': 0.0, 'SHIFT': 0.0}
        for day in days:
            hours = day.worked_hours + day.ot_hours
            if not hours or day.status == 'odd_entry':
                continue
            night, tiffin = configs['night'].get(day.shift_id), configs['tiffin'].get(day.shift_id)
            if night:
                result['NIGHT'] += max((c.amount for c in night if hours >= c.min_hours), default=0.0)
            elif day.is_night_shift_day:
                result['NIGHT'] += night_rate
            if tiffin:
                result['TIFFIN'] += max((c.amount for c in tiffin if hours >= c.min_hours), default=0.0)
            elif hours >= 10.0:
                result['TIFFIN'] += tiffin_rate
            job = day.employee_id.sudo().job_id
            shift = configs['shift'].get(day.shift_id)
            if shift:
                match = shift.filtered(lambda c: c.job_id and c.job_id == job) or shift.filtered(lambda c: not c.job_id)
                result['SHIFT'] += match[:1].amount
        return result
