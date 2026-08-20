# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.2.3.

Back-fill missing company-dependent properties that block POS orders and
session closing:
  - product.template.property_account_income_id
  - res.partner.property_account_receivable_id
  - res.partner.property_account_payable_id
"""


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})

    # Reuse the same safety-net methods installed by this version.  They are
    # idempotent and only touch records that are actually missing values.
    env["res.company"]._ensure_company_defaults()

    cr.commit()
