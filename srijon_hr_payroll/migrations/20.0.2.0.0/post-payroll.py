from odoo.tools.sql import column_exists


def migrate(cr, version):
    # The two fixed bonus steps became slabs.
    if column_exists(cr, 'srijon_bonus_run', 'full_bonus_months'):
        cr.execute("""
            INSERT INTO srijon_bonus_slab (run_id, min_months, percent)
            SELECT run.id, slab.months, slab.percent
              FROM srijon_bonus_run run
              CROSS JOIN LATERAL (VALUES (run.full_bonus_months, 100.0), (run.half_bonus_months, 50.0)) AS slab(months, percent)
             WHERE slab.months IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM srijon_bonus_slab s WHERE s.run_id = run.id)
        """)
    if column_exists(cr, 'srijon_payment_sheet_line', 'account_ref'):
        cr.execute("UPDATE srijon_payment_sheet_line SET account_no = account_ref WHERE account_no IS NULL AND account_ref <> ''")
        cr.execute("""
            UPDATE srijon_payment_sheet_line line SET department_id = slip.department_id
              FROM srijon_payslip slip WHERE slip.id = line.payslip_id AND line.department_id IS NULL
        """)
