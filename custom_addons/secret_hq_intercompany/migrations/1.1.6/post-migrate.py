# -*- coding: utf-8 -*-
"""Post-migration for 1.1.6.

- Re-run BOM operation assignment with the category-aware mapping so that
  outlet BOMs (Breakfast, Pizza, Beverages, etc.) also get a workcenter.
- Ensure the Beverage Bar workcenter exists and duplicate workcenters stay archived.
- Enable delivery->receipt sync on every company that already has intercompany rules active.
"""

from odoo import api, SUPERUSER_ID
from odoo.addons.secret_hq_intercompany.hooks import (
    _archive_duplicate_workcenters,
    _assign_bom_operations,
)


def _enable_delivery_receipt_sync(env):
    """Turn on automatic quantity/lot sync for intercompany receipts."""
    companies = env["res.company"].search([
        "|",
        ("intercompany_generate_sales_orders", "=", True),
        ("intercompany_generate_purchase_orders", "=", True),
    ])
    if companies:
        companies.write({"intercompany_sync_delivery_receipt": True})
        env.cr.commit()


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _archive_duplicate_workcenters(env)
    _assign_bom_operations(env)
    _enable_delivery_receipt_sync(env)
