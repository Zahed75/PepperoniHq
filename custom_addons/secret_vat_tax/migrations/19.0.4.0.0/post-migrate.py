# Copyright 2026 Syscomatic
"""Post-migration for secret_vat_tax 19.0.4.0.0.

Policy (per the client's QA spec): purchase VAT is CAPITALISED into the
inventory cost at each product's OWN rate — unit cost = net price + that
line's VAT (345 + 15 % = 396.75), total value = unit cost x quantity, and
the vendor bill's journal items show Base + VAT on the Inventory Valuation
account per product line.  TDS/VDS withholding never touches inventory.

This migration re-applies the absorbed-VAT design on databases that the
19.0.3.0.0 migration had converted to recoverable-VAT:

1. Re-point every purchase VAT tax repartition to the company's stock
   valuation account (105000, canonical company setting first).
2. Re-create the absorbed per-product landed costs: stock move values rise
   from the net price to Base + Tax, exactly per product (no blended
   rates).  ``_secret_vat_topup_landed_cost`` brings each receipt's
   per-product absorb to the amount the PO tax configuration calls for.
   Receipts validated while 19.0.3.x was active (valued at net price) are
   covered by the same pass.
3. Re-merge the VAT into the vendor bills' product lines (Base + Tax on
   the Inventory Valuation account), drop the standard tax lines again,
   and (re)create the memo entries that keep the Tax Report (BD) showing
   base 100 / tax 15.

Idempotent: re-running changes nothing.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Stock-valuation repartition for all purchase VAT taxes.
    env['account.tax'].sudo()._secret_vat_setup_bd_tax_grids()

    # 2. Re-create the absorbed per-product landed costs.
    lc_product = env['account.move']._secret_vat_get_lc_product()
    pickings = env['stock.picking'].sudo().search([
        ('state', '=', 'done'),
        ('picking_type_id.code', '=', 'incoming'),
        ('move_ids.purchase_line_id', '!=', False),
    ])
    pickings |= env['stock.landed.cost'].sudo().search([
        ('cost_lines.product_id', '=', lc_product.id),
    ]).picking_ids
    fixed_pickings = 0
    for picking in pickings:
        try:
            with env.cr.savepoint():
                before = env['stock.landed.cost'].sudo().search_count([
                    ('picking_ids', 'in', picking.ids)])
                picking._secret_vat_topup_landed_cost()
                after = env['stock.landed.cost'].sudo().search_count([
                    ('picking_ids', 'in', picking.ids)])
                if after > before:
                    fixed_pickings += 1
        except Exception:  # noqa: BLE001 - never block the upgrade
            _logger.exception(
                "secret_vat_tax 19.0.4.0.0: could not re-absorb landed cost of %s",
                picking.name)
    _logger.info(
        "secret_vat_tax 19.0.4.0.0: absorbed-VAT landed costs ensured on %d receipt(s).",
        fixed_pickings)

    # 3. Re-merge the VAT into the vendor bills' product lines.
    bills = env['account.move'].sudo().search([
        ('move_type', 'in', ('in_invoice', 'in_refund')),
        ('state', 'in', ('draft', 'posted')),
    ])
    fixed_bills = 0
    for bill in bills:
        try:
            with env.cr.savepoint():
                if not bill._secret_vat_absorbed_taxes():
                    continue  # no absorbed VAT on this bill
                bill._secret_vat_absorb_tax_lines()
                bill._secret_vat_create_tax_memo()
                bill._compute_bd_wht_amounts()
                fixed_bills += 1
        except Exception:  # noqa: BLE001 - never block the upgrade
            _logger.exception(
                "secret_vat_tax 19.0.4.0.0: could not re-absorb bill %s", bill.name)
    _logger.info(
        "secret_vat_tax 19.0.4.0.0: absorbed-VAT presentation restored on %d bill(s).",
        fixed_bills)
