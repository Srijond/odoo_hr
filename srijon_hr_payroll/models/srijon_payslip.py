from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_is_zero
from odoo.addons.srijon_hr_base.tools import VersionTimeline

EDITABLE_STATES = ('draft', 'generated')


class SrijonPayslipWorkedDay(models.Model):
    _name = 'srijon.payslip.worked.day'
    _description = 'Payslip Worked Days Summary'
    _order = 'id'

    payslip_id = fields.Many2one('srijon.payslip', required=True, ondelete='cascade', index=True)
    code = fields.Char(required=True)
    name = fields.Char(required=True)
    number_of_days = fields.Float(string='Days')
    number_of_hours = fields.Float(string='Hours')


class SrijonPayslipLine(models.Model):
    _name = 'srijon.payslip.line'
    _description = 'Payslip Line'
    _order = 'sequence, code'

    payslip_id = fields.Many2one('srijon.payslip', required=True, ondelete='cascade', index=True)
    rule_id = fields.Many2one('srijon.salary.rule', string='Salary Rule')
    category_id = fields.Many2one('srijon.salary.rule.category', string='Category')
    category_code = fields.Char(related='category_id.code', store=True)
    sequence = fields.Integer(default=10)
    code = fields.Char(required=True)
    name = fields.Char(required=True)
    amount = fields.Float(string='Amount', digits=(16, 2))
    appears_on_payslip = fields.Boolean(default=True)
    account_id = fields.Many2one(
        'account.account', string='Posted Account', readonly=True,
        help='Account used by the journal entry, kept so a rollback reverses exactly what was posted.')

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._check_payslip_open()
        return lines

    def write(self, vals):
        self._check_payslip_open()
        result = super().write(vals)
        if 'payslip_id' in vals:
            self._check_payslip_open()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_confirmed(self):
        self._check_payslip_open()

    def _check_payslip_open(self):
        """The manager confirmed these amounts: only a manager may still change them."""
        slips = self.payslip_id
        if any(slip.state not in EDITABLE_STATES for slip in slips) and not slips._is_manager():
            raise UserError(self.env._('The amounts of a confirmed payslip cannot be changed. Roll the payslip back first.'))


class SrijonPayslip(models.Model):
    _name = 'srijon.payslip'
    _description = 'Employee Payslip'
    _inherit = ['srijon.payroll.workflow.mixin']
    _order = 'date_from desc, employee_code, id'

    _workflow_fields = frozenset({'state', 'move_id', 'salary_held', 'net_amount'})

    name = fields.Char(string='Reference', compute='_compute_name', store=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True)
    employee_code = fields.Char(related='employee_id.employee_code', store=True, string='Code')
    department_id = fields.Many2one(
        'hr.department', string='Department / Line', readonly=True, index=True,
        help='Department at the end of the period.')
    job_id = fields.Many2one('hr.job', string='Designation', readonly=True)
    version_id = fields.Many2one('hr.version', string='Contract Version', readonly=True)
    structure_id = fields.Many2one('srijon.salary.structure', string='Salary Structure', required=True)
    run_id = fields.Many2one('srijon.payslip.run', string='Payslip Run', ondelete='set null', index=True)
    company_id = fields.Many2one('res.company', related='employee_id.company_id', store=True)
    currency_id = fields.Many2one('res.currency', related='company_id.currency_id')
    date_from = fields.Date(string='Date From', required=True)
    date_to = fields.Date(string='Date To', required=True)
    prorata = fields.Float(string='Service Ratio', readonly=True, digits=(16, 6), default=1.0)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('generated', 'Generated'),
            ('confirmed', 'Confirmed'),
            ('paid', 'Paid'),
            ('closed', 'Closed'),
        ],
        default='draft',
        required=True,
        readonly=True,
        copy=False,
        index=True,
    )
    compute_pending = fields.Boolean(readonly=True, copy=False, index=True)
    salary_held = fields.Boolean(string='Salary Held', readonly=True, copy=False)
    worked_day_ids = fields.One2many('srijon.payslip.worked.day', 'payslip_id', string='Worked Days')
    line_ids = fields.One2many('srijon.payslip.line', 'payslip_id', string='Salary Lines')
    input_ids = fields.One2many('srijon.payslip.input', 'payslip_id', string='Inputs')
    basic_amount = fields.Float(string='Basic', compute='_compute_totals', store=True)
    gross_amount = fields.Float(string='Gross', compute='_compute_totals', store=True)
    net_amount = fields.Float(string='Net Payable', compute='_compute_totals', store=True)
    move_id = fields.Many2one('account.move', string='Journal Entry', readonly=True, copy=False)
    payment_line_ids = fields.One2many('srijon.payment.sheet.line', 'payslip_id', string='Payment Lines')
    exception_note = fields.Char(string='Exception Flag', readonly=True, copy=False)
    has_error = fields.Boolean(string='Cannot Be Confirmed', readonly=True, copy=False)

    _employee_period_unique = models.Constraint(
        'UNIQUE(employee_id, date_from, date_to, structure_id)',
        'An employee cannot have duplicate payslips for the same period and structure.',
    )

    @api.depends('employee_id', 'date_from', 'date_to')
    def _compute_name(self):
        for slip in self:
            emp = slip.employee_id.name or 'Employee'
            period = slip.date_from.strftime('%b %Y') if slip.date_from else ''
            slip.name = f'{emp} - {period}'.strip(' -')

    @api.depends('line_ids.amount', 'line_ids.category_code', 'line_ids.code')
    def _compute_totals(self):
        for slip in self:
            totals = defaultdict(float)
            for line in slip.line_ids:
                for key in ('BASIC', 'GROSS', 'NET'):
                    if key in (line.code, line.category_code):
                        totals[key] += line.amount
            slip.basic_amount = round(totals['BASIC'], 2)
            slip.gross_amount = round(totals['GROSS'], 2)
            slip.net_amount = round(totals['NET'], 2)

    @api.constrains('employee_id', 'date_from', 'date_to')
    def _check_overlap(self):
        for slip in self:
            if slip.date_from > slip.date_to:
                raise ValidationError(self.env._('Date From must be on or before Date To.'))
        groups = self._read_group([
            ('employee_id', 'in', self.employee_id.ids),
            ('date_from', '<=', max(self.mapped('date_to'))),
            ('date_to', '>=', min(self.mapped('date_from'))),
        ], ['employee_id'], ['id:recordset'], having=[('__count', '>', 1)])
        for employee, slips in groups:
            ordered = slips.sorted('date_from')
            for previous, current in zip(ordered, ordered[1:]):
                if current.date_from <= previous.date_to:
                    raise ValidationError(self.env._(
                        '%(employee)s already has a payslip for this period (%(run)s).',
                        employee=employee.name, run=previous.run_id.name or previous.name))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_confirmed(self):
        if any(slip.state not in EDITABLE_STATES for slip in self):
            raise UserError(self.env._('Only draft or generated payslips can be deleted. Roll the payslip back first.'))

    # ------------------------------------------------------------ computation
    @api.model
    def _empty_worked_days(self):
        _ = self.env._
        return {
            'P': {'name': _('Present'), 'days': 0.0, 'hours': 0.0},
            'LATE': {'name': _('Late Arrivals'), 'days': 0, 'hours': 0.0},
            'LATE_A': {'name': _('Late-Absent Deduction Days'), 'days': 0, 'hours': 0.0},
            'A': {'name': _('Absent'), 'days': 0, 'hours': 0.0},
            'PL': {'name': _('Paid Leave'), 'days': 0.0, 'hours': 0.0},
            'LWP': {'name': _('Leave Without Pay'), 'days': 0.0, 'hours': 0.0},
            'WO': {'name': _('Weekly Off'), 'days': 0, 'hours': 0.0},
            'H': {'name': _('Public Holiday'), 'days': 0, 'hours': 0.0},
            'ODD': {'name': _('Odd Entry'), 'days': 0, 'hours': 0.0},
            'OT': {'name': _('Overtime Hours'), 'days': 0.0, 'hours': 0.0},
            'NIGHT': {'name': _('Night Shift Days'), 'days': 0, 'hours': 0.0},
        }

    def _get_worked_days_dict(self, days, policy):
        """Summary of the job cards by code. ``days``: the job cards of this payslip."""
        self.ensure_one()
        result = self._empty_worked_days()

        def add(code, number=1, hours=0.0):
            result[code]['days'] += number
            result[code]['hours'] += hours

        for day in days:
            leave_part = day.leave_days if day.leave_type_id else 0.0
            if leave_part:
                add('LWP' if day.leave_type_id.unpaid else 'PL', leave_part)
            if day.status in ('present', 'late'):
                add('P', 1.0 - leave_part, day.worked_hours)
                if day.is_night_shift_day:
                    add('NIGHT')
            elif day.status == 'leave' and leave_part == 0.5:
                add('A', 0.5)  # leave for half the day, never came for the other half
            elif day.status == 'absent':
                add('A')
            elif day.status == 'weekend':
                add('WO', hours=day.worked_hours)
            elif day.status == 'holiday':
                add('H', hours=day.worked_hours)
            elif day.status == 'odd_entry':
                add('ODD')
            if day.late_counted:
                add('LATE')
            if day.ot_hours:
                add('OT', hours=day.ot_hours)
        if policy.late_to_absent_ratio > 0:
            result['LATE_A']['days'] = result['LATE']['days'] // policy.late_to_absent_ratio
        for info in result.values():
            info['hours'] = round(info['hours'], 2)
        return result

    def _get_wage_segments(self, timeline):
        """``[(version, days)]`` of the days in service, so joiners, leavers and increments are prorated."""
        self.ensure_one()
        segments = []
        for offset in range((self.date_to - self.date_from).days + 1):
            day_date = fields.Date.add(self.date_from, days=offset)
            if not timeline.employed_on(self.employee_id.id, day_date):
                continue
            version = timeline.at(self.employee_id.id, day_date)
            if segments and segments[-1][0] == version:
                segments[-1][1] += 1
            else:
                segments.append([version, 1])
        return segments

    def _get_localdict(self, version, gross, prorata, worked_days, inputs):
        params = self.env['ir.config_parameter'].sudo()
        return {
            'employee': self.employee_id,
            'version': version,
            'worked_days': worked_days,
            'inputs': inputs,
            'categories': {},
            'rules': {},
            'gross': gross,
            'basic': 0.0,
            'basic_full': 0.0,
            'prorata': prorata,
            'gross_full': gross / prorata if prorata else gross,
            'param': lambda key, default=0.0: params.get_float(f'srijon_hr.{key}', default),
            'flag': lambda key, default=False: params.get_bool(f'srijon_hr.{key}', default),
            'payslip': self,
            'env': self.env,
            'result': 0.0,
        }

    def _get_extra_localdict(self, days):
        """Hook: more names for the salary rules, computed from the job cards."""
        return {}

    def action_compute_sheet(self):
        for slip in self:
            if slip.state not in EDITABLE_STATES:
                raise UserError(self.env._('Only draft or generated payslips can be recomputed.'))
        self._check_attendance_locked()
        self._compute_slips()

    def _compute_slips(self):
        """Compute a batch of payslips with the data loaded once for all of them."""
        if not self:
            return
        date_from, date_to = min(self.mapped('date_from')), max(self.mapped('date_to'))
        employees = self.employee_id
        timeline = VersionTimeline(employees)
        days_by_employee = self.env['srijon.attendance.day'].search([
            ('employee_id', 'in', employees.ids), ('date', '>=', date_from), ('date', '<=', date_to),
        ], order='date').grouped('employee_id')
        self.input_ids.payslip_id = False
        inputs_by_employee = self.env['srijon.payslip.input'].search([
            ('employee_id', 'in', employees.ids), ('payslip_id', '=', False), ('date', '<=', date_to),
        ]).grouped('employee_id')
        previous = self._get_previous_net()
        self.worked_day_ids.unlink()
        self.line_ids.unlink()

        policies, rules_by_structure = {}, {}
        no_days, no_inputs = self.env['srijon.attendance.day'], self.env['srijon.payslip.input']
        worked_vals, line_vals = [], []
        for slip in self:
            employee = slip.employee_id
            version = timeline.at(employee.id, slip.date_to)
            segments = slip._get_wage_segments(timeline)
            total_days = (slip.date_to - slip.date_from).days + 1
            service_days = sum(count for _version, count in segments)
            gross = sum((seg.gross_wage or 0.0) * count for seg, count in segments) / total_days
            prorata = service_days / total_days

            key = (version.department_id, employee.company_id)
            if key not in policies:
                policies[key] = self.env['srijon.attendance.policy']._get_for(*key)
            days = days_by_employee.get(employee, no_days).filtered(lambda d: slip.date_from <= d.date <= slip.date_to)
            worked = slip._get_worked_days_dict(days, policies[key])
            inputs = inputs_by_employee.get(employee, no_inputs).filtered(lambda i: i.date <= slip.date_to and not i.payslip_id)
            input_amounts = defaultdict(float)
            for record in inputs:
                input_amounts[record.code] += record.amount
            inputs.payslip_id = slip

            localdict = slip._get_localdict(version, gross, prorata, worked, dict(input_amounts))
            localdict.update(slip._get_extra_localdict(days))
            structure = slip.structure_id
            if structure not in rules_by_structure:
                rules_by_structure[structure] = structure.rule_ids.filtered('active').sorted('sequence')
            for rule in rules_by_structure[structure]:
                amount = round(rule._compute_amount(localdict), 2)
                localdict['rules'][rule.code] = amount
                category = rule.category_id.code
                localdict['categories'][category] = localdict['categories'].get(category, 0.0) + amount
                if rule.is_basic or rule.code == 'BASIC':
                    localdict['basic'] = amount
                    localdict['basic_full'] = amount / prorata if prorata else 0.0
                line_vals.append({
                    'payslip_id': slip.id, 'rule_id': rule.id, 'category_id': rule.category_id.id, 'sequence': rule.sequence,
                    'code': rule.code, 'name': rule.name, 'amount': amount, 'appears_on_payslip': rule.appears_on_payslip,
                })
            worked_vals += [{
                'payslip_id': slip.id, 'code': code, 'name': info['name'],
                'number_of_days': info['days'], 'number_of_hours': info['hours'],
            } for code, info in worked.items()]
            errors, warnings = slip._get_exceptions(localdict, days, service_days, previous.get(employee.id))
            slip._write_workflow({
                'version_id': version.id,
                'department_id': version.department_id.id,
                'job_id': version.job_id.id,
                'prorata': prorata,
                'salary_held': slip.salary_held or employee.sudo().salary_held_up,
                'state': 'generated',
                'compute_pending': False,
                'has_error': bool(errors),
                'exception_note': ', '.join(errors + warnings) or False,
            })
        self.env['srijon.payslip.worked.day'].create(worked_vals)
        self.env['srijon.payslip.line'].create(line_vals)

    def _get_previous_net(self):
        """Net pay of the previous month per employee."""
        date_from = min(self.mapped('date_from'))
        return dict(
            (employee.id, net) for employee, net in self.env['srijon.payslip']._read_group([
                ('employee_id', 'in', self.employee_id.ids),
                ('date_to', '<', date_from), ('date_to', '>=', fields.Date.subtract(date_from, months=1)),
                ('state', '!=', 'draft'),
            ], ['employee_id'], ['net_amount:sum']))

    def _get_exceptions(self, localdict, days, service_days, previous_net):
        """``(errors, warnings)``: errors stop the confirmation."""
        _ = self.env._
        worked, version = localdict['worked_days'], localdict['version']
        rules = localdict['rules']
        net = rules.get('NET', localdict['categories'].get('NET', 0.0))
        errors, warnings = [], []
        if not service_days:
            errors.append(_('Not in service in this period'))
        if not version.gross_wage:
            errors.append(_('No gross salary'))
        if net < 0:
            errors.append(_('Negative net pay'))
        if service_days and not worked['P']['days']:
            warnings.append(_('Zero present days'))
        if len(days) < service_days:
            warnings.append(_('%s missing job card(s)', service_days - len(days)))
        if worked['ODD']['days']:
            warnings.append(_('%s odd entry day(s)', worked['ODD']['days']))
        breaches = len(days.filtered('ot_limit_breached'))
        if breaches:
            warnings.append(_('OT limit breached on %s day(s)', breaches))
        limit = localdict['param']('net_variation_percent', 20.0)
        if limit and previous_net and abs(net - previous_net) * 100.0 > limit * previous_net:
            warnings.append(_('Net pay changed %s%% from last month', round((net - previous_net) * 100.0 / previous_net)))
        method = self.employee_id.sudo().payment_method
        if method in ('bank', 'mfs') and not self.employee_id._srijon_payment_account(method)[1]:
            warnings.append(_('No bank / mobile account'))
        return errors, warnings

    # ------------------------------------------------------------ attendance lock
    def _check_attendance_locked(self):
        if not self.env['ir.config_parameter'].sudo().get_bool('srijon_hr.require_attendance_lock', True):
            return
        for (date_from, date_to), slips in self.grouped(lambda s: (s.date_from, s.date_to)).items():
            unlocked = self._get_unlocked_departments(slips.employee_id, date_from, date_to)
            if unlocked:
                raise UserError(self.env._(
                    'Lock the attendance of %(from)s - %(to)s first. Not locked: %(departments)s',
                    **{'from': date_from, 'to': date_to}, departments=', '.join(unlocked)))

    @api.model
    def _get_unlocked_departments(self, employees, date_from, date_to):
        locks = self.env['srijon.attendance.period']._get_locks(date_from, date_to)
        timeline = VersionTimeline(employees)
        dates = [fields.Date.add(date_from, days=i) for i in range((date_to - date_from).days + 1)]
        checked = {}
        for employee in employees:
            department = timeline.at(employee.id, date_to).department_id
            key = (department, employee.company_id)
            if key not in checked:
                checked[key] = all(locks.is_locked(department, employee.company_id, d) for d in dates)
        return [department.complete_name or self.env._('No Department') for (department, _company), locked in checked.items() if not locked]

    # ------------------------------------------------------------ accounting
    @api.model
    def _accounting_enabled(self):
        return self.env['ir.config_parameter'].sudo().get_bool('srijon_hr.payroll_accounting', True)

    def _prepare_move_lines(self, sign=1):
        """One journal item per rule, summed over the payslips: earnings to debit, net and deductions to credit."""
        totals = defaultdict(float)
        for line in self.line_ids:
            if line.account_id and line.amount:
                totals[line.sequence, line.name, line.account_id] += -line.amount if line.category_code == 'NET' else line.amount
        return [(0, 0, {
            'name': name, 'account_id': account.id,
            'debit': round(max(amount * sign, 0.0), 2), 'credit': round(max(-amount * sign, 0.0), 2),
        }) for (_sequence, name, account), amount in sorted(totals.items(), key=lambda i: i[0][:2])
            if not float_is_zero(amount, precision_digits=2)]

    def _create_accounting_move(self):
        """One entry for all payslips of the same company, structure and period."""
        for (company, structure, date_to), slips in self.grouped(lambda s: (s.company_id, s.structure_id, s.date_to)).items():
            missing = structure._get_missing_accounts()
            journal = structure._get_journal(company)
            if missing or not journal:
                raise UserError(self.env._(
                    'Salary structure %(structure)s has no account for: %(rules)s.\nSet them on the structure, or run HR > Settings > Factory Setup.',
                    structure=structure.name, rules=', '.join(missing) or self.env._('payroll journal')))
            for rule, lines in slips.line_ids.grouped('rule_id').items():
                lines.account_id = rule._get_account() or False
            move_lines = slips._prepare_move_lines()
            balance = round(sum(l[2]['debit'] - l[2]['credit'] for l in move_lines), 2)
            if balance:
                raise UserError(self.env._(
                    'The rules of %(structure)s do not add up to the net pay (difference %(difference)s). '
                    'Net must equal all earnings and deductions.', structure=structure.name, difference=balance))
            if not move_lines:
                continue
            move = self.env['account.move'].sudo().with_company(company).create({
                'journal_id': journal.id,
                'date': date_to,
                'ref': self.env._('Salary %(period)s (%(count)s employees)', period=date_to.strftime('%b %Y'), count=len(slips)),
                'move_type': 'entry',
                'line_ids': move_lines,
            })
            move.action_post()
            slips._write_workflow({'move_id': move.id})

    def _reverse_accounting(self, reason):
        """Reverse only the part of these payslips. ``{payslip: reversal move}``"""
        result = {}
        for move, slips in self.filtered(lambda s: s.move_id.state == 'posted').grouped('move_id').items():
            move = move.sudo()
            ref = self.env._('Reversal of %(move)s: %(reason)s', move=move.name, reason=reason)
            if slips.line_ids.account_id:
                reversal = self.env['account.move'].sudo().with_company(move.company_id).create({
                    'journal_id': move.journal_id.id, 'date': move.date, 'ref': ref, 'move_type': 'entry',
                    'reversed_entry_id': move.id, 'line_ids': slips._prepare_move_lines(sign=-1)})
                reversal.action_post()
            else:  # posted by the first release: one entry per payslip
                reversal = move._reverse_moves(default_values_list=[{'ref': ref}], cancel=True)[:1]
            for slip in slips:
                result[slip] = reversal
        return result

    # ------------------------------------------------------------ actions
    def action_confirm(self):
        self._check_manager()
        if any(slip.state != 'generated' for slip in self):
            raise UserError(self.env._('Only generated payslips can be confirmed.'))
        errors = self.filtered('has_error')
        if errors:
            raise UserError(self.env._(
                'Correct these payslips first:\n%s',
                '\n'.join(f'{slip.employee_code or ""} {slip.employee_id.name}: {slip.exception_note}' for slip in errors[:20])))
        self._check_attendance_locked()
        if self._accounting_enabled():
            self._create_accounting_move()
        self._write_workflow({'state': 'confirmed'})

    def action_hold(self):
        self._check_manager()
        self.filtered(lambda s: s.state not in ('paid', 'closed'))._write_workflow({'salary_held': True})

    def action_release(self):
        self._check_manager()
        self.filtered(lambda s: s.state not in ('paid', 'closed'))._write_workflow({'salary_held': False})

    def action_open_rollback(self):
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Rollback Payslips'),
            'res_model': 'srijon.payroll.rollback.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_payslip_ids': [(6, 0, self.ids)]},
        }

    def action_rollback(self, reason=False):
        """One step back: confirmed to generated (journal reversed), generated to draft."""
        reason = (reason or '').strip()
        if not reason:
            raise UserError(self.env._('Please enter a rollback reason.'))
        if any(slip.state == 'paid' for slip in self):
            raise UserError(self.env._('Paid payslips cannot be rolled back. Reverse the payment sheet first, or correct with an arrear next month.'))
        if any(slip.state == 'closed' for slip in self):
            raise UserError(self.env._('Closed payslips must be reopened by an administrator first.'))
        confirmed = self.filtered(lambda s: s.state == 'confirmed')
        generated = self.filtered(lambda s: s.state == 'generated')
        reversals = {}
        if confirmed:
            confirmed._check_manager()
            confirmed.payment_line_ids.filtered(lambda l: l.sheet_id.state == 'draft').unlink()
            reversals = confirmed._reverse_accounting(reason)
            confirmed.line_ids.account_id = False
            confirmed._write_workflow({'state': 'generated', 'move_id': False})
        if generated:
            generated.input_ids.payslip_id = False
            generated.line_ids.unlink()
            generated.worked_day_ids.unlink()
            generated._write_workflow({'state': 'draft', 'exception_note': False, 'has_error': False})
        self._log(reason, {**{s: ('confirmed', 'generated') for s in confirmed}, **{s: ('generated', 'draft') for s in generated}}, reversals)

    def _log(self, reason, changes, reversals=None):
        self.env['srijon.payroll.rollback.log'].sudo().create([{
            'payslip_id': slip.id,
            'run_id': slip.run_id.id,
            'employee_id': slip.employee_id.id,
            'from_state': old,
            'to_state': new,
            'reason': reason,
            'reversal_move_id': reversals[slip].id if reversals and slip in reversals else False,
        } for slip, (old, new) in changes.items()])

    def _mark_paid(self):
        self.filtered(lambda s: s.state == 'confirmed')._write_workflow({'state': 'paid'})

    def _mark_unpaid(self, reason):
        paid = self.filtered(lambda s: s.state == 'paid')
        if len(paid) != len(self):
            raise UserError(self.env._('Closed payslips must be reopened by an administrator first.'))
        paid._write_workflow({'state': 'confirmed'})
        self._log(reason, {slip: ('paid', 'confirmed') for slip in paid})

    # ------------------------------------------------------------ report helpers
    def _get_line_amounts(self):
        self.ensure_one()
        return {line.code: line.amount for line in self.line_ids}

    def _get_worked(self):
        self.ensure_one()
        return {day.code: day for day in self.worked_day_ids}
