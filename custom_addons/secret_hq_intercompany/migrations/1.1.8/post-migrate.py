# -*- coding: utf-8 -*-
"""Post-migration for 1.1.8.

- Archive the temporary Beverage Bar workcenter and reassign its BOM operations
  to Hot Meal Production (user requested exactly 3 work centers).
- Re-run BOM operation assignment with the 3-workcenter mapping.
- Re-run delivery->receipt sync flag enablement.
"""

from odoo import api, SUPERUSER_ID
from odoo.addons.secret_hq_intercompany.hooks import (
    _archive_duplicate_workcenters,
    _assign_bom_operations,
    _enable_delivery_receipt_sync,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _archive_duplicate_workcenters(env)
    _assign_bom_operations(env)
    _enable_delivery_receipt_sync(env)

    # Fix intercompany purchase journals: each company must use its own
    # purchase journal.  Odoo's intercompany invoice flow uses this journal to
    # create vendor bills; if it points to another company the move fails the
    # company-consistency check.
    purchase_journals = env["account.journal"].search([("type", "=", "purchase")])
    journal_by_company = {j.company_id: j for j in purchase_journals}
    for company in env["res.company"].search([]):
        own_journal = journal_by_company.get(company)
        if own_journal and company.intercompany_purchase_journal_id.company_id != company:
            company.intercompany_purchase_journal_id = own_journal
