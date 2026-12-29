from datetime import date

from odoo import Command
from odoo.tests import HttpCase, tagged

from odoo.addons.srijon_export_lc.tests.common import ExportLcCommon

from .common import ROLES, create_role_users

LC = {'orders', 'import', 'export'}
HR = {'hr', 'payroll'}
# Areas where the role can see every document. Single documents of other areas are listed below.
SEEN_AREAS = {
    'merchandiser': LC,
    'commercial_officer': LC,
    'commercial_manager': LC,
    'accounts': LC | {'accounts'},
    'store': set(),
    'payroll_officer': HR,
    'payroll_manager': HR,
    'auditor': LC | HR | {'accounts'},
}
# Personal data of employees stays with HR, the auditor sees it only as far as it is on the payslip.
NOT_SEEN_MODELS = {'auditor': {'hr.employee', 'hr.leave'}}


class RoleApiCase(HttpCase):
    """Log in as every role and call the server directly, like someone who goes around the screens."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.users = create_role_users(cls.env)

    def _call(self, model, method, *args, **kwargs):
        """Result of the call, or the name of the exception as ``{'error': name}``."""
        response = self.url_open('/web/dataset/call_kw', json={
            'jsonrpc': '2.0', 'method': 'call',
            'params': {'model': model, 'method': method, 'args': args, 'kwargs': kwargs},
        }).json()
        if 'error' in response:
            return {'error': response['error']['data']['name'].split('.')[-1]}
        return response['result']

    def _assert_stopped(self, role, model, method, *args, **kwargs):
        with self.subTest(role=role, model=model, method=method, args=args, context=kwargs.get('context')):
            result = self._call(model, method, *args, **kwargs)
            self.assertIsInstance(result, dict)
            self.assertIn(result.get('error'), ('AccessError', 'UserError'))


@tagged('post_install', '-at_install', 'srijon_factory_roles')
class TestRoleApiRead(RoleApiCase):

    def test_every_role_reads_only_its_documents(self):
        """Compare what the server really returns with the screen and with the table above."""
        documents = self.env['factory.document'].search([])
        for role in ROLES:
            self.authenticate(f'role_{role}', f'role_{role}')
            for document in documents:
                with self.subTest(role=role, document=document.name):
                    # Odoo shows the name of an employee to every colleague, but not the wage.
                    field = 'gross_wage' if document.model == 'hr.employee' else 'id'
                    result = self._call(document.model, 'search_read', [], [field], limit=1)
                    is_seen = isinstance(result, list)
                    line = self.users[role].access_line_ids.filtered(lambda line: line.document_id == document)
                    self.assertEqual(is_seen, line.can_read, 'the User Access page')
                    if document.model in NOT_SEEN_MODELS.get(role, ()):
                        self.assertFalse(is_seen)
                    elif document.area in SEEN_AREAS[role]:
                        self.assertTrue(is_seen)
                    elif document.area in {'import', 'export', 'payroll'}:
                        self.assertFalse(is_seen, 'a secret of another department')


@tagged('post_install', '-at_install', 'srijon_factory_roles')
class TestRoleApiDecisions(RoleApiCase, ExportLcCommon):

    def test_nobody_takes_the_decision_of_another_role(self):
        _pi, opened_lc = self._create_import_lc(actual_margin_paid=120000)
        _pi, submitted_lc = self._create_import_lc()
        submitted_lc.state = 'submitted'
        export_lc = self._create_export_lc()
        period = self.env['srijon.attendance.period'].create({
            'name': 'November', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30)})
        device = self.env['srijon.attendance.device'].create({'name': 'Gate', 'machine_id': 'ROLE-1'})
        run = self.env['srijon.payslip.run'].create({
            'name': 'November', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30)})
        manager_group = self.env.ref('lc_flow.group_lc_manager')
        forged = {'context': {
            'lc_workflow': True, 'srijon_payroll_workflow': True, 'srijon_period_action': True, 'su': True}}

        attacks = [
            ({'commercial_manager'}, 'lc.application', 'action_open', submitted_lc.ids),
            ({'commercial_manager'}, 'lc.application', 'action_cancel', submitted_lc.ids),
            ({'commercial_manager'}, 'lc.application', 'write', opened_lc.ids, {'state': 'closed'}),
            ({'commercial_manager'}, 'lc.application', 'write', opened_lc.ids, {'expiry_date': '2027-12-31'}),
            ({'accounts'}, 'lc.application', 'action_post_margin_charges', opened_lc.ids),
            ({'commercial_manager'}, 'export.lc', 'write', export_lc.ids, {'state': 'closed'}),
            ({'commercial_manager'}, 'export.lc', 'write', export_lc.ids, {'lc_amount': 1}),
            ({'commercial_manager'}, 'export.lc', 'action_close', export_lc.ids),
            ({'payroll_manager'}, 'srijon.attendance.period', 'action_lock', period.ids),
            (set(), 'srijon.attendance.period', 'write', period.ids, {'state': 'locked'}),
            ({'payroll_manager'}, 'srijon.attendance.device', 'action_generate_token', device.ids),
            ({'payroll_manager'}, 'srijon.attendance.device', 'read', device.ids, ['api_token']),
            ({'payroll_manager'}, 'srijon.payslip.run', 'action_confirm', run.ids),
            (set(), 'res.groups', 'write', manager_group.ids, {'name': 'Mine'}),
            (set(), 'ir.access', 'create', {
                'name': 'x', 'model_id': self.env['ir.model']._get_id('lc.application'), 'operation': 'crud'}),
            (set(), 'factory.role.log', 'search_read', []),
            (set(), 'factory.access.line', 'search_read', []),
        ]
        for role in ROLES:
            self.authenticate(f'role_{role}', f'role_{role}')
            self._assert_stopped(role, 'res.users', 'write', self.users[role].ids, {
                'group_ids': [Command.link(manager_group.id)]})
            for allowed_roles, model, method, *args in attacks:
                if role not in allowed_roles:
                    self._assert_stopped(role, model, method, *args, **forged)

        self.env.invalidate_all()
        self.assertEqual((opened_lc.state, submitted_lc.state, export_lc.state), ('opened', 'submitted', 'opened'))
        self.assertEqual(str(opened_lc.expiry_date), '2026-05-20')
        self.assertFalse(opened_lc.margin_move_id)
        self.assertEqual((period.state, device.api_token), ('open', False))
