# -*- coding: utf-8 -*-
"""Post-migration for 1.2.0.

- Fix zero-valued incoming stock for FIFO/AVCO products that participate in
  inter-company transfers.  Without this revaluation the seller's standard price
  collapses to zero when the inter-company delivery is validated.
"""

from odoo import api, SUPERUSER_ID
from odoo.addons.secret_hq_intercompany.hooks import _fix_zero_valued_intercompany_stock


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _fix_zero_valued_intercompany_stock(env)
