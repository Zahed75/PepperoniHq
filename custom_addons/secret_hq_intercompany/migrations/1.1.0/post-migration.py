def migrate(cr, version):
    """Reactivate archived accounts that are still referenced by configuration.

    Odoo 19 chart refreshes can archive accounts that are still referenced by
    res.company defaults, journals, POS payment methods, taxes and other master
    data. This migration dynamically finds every archived account_account that
    is still pointed to by a foreign key (excluding pure transaction tables such
    as account_move_line) and reactivates it, so POS, invoicing and accounting
    postings do not fail with "account is archived".
    """
    # Tables that contain historical/transactional lines rather than config.
    # We never reactivate an account just because it appears in an old move.
    transaction_tables = (
        'account_move_line',
        'account_payment',
        'account_payment_register',
        'account_analytic_line',
        'account_reconcile_model_line',
        'account_reconcile_wizard',
        'account_report_budget_item',
        'hr_expense',
        'stock_landed_cost_lines',
        'mrp_account_wip_accounting_line',
        'pos_close_session_wizard',
    )

    cr.execute("""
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
    """, (transaction_tables,))
    refs = cr.fetchall()

    archived_ids = set()
    for table, column in refs:
        # Quoting identifiers from the DB catalog is safe here.
        cr.execute(f"""
            SELECT DISTINCT t.{column}
            FROM {table} t
            JOIN account_account a ON t.{column} = a.id
            WHERE a.active = false
        """)
        archived_ids.update(row[0] for row in cr.fetchall() if row[0])

    if archived_ids:
        cr.execute(
            "UPDATE account_account SET active = true WHERE id IN %s",
            (tuple(archived_ids),),
        )
        # Log count so it shows in upgrade output if needed.
        print(f"Reactivated {len(archived_ids)} archived referenced account(s).")
