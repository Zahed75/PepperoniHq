# -*- coding: utf-8 -*-
"""Post-migration for 1.1.7.

- Ensure delivery->receipt sync flag is enabled on all companies that use
  intercompany rules.
- Re-run BOM operation assignment and workcenter cleanup as a safety net.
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
