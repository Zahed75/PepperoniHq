def migrate(cr, version):
    """Classify the Expense Clearing Account (500200) as a direct cost.

    The standard Odoo P&L report places COGS in the "Less Costs of Revenue"
    line, which sums accounts of type 'expense_direct_cost'. The default
    inventory-valuation clearing account (500200) is created with type
    'expense', so COGS is reported under Operating Expenses instead of Cost
    of Goods Sold. This migration fixes the account type for all existing
    500200 accounts so the P&L shows the correct Revenue, COGS, Gross Profit,
    Operating Expenses and Net Profit breakdown.
    """
    cr.execute("""
        UPDATE account_account
        SET account_type = 'expense_direct_cost'
        WHERE code_store::text LIKE '%500200%'
          AND (name->>'en_US') ILIKE '%Expense Clearing%'
          AND account_type = 'expense';
    """)
