# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.3.0.

Fixes:
1. Fix BoM product UoM mismatches (e.g. CHEESE OMELET LRG BoM UoM was 'ml'
   instead of 'Units') — enables stock consumption on POS sale
2. Fix BoM line UoM category mismatches where the component product UoM category
   differs from the BoM line UoM category (e.g. FRESH MILK in kg but BoM
   line says ml) — prevents "Not Available" in manufacturing orders
3. Assign income/expense accounts to POS discount/loyalty service products
   (e.g. "10% on your order") that are missing them — fixes POS session
   closing error "Please define income account for this product"
4. Assign default AR/AP accounts to partners missing them — fixes POS
   customer creation error "Missing required fields" on outlets
5. Ensure all Kit BoM component products have type='consu' so they
   generate stock moves when the parent kit is sold via POS
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Fix BoM product UoM mismatches
    _fix_bom_uom(env)

    # 2. Fix BoM line UoM category mismatches
    _fix_bom_line_uom_mismatch(env)

    # 3. Fix BoMs pointing to non-existent product templates
    _fix_bom_product_template(env)

    # 4. Fix POS discount/loyalty service products missing income accounts
    _fix_discount_product_accounts(env)

    # 5. Fix partners missing AR/AP accounts
    _fix_partner_accounts(env)

    # 6. Ensure Kit BoM component products are 'consu' type
    _fix_kit_component_types(env)

    cr.commit()


def _fix_bom_uom(env):
    """Fix BoMs where the product UoM doesn't match the BoM UoM."""
    Bom = env["mrp.bom"]
    all_boms = Bom.search([])
    fixed = []
    for bom in all_boms:
        product_uom = bom.product_tmpl_id.uom_id
        bom_uom = bom.product_uom_id
        product_uom_root = product_uom.parent_path.split("/")[0] if product_uom.parent_path else ""
        bom_uom_root = bom_uom.parent_path.split("/")[0] if bom_uom.parent_path else ""
        if product_uom_root != bom_uom_root:
            _logger.warning(
                "BoM %s (product %s): BoM UoM %s (root %s) != product UoM %s (root %s). Fixing to %s.",
                bom.id, bom.product_tmpl_id.name,
                bom_uom.name, bom_uom_root,
                product_uom.name, product_uom_root,
                product_uom.name,
            )
            bom.product_uom_id = product_uom.id
            fixed.append(bom.product_tmpl_id.name)
    if fixed:
        _logger.info("Fixed BoM UoM for: %s", ", ".join(fixed))
    else:
        _logger.info("No BoM UoM mismatches found.")


def _fix_bom_line_uom_mismatch(env):
    """Fix BoM lines where the component UoM category doesn't match the product UoM category."""
    BomLine = env["mrp.bom.line"]
    all_lines = BomLine.search([])
    fixed = []
    for line in all_lines:
        product_uom = line.product_id.uom_id
        line_uom = line.product_uom_id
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


def _fix_bom_product_template(env):
    """Fix BoMs pointing to non-existent product templates.

    Some BoMs reference product templates that no longer exist (e.g. after
    a database restore or product merge).  This causes the Kit BoM to not
    be found when the product is sold via POS.
    """
    Bom = env["mrp.bom"]
    Template = env["product.template"]

    # Find BoMs with missing product templates
    all_boms = Bom.search([])
    fixed = []
    for bom in all_boms:
        if not bom.product_tmpl_id.exists():
            # Try to find a product template with the same name
            name = bom.product_tmpl_id.name
            if name:
                correct_template = Template.search([('name', '=', name)], limit=1)
                if correct_template:
                    _logger.warning(
                        "BoM %s: product template %s (ID %s) doesn't exist. "
                        "Re-pointing to template %s (ID %s).",
                        bom.id, name, bom.product_tmpl_id.id,
                        correct_template.name, correct_template.id,
                    )
                    bom.product_tmpl_id = correct_template.id
                    fixed.append(f"{name} (BoM {bom.id})")
    if fixed:
        _logger.info("Fixed BoM product templates: %s", ", ".join(fixed))
    else:
        _logger.info("No BoMs with missing product templates found.")


def _fix_discount_product_accounts(env):
    """Assign income/expense accounts to discount/loyalty service products."""
    Template = env["product.template"]
    Account = env["account.account"]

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
            if not tmpl_c.property_account_income_id:
                acc = Account.with_company(company).search([
                    ("code", "=", "401011"),
                    ("account_type", "=", "income"),
                ], limit=1)
                if not acc:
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
            if not tmpl_c.property_account_expense_id:
                acc = Account.with_company(company).search([
                    ("code", "=", "501000"),
                    ("account_type", "=", "expense_direct_cost"),
                ], limit=1)
                if acc:
                    tmpl_c.property_account_expense_id = acc


def _fix_partner_accounts(env):
    """Assign default AR/AP accounts to partners missing them.

    POS customer creation fails with 'Missing required fields' when the
    partner has no receivable/payable account set for the current company.
    """
    Account = env["account.account"]
    Partner = env["res.partner"]

    companies = env["res.company"].search([("chart_template", "!=", False)])
    account_cache = {}
    for company in companies:
        account_cache[company.id] = {}
        for code, acc_type in (("102001", "asset_receivable"), ("201001", "liability_payable")):
            acc = Account.with_company(company).search([
                ("code", "=", code),
                ("account_type", "=", acc_type),
            ], limit=1)
            if acc:
                account_cache[company.id][code] = acc

    partners = Partner.search([
        "|",
        ("is_company", "=", True),
        ("parent_id", "=", False),
        "|",
        ("property_account_receivable_id", "=", False),
        ("property_account_payable_id", "=", False),
    ])

    fixed_count = 0
    for partner in partners:
        for company in companies:
            cache = account_cache.get(company.id, {})
            ar_acc = cache.get("102001")
            ap_acc = cache.get("201001")
            if not ar_acc or not ap_acc:
                continue
            partner_c = partner.with_company(company)
            if not partner_c.property_account_receivable_id:
                partner_c.property_account_receivable_id = ar_acc
                fixed_count += 1
            if not partner_c.property_account_payable_id:
                partner_c.property_account_payable_id = ap_acc
                fixed_count += 1

    _logger.info("Fixed AR/AP accounts on %d partner-company pairs.", fixed_count)


def _fix_kit_component_types(env):
    """Ensure all Kit BoM component products have type='consu'.

    In Odoo 19, the mrp module's _generate_move_phantom() only creates
    stock moves for components with type='consu'.  If a component is
    'service', it is silently skipped and stock is never consumed.
    """
    Bom = env["mrp.bom"]
    Template = env["product.template"]

    kit_boms = Bom.search([("type", "=", "phantom")])
    if not kit_boms:
        _logger.info("No Kit BoMs found.")
        return

    # Collect all component product template IDs from Kit BoMs
    component_tmpl_ids = set()
    for bom in kit_boms:
        for line in bom.bom_line_ids:
            component_tmpl_ids.add(line.product_id.product_tmpl_id.id)

    if not component_tmpl_ids:
        return

    # Find components that are NOT 'consu'
    non_consu = Template.search([
        ("id", "in", list(component_tmpl_ids)),
        ("type", "!=", "consu"),
    ])

    if not non_consu:
        _logger.info("All Kit BoM component products are already 'consu' type.")
        return

    _logger.info(
        "Converting %d Kit BoM component products to 'consu' type:", len(non_consu))
    for tmpl in non_consu:
        _logger.info("  - %s (ID: %d, was: %s)", tmpl.name, tmpl.id, tmpl.type)
        tmpl.type = "consu"

    _logger.info("Converted %d Kit BoM component products to 'consu'.", len(non_consu))
