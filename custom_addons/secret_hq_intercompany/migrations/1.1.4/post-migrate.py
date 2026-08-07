# -*- coding: utf-8 -*-
"""Post-migration for 1.1.4.

- Reactivate archived accounts still referenced by configuration (COA fix).
- Recompute is_intercompany on SO/PO and set default vendor contacts.
- Clean up duplicate workcenters and assign BOM operations.
"""

from odoo import api, SUPERUSER_ID
from odoo.addons.secret_hq_intercompany.hooks import (
    _assign_bom_operations,
    _post_init_setup_categories,
)


def _reactivate_archived_config_accounts(env):
    """Reactivate archived accounts referenced by master-data/configuration FKs."""
    transaction_tables = (
        "account_move_line",
        "account_payment",
        "account_payment_register",
        "account_analytic_line",
        "account_reconcile_model_line",
        "account_reconcile_wizard",
        "account_report_budget_item",
        "hr_expense",
        "stock_landed_cost_lines",
        "mrp_account_wip_accounting_line",
        "pos_close_session_wizard",
    )
    cr = env.cr
    cr.execute(
        """
        SELECT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
        JOIN information_schema.constraint_column_usage ccu
          ON ccu.constraint_name = tc.constraint_name
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND ccu.table_name = 'account_account'
          AND tc.table_name NOT IN %s
        ORDER BY tc.table_name, kcu.column_name;
    """,
        (transaction_tables,),
    )
    refs = cr.fetchall()

    archived_ids = set()
    for table, column in refs:
        cr.execute(
            f"""
            SELECT DISTINCT t.{column}
            FROM {table} t
            JOIN account_account a ON t.{column} = a.id
            WHERE a.active = false
        """
        )
        archived_ids.update(row[0] for row in cr.fetchall() if row[0])

    if archived_ids:
        cr.execute(
            "UPDATE account_account SET active = true WHERE id IN %s",
            (tuple(archived_ids),),
        )
        env["account.account"].invalidate_model(["active"])


def _fix_intercompany_flags(env):
    """Recompute is_intercompany and ensure vendor partner defaults are set."""
    companies = env["res.company"].search([])
    for company in companies:
        if not company.intercompany_vendor_partner_id and company.partner_id:
            company.intercompany_vendor_partner_id = company.partner_id

    env["purchase.order"].search([])._compute_is_intercompany()
    env["sale.order"].search([])._compute_is_intercompany()


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _reactivate_archived_config_accounts(env)
    _fix_intercompany_flags(env)
    _post_init_setup_categories(env)
    _assign_bom_operations(env)
