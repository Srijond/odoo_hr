from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    name_bn = fields.Char(string='Name (Bangla)', tracking=True)
    father_name = fields.Char(string="Father's Name", tracking=True)
    mother_name = fields.Char(string="Mother's Name", tracking=True)
    religion = fields.Selection(
        [
            ('islam', 'Islam'),
            ('hinduism', 'Hinduism'),
            ('christianity', 'Christianity'),
            ('buddhism', 'Buddhism'),
            ('other', 'Other'),
        ],
        string='Religion',
        tracking=True,
    )
    etin = fields.Char(string='e-TIN', groups='hr.group_hr_user', tracking=True)
    birth_certificate_no = fields.Char(string='Birth Certificate No.')
    birth_district = fields.Char(string='Birth District')
    blood_group = fields.Selection(
        [
            ('A+', 'A+'), ('A-', 'A-'),
            ('B+', 'B+'), ('B-', 'B-'),
            ('AB+', 'AB+'), ('AB-', 'AB-'),
            ('O+', 'O+'), ('O-', 'O-'),
        ],
        string='Blood Group',
    )
