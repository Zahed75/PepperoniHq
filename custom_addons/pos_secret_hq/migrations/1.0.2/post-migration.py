def migrate(cr, version):
    """Point every company to the active Cash Difference Gain/Loss accounts.

    Odoo 19's chart upgrade created new active accounts:
      - 404001 = Cash Difference Gain
      - 509007 = Cash Difference Loss
    and archived the old codes 400302 / 500909. The company default fields
    still pointed to the old archived accounts, so POS sessions failed to close
    with "Cash Difference Loss (500909) is archived." This migration fixes
    the default references and archives the obsolete accounts again.
    """
    # Update default cash-difference income accounts to the active 404001 account.
    cr.execute("""
        UPDATE res_company c
        SET default_cash_difference_income_account_id = a.id
        FROM account_account a
        WHERE a.code_store ? c.id::text
          AND a.code_store->>c.id::text = '404001'
          AND (a.name->>'en_US') ILIKE 'Cash Difference Gain'
          AND a.active = true;
    """)

    # Update default cash-difference expense accounts to the active 509007 account.
    cr.execute("""
        UPDATE res_company c
        SET default_cash_difference_expense_account_id = a.id
        FROM account_account a
        WHERE a.code_store ? c.id::text
          AND a.code_store->>c.id::text = '509007'
          AND (a.name->>'en_US') ILIKE 'Cash Difference Loss'
          AND a.active = true;
    """)

    # Deactivate the old obsolete accounts (400302 and 500909) that were
    # replaced by the upgrade. They are no longer referenced by res_company.
    cr.execute("""
        UPDATE account_account
        SET active = false
        WHERE (
            code_store::text LIKE '%400302%'
            OR code_store::text LIKE '%500909%'
        )
        AND (
            (name->>'en_US') ILIKE 'Cash Difference Gain'
            OR (name->>'en_US') ILIKE 'Cash Difference Loss'
        );
    """)
