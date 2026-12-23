from odoo import models


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _srijon_set_dhaka_time(self):
        bangladesh = self.env.ref('base.bd')
        for company in self.filtered(lambda c: c.tz in (False, 'UTC') and c.country_id in (bangladesh, self.env['res.country'])):
            company.tz = 'Asia/Dhaka'
            versions = self.env['hr.version'].sudo().with_context(active_test=False).search([
                ('company_id', '=', company.id), ('tz', '=', 'UTC')])
            if versions:
                versions.write({'tz': 'Asia/Dhaka'})

    def _srijon_friday_off_calendar(self):
        """48 hours a week, Saturday to Thursday, Friday off."""
        self.ensure_one()
        name = self.env._('Factory 48 hours/week (Friday Off)')
        calendar = self.env['resource.calendar'].search([('company_id', '=', self.id), ('name', '=', name)], limit=1)
        return calendar or self.env['resource.calendar'].create({
            'name': name,
            'company_id': self.id,
            'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'dayofweek': day, 'hour_from': start, 'hour_to': end})
                for day in ('5', '6', '0', '1', '2', '3') for start, end in ((8.0, 13.0), (14.0, 17.0))
            ],
        })
