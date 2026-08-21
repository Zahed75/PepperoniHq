# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.2.5.

Back-fill missing product *category* default accounts and missing *expense*
accounts on storable real-time products (raw materials, ingredients, packaging)
in addition to the POS-product fix from 1.2.4.

Without these, closing a POS session that sells combo/BOM products whose
component products have no COGS account fails with:
    "Missing required account on accountable line"
"""


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    env["res.company"]._ensure_company_defaults()
    cr.commit()
