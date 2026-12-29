from odoo import api, models
from odoo.exceptions import AccessError, UserError

# Marks the writes of the workflow itself. An object cannot be sent by RPC, unlike a boolean context key.
WORKFLOW_TOKEN = object()


class SrijonPayrollWorkflowMixin(models.AbstractModel):
    """Server side protection of the payroll workflow.

    A readonly field can still be written by RPC. The ``_workflow_fields`` only change through
    ``_write_workflow()``; Payroll Managers may still write them directly.
    """

    _name = 'srijon.payroll.workflow.mixin'
    _description = 'Payroll Workflow Protection'

    _workflow_fields = frozenset({'state', 'move_id'})

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if self._is_workflow_protected():
            # Checked on the records: a value can also come from a default_* context key.
            for fname in self._workflow_fields:
                field = self._fields[fname]
                initial = field.default(self) if field.default else False
                if any(record[fname] and record[fname] != initial for record in records):
                    self._raise_protected_fields({fname})
        return records

    def write(self, vals):
        protected = self._workflow_fields & vals.keys()
        if protected and self._is_workflow_protected():
            self._raise_protected_fields(protected)
        return super().write(vals)

    @api.model
    def _is_manager(self):
        return self.env.su or self.env.user.has_group('srijon_hr_payroll.group_srijon_payroll_manager')

    def _is_workflow_protected(self):
        return self.env.context.get('srijon_payroll_workflow') is not WORKFLOW_TOKEN and not self._is_manager()

    def _raise_protected_fields(self, fnames):
        labels = self.fields_get(fnames, ['string'])
        raise AccessError(self.env._(
            'You cannot change %s directly. Use the buttons, or ask a Payroll Manager.',
            ', '.join(sorted(label['string'] for label in labels.values()))))

    def _write_workflow(self, vals):
        """Write the protected fields. Only for workflow methods that checked the rights and the state."""
        return self.with_context(srijon_payroll_workflow=WORKFLOW_TOKEN).write(vals)

    def _check_manager(self):
        if not self._is_manager():
            raise UserError(self.env._('Only Payroll Managers can do this.'))
