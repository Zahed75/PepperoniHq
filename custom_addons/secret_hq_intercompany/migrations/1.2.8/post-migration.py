# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.2.8.

Fixes:
1. Assign income/expense accounts to POS discount/loyalty service products
   (e.g. "10% on your order") that are missing them — these block POS session
   closing with "Please define income account for this product".
2. Fix Kit BoM product UoM mismatch (e.g. CHEESE OMELET LRG BoM UoM was 'ml'
   instead of 'Units') — prevents stock consumption on POS sale.
3. Fix BoM line UoM mismatches where the component product UoM category
   differs from the BoM line UoM category (e.g. FRESH MILK in kg but BoM
   line says ml) — prevents "Not Available" in manufacturing orders.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})

    # ------------------------------------------------------------------
    # 1. Fix POS discount/loyalty service products missing income accounts
    # ------------------------------------------------------------------
    _fix_discount_product_accounts(env)

    # ------------------------------------------------------------------
    # 2. Fix Kit BoM product UoM mismatches
    # ------------------------------------------------------------------
    _fix_kit_bom_uom(env)

    # ------------------------------------------------------------------
    # 3. Fix BoM line UoM category mismatches
    # ------------------------------------------------------------------
    _fix_bom_line_uom_mismatch(env)

    cr.commit()


def _fix_discount_product_accounts(env):
    """Assign income/expense accounts to discount/loyalty service products.

    These products are used by POS discount programs but are not marked
    available_in_pos, so the existing _ensure_pos_product_accounts() skips
    them.  Without an income account, POS session closing fails with
    "Please define income account for this product".
    """
    Template = env["product.template"]
    Account = env["account.account"]

    # Find discount-like products (service or consumable) with no income account
    discount_products = Template.search([
        ("type", "in", ["service", "consu"]),
        "|", ("property_account_income_id", "=", False),
        "|", ("name", "ilike", "%on your order%"),
        "|", ("name", "ilike", "%discount%"),
        ("name", "ilike", "%off%"),
    ])

    if not discount_products:
        _logger.info("No discount products missing income accounts found.")
        return

    companies = env["res.company"].search([("chart_template", "!=", False)])

    for tmpl in discount_products:
        for company in companies:
            tmpl_c = tmpl.with_company(company)
            # Income account: use "Sales Discounts & Allowances" (401011)
            if not tmpl_c.property_account_income_id:
                acc = Account.with_company(company).search([
                    ("code", "=", "401011"),
                    ("account_type", "=", "income"),
                ], limit=1)
                if not acc:
                    # Fallback to general sales
                    acc = Account.with_company(company).search([
                        ("code", "=", "401000"),
                        ("account_type", "=", "income"),
                    ], limit=1)
                if acc:
                    tmpl_c.property_account_income_id = acc
                    _logger.info(
                        "Set income account %s on discount product %s for company %s",
                        acc.code, tmpl.name, company.name,
                    )

            # Expense account: use general COGS
            if not tmpl_c.property_account_expense_id:
                acc = Account.with_company(company).search([
                    ("code", "=", "501000"),
                    ("account_type", "=", "expense_direct_cost"),
                ], limit=1)
                if acc:
                    tmpl_c.property_account_expense_id = acc


def _fix_kit_bom_uom(env):
    """Fix Kit BoMs where the product UoM doesn't match the BoM UoM.

    E.g. CHEESE OMELET LRG has product UoM = Units but BoM UoM = ml.
    This prevents stock consumption when the product is sold via POS.
    """
    Bom = env["mrp.bom"]

    # Find Kit BoMs where BoM UoM category != product UoM category
    kit_boms = Bom.search([("type", "=", "phantom")])

    fixed = []
    for bom in kit_boms:
        product_uom = bom.product_tmpl_id.uom_id
        bom_uom = bom.product_uom_id

        # Check if UoM categories match (same parent_path root)
        product_uom_root = product_uom.parent_path.split("/")[0] if product_uom.parent_path else ""
        bom_uom_root = bom_uom.parent_path.split("/")[0] if bom_uom.parent_path else ""

        if product_uom_root != bom_uom_root:
            _logger.warning(
                "Kit BoM %s (product %s): BoM UoM %s (root %s) != product UoM %s (root %s). Fixing to %s.",
                bom.id, bom.product_tmpl_id.name,
                bom_uom.name, bom_uom_root,
                product_uom.name, product_uom_root,
                product_uom.name,
            )
            bom.product_uom_id = product_uom.id
            fixed.append(bom.product_tmpl_id.name)

    if fixed:
        _logger.info("Fixed Kit BoM UoM for: %s", ", ".join(fixed))
    else:
        _logger.info("No Kit BoM UoM mismatches found.")


def _fix_bom_line_uom_mismatch(env):
    """Fix BoM lines where the component UoM category doesn't match the product UoM category.

    E.g. FRESH MILK has product UoM = kg but BoM line says ml.
    This causes "Not Available" in manufacturing orders because Odoo
    cannot convert between different UoM categories.
    """
    BomLine = env["mrp.bom.line"]

    # Find all BoM lines
    all_lines = BomLine.search([])

    fixed = []
    for line in all_lines:
        product_uom = line.product_id.uom_id
        line_uom = line.product_uom_id

        # Check if UoM categories match
        product_uom_root = product_uom.parent_path.split("/")[0] if product_uom.parent_path else ""
        line_uom_root = line_uom.parent_path.split("/")[0] if line_uom.parent_path else ""

        if product_uom_root != line_uom_root:
            _logger.warning(
                "BoM line %s (BoM %s, product %s): line UoM %s (root %s) != product UoM %s (root %s). Fixing to %s.",
                line.id, line.bom_id.id, line.product_id.name,
                line_uom.name, line_uom_root,
                product_uom.name, product_uom_root,
                product_uom.name,
            )
            line.product_uom_id = product_uom.id
            fixed.append(f"{line.bom_id.product_tmpl_id.name} -> {line.product_id.name}")

    if fixed:
        _logger.info("Fixed BoM line UoM mismatches: %s", ", ".join(fixed))
    else:
        _logger.info("No BoM line UoM mismatches found.")
