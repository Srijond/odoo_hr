from odoo import fields, models


class SrijonNightBillConfig(models.Model):
    _name = 'srijon.night.bill.config'
    _description = 'Night Bill Configuration'

    shift_id = fields.Many2one('srijon.hr.shift', string='Shift', required=True)
    min_hours = fields.Float(string='Minimum Hours', default=6.0)
    amount = fields.Float(string='Rate Per Night', default=50.0)
    active = fields.Boolean(default=True)


class SrijonTiffinBillConfig(models.Model):
    _name = 'srijon.tiffin.bill.config'
    _description = 'Tiffin Bill Configuration'

    shift_id = fields.Many2one('srijon.hr.shift', string='Shift', required=True)
    min_hours = fields.Float(string='Minimum Hours', default=10.0)
    amount = fields.Float(string='Rate Per Day', default=30.0)
    active = fields.Boolean(default=True)


class SrijonShiftAllowanceConfig(models.Model):
    _name = 'srijon.shift.allowance.config'
    _description = 'Shift Allowance Configuration'

    shift_id = fields.Many2one('srijon.hr.shift', string='Shift', required=True)
    job_id = fields.Many2one('hr.job', string='Designation')
    amount = fields.Float(string='Allowance per Day', default=0.0)
    active = fields.Boolean(default=True)
