# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.2.4.

Back-fill missing property_account_expense_id on POS-enabled products in
addition to the income-account repair done in 1.2.3.  Without an expense
(COGS) account, closing a POS session that contains storable products fails
with "Missing required account on accountable line".
"""


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    env["res.company"]._ensure_company_defaults()
    cr.commit()
