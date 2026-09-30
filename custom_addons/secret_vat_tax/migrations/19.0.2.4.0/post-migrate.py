# Copyright 2026 Syscomatic
"""Post-migration for secret_vat_tax 19.0.2.4.0.

Repairs inventory valuations inflated/deflated by blended absorbed-VAT
landed costs.  Earlier versions created one cost line per product but let
Odoo's 'By Current Cost' split spread EVERY cost line across ALL moves of
the receipt, so each product ended up with the receipt's blended VAT rate
(e.g. a PO with 15% and 7.5% lines absorbed ~13.9% on both).

This migration recomputes, per receipt picking, the exact VAT each product
should have absorbed (from the PO lines' tax configuration) and posts a
targeted adjustment landed cost for the per-product difference (positive
or negative).  The tax repartitions are first re-pointed at the canonical
company stock-valuation account (duplicate 'Inventory Valuation' accounts
from COA re-imports silently disabled the absorb criterion).
``_secret_vat_topup_landed_cost`` is idempotent and skips receipts that are
already correct.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Re-point purchase VAT tax repartitions at the canonical company
    #    stock-valuation account.  COA re-imports left duplicate 'Inventory
    #    Valuation' accounts and some taxes absorbed into the wrong duplicate,
    #    which silently disabled the absorbed-VAT landed cost (the absorb
    #    criterion requires the repartition account to be the product's stock
    #    account).
    env['account.tax'].sudo()._secret_vat_setup_bd_tax_grids()

    # 2. Repair blended landed-cost splits per product.
    lc_product = env['account.move']._secret_vat_get_lc_product()

    # Receipts that carry (or should carry) an absorbed-VAT landed cost:
    # done incoming pickings with purchase lines, or pickings already linked
    # to an absorbed-VAT landed cost.
    pickings = env['stock.picking'].sudo().search([
        ('state', '=', 'done'),
        ('picking_type_id.code', '=', 'incoming'),
        ('move_ids.purchase_line_id', '!=', False),
    ])
    pickings |= env['stock.landed.cost'].sudo().search([
        ('cost_lines.product_id', '=', lc_product.id),
        ('state', '=', 'done'),
    ]).picking_ids

    fixed = 0
    for picking in pickings:
        try:
            with env.cr.savepoint():
                before = env['stock.landed.cost'].sudo().search_count([
                    ('picking_ids', 'in', picking.ids),
                ])
                picking._secret_vat_topup_landed_cost()
                after = env['stock.landed.cost'].sudo().search_count([
                    ('picking_ids', 'in', picking.ids),
                ])
                if after > before:
                    fixed += 1
        except Exception:  # noqa: BLE001 - never block the upgrade
            _logger.exception(
                "secret_vat_tax 19.0.2.4.0: could not repair landed cost of %s",
                picking.name)

    _logger.info(
        "secret_vat_tax 19.0.2.4.0: per-product landed-cost allocation; "
        "repaired %d receipt(s) with blended VAT splits.", fixed)
