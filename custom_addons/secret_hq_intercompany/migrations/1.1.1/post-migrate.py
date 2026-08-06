# -*- coding: utf-8 -*-
"""Post-migration for 1.1.1.

- Archive the old generic workcenter so the three department workcenters
  (Bakery, Icing, Hot Meal) become the active ones.
- Re-run the category property setup on upgrade.
"""

from odoo import api, SUPERUSER_ID
from odoo.addons.secret_hq_intercompany.hooks import _post_init_setup_categories


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # Archive the old single workcenter created in 1.1.0.
    old_workcenter = env.ref(
        "secret_hq_intercompany.workcenter_main_production", raise_if_not_found=False
    )
    if old_workcenter and old_workcenter.active:
        old_workcenter.write({"active": False})

    # Re-apply FIFO / automated valuation / per-company account setup.
    _post_init_setup_categories(env)
