# Copyright 2026 Syscomatic
"""Post-migration for secret_vat_tax 19.0.3.0.0.

Policy change: purchase VAT is RECOVERABLE input VAT.  It must post to the
VAT Input / Rebate account and must NOT be capitalized into inventory cost,
so the stock unit cost equals the PO unit price (net) and the total value
equals net price x quantity.

This migration converts a database that ran the legacy 'absorbed-VAT'
logic:

1. Re-point every purchase VAT tax repartition to the company's VAT Input /
   Rebate account (103006 / 'VAT Input', company chain aware).
2. Reverse the absorbed-VAT landed costs on all receipts: the stock move
   values fall back to the net purchase price.  ``_secret_vat_topup_landed_cost``
   computes the desired per-product absorb of zero and posts negative
   adjustment landed costs for whatever was absorbed before.
3. Restore every vendor bill saved in the absorbed presentation (product
   line = Base + Tax, tax line deleted) to the standard shape: net product
   lines and proper VAT tax lines, so the Tax Report (BD) still shows base
   and tax, and the GL shows the VAT on the VAT Input account.  Obsolete
   '... - Absorbed VAT' memo entries are removed.

Everything is idempotent: re-running changes nothing.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. VAT Input repartition for all purchase VAT taxes.
    env['account.tax'].sudo()._secret_vat_setup_bd_tax_grids()

    # 2. Reverse absorbed-VAT landed costs (stock back to net price).
    #    Computed from the ACTUAL adjustment lines of previous versions
    #    (never from the desired absorb): the desired absorb is now always
    #    zero, so reverse exactly what was absorbed, whatever the tax
    #    repartitions resolve to.
    lc_product = env['account.move']._secret_vat_get_lc_product()
    absorbed_lcs = env['stock.landed.cost'].sudo().search([
        ('cost_lines.product_id', '=', lc_product.id),
        ('state', '=', 'done'),
    ])
    pickings = absorbed_lcs.picking_ids
    reversed_lcs = 0
    for picking in pickings:
        try:
            with env.cr.savepoint():
                existing_lines = absorbed_lcs.filtered(
                    lambda lc: picking in lc.picking_ids
                ).valuation_adjustment_lines.filtered(
                    lambda l: l.cost_line_id.product_id == lc_product)
                currency = picking.company_id.currency_id

                def reversal_account(line):
                    """Book the reversal Dr/Cr on the product's stock
                    valuation account in the PICKING's company.  The
                    historical cost line account may belong to another
                    (root) company and fail check_company — the booking
                    nets to zero either way."""
                    accounts = line.move_id.product_id.product_tmpl_id.with_company(
                        picking.company_id).get_product_accounts()
                    account = accounts.get('stock_valuation')
                    if account:
                        return account
                    return line.cost_line_id.account_id

                diffs = {}
                for line in existing_lines:
                    product = line.move_id.product_id
                    account = reversal_account(line)
                    entry = diffs.setdefault(product, [0.0, account])
                    entry[0] += line.additional_landed_cost
                diffs = {
                    product: (-currency.round(amount), account)
                    for product, (amount, account) in diffs.items()
                    if not currency.is_zero(amount) and account
                }
                if diffs:
                    picking._secret_vat_make_landed_cost_per_product(
                        diffs, adjustment=True)
                    reversed_lcs += 1
        except Exception:  # noqa: BLE001 - never block the upgrade
            _logger.exception(
                "secret_vat_tax 19.0.3.0.0: could not reverse landed cost of %s",
                picking.name)
    _logger.info(
        "secret_vat_tax 19.0.3.0.0: reversed absorbed-VAT landed costs on %d receipt(s).",
        reversed_lcs)

    # 3. Restore bills saved in the absorbed presentation.
    bills = env['account.move'].sudo().search([
        ('move_type', 'in', ('in_invoice', 'in_refund')),
        ('state', 'in', ('draft', 'posted')),
    ])
    fixed_bills = 0
    for bill in bills:
        try:
            with env.cr.savepoint():
                if not hasattr(bill, '_secret_vat_unabsorb_bills'):
                    continue  # 19.0.4.0.0 code: nothing to un-absorb anymore
                before = len(bill.line_ids)
                bill._secret_vat_unabsorb_bills()
                if len(bill.line_ids) != before:
                    fixed_bills += 1
        except Exception:  # noqa: BLE001 - never block the upgrade
            _logger.exception(
                "secret_vat_tax 19.0.3.0.0: could not un-absorb bill %s", bill.name)

    # 4. Sweep any memo entry left behind ('<bill> - Absorbed VAT').
    memos = env['account.move'].sudo().search([
        ('move_type', '=', 'entry'),
        ('ref', '=like', '% - Absorbed VAT'),
    ])
    for memo in memos:
        try:
            with env.cr.savepoint():
                memo.line_ids.remove_move_reconcile()
                if memo.state == 'posted':
                    memo.button_cancel()
                memo.button_draft()
                memo.unlink()
        except Exception:  # noqa: BLE001 - never block the upgrade
            _logger.exception(
                "secret_vat_tax 19.0.3.0.0: could not remove memo entry %s", memo.ref)

    _logger.info(
        "secret_vat_tax 19.0.3.0.0: recoverable-VAT policy applied; %d bill(s) "
        "restored to standard shape, %d memo entry(ies) removed.",
        fixed_bills, len(memos))
