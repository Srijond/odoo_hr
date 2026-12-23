import hashlib
import logging
import re

from lxml import etree

from odoo import SUPERUSER_ID, api
from odoo.tools.misc import file_open

_logger = logging.getLogger(__name__)

# Formulas shipped with the first release (whitespace removed, md5).
SHIPPED = {
    'rule_rmg_basic': '56264f4ef5cb6becbda5a950d280d038',
    'rule_rmg_house_rent': '09dbc176cf4373f5727a4f763ed6771d',
    'rule_rmg_medical': '249ac123dac01a0299b4c33c1ef23e2a',
    'rule_rmg_transport': '476382db73cf4914a4b1032bcc709f9a',
    'rule_rmg_food': '5f12b9678251e0a16f9e1a1f590935dc',
    'rule_rmg_ot': '16687a0cc44edd793cfcae39cb12d6eb',
    'rule_rmg_att_bonus': '9f98a350be1459c7e57f96ce4b322393',
    'rule_rmg_night_bill': 'a6a4dd6f65318514570fe586963dac64',
    'rule_rmg_absent_ded': '7f759696b499811b1e048b51e476be7d',
    'rule_rmg_stamp': '90f1f74ad3c87b1f4d9cafccb5fd9734',
    'rule_rmg_net': '471dba9d4165fca117c5a15fb728d87d',
}


def _fingerprint(rule):
    text = rule.formula if rule.calculation_type == 'python' else f'{rule.percentage_base_code}*{rule.amount_percentage}'
    return hashlib.md5(re.sub(r'\s+', '', text or '').encode()).hexdigest()


def migrate(cr, version):
    """Rules are not updated by an upgrade, so that factories keep their changes. Replace the ones never changed."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    with file_open('srijon_hr_garments_payroll/data/srijon_garments_structure_data.xml', 'rb') as data:
        records = {node.get('id'): node for node in etree.parse(data).iter('record')}
    for xmlid, fingerprint in SHIPPED.items():
        rule = env.ref(f'srijon_hr_garments_payroll.{xmlid}', raise_if_not_found=False)
        if not rule:
            continue
        if _fingerprint(rule) != fingerprint:
            _logger.warning('Salary rule %s was customized: compare it with the new formula by hand.', rule.code)
            continue
        rule.write({'calculation_type': 'python', 'formula': records[xmlid].findtext("field[@name='formula']")})
