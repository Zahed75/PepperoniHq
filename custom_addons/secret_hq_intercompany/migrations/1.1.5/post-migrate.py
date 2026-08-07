# -*- coding: utf-8 -*-
"""Post-migration for 1.1.5.

- Re-run BOM operation assignment with the corrected prefix rules so that
  "Bakery BoM:" and similar variants get a workcenter operation.
- Clean up any duplicate workcenters that re-appeared after data refreshes.
"""

from odoo import api, SUPERUSER_ID
from odoo.addons.secret_hq_intercompany.hooks import (
    _archive_duplicate_workcenters,
    _assign_bom_operations,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _archive_duplicate_workcenters(env)
    _assign_bom_operations(env)
