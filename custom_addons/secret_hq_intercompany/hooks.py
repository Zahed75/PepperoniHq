import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def _select_income_account(env, company):
    """Return the best active income account for a product category."""
    Account = env["account.account"].with_company(company)
    # Prefer a real revenue/sales account over the clearing account.
    for keyword in ("Revenue", "Sales", "Income"):
        acc = Account.search(
            [
                ("account_type", "=", "income"),
                ("active", "=", True),
                ("name", "ilike", keyword),
            ],
            limit=1,
            order="code",
        )
        if acc:
            return acc
    # Fallback to the company's default income account.
    return company.income_account_id


def _select_expense_account(env, company):
    """Return the best active COGS account for a product category."""
    Account = env["account.account"].with_company(company)
    acc = Account.search(
        [
            ("account_type", "=", "expense_direct_cost"),
            ("active", "=", True),
            ("name", "ilike", "Cost of Goods"),
        ],
        limit=1,
        order="code",
    )
    if acc:
        return acc
    acc = Account.search(
        [
            ("account_type", "=", "expense_direct_cost"),
            ("active", "=", True),
        ],
        limit=1,
        order="code",
    )
    if acc:
        return acc
    # Fallback to the company's default expense account.
    return company.expense_account_id


def _post_init_setup_categories(env):
    """Set FIFO + automated valuation + per-company accounts on MRP categories."""
    categories = env["product.category"].search(
        [
            (
                "name",
                "in",
                ["Raw Materials", "Semi-Finished Goods", "Finished Goods", "Hot Meal"],
            )
        ]
    )
    if not categories:
        _logger.warning("Manufacturing categories not found; skipping property setup.")
        return

    category_fields = set(env["product.category"]._fields.keys())
    companies = env["res.company"].search([])

    for company in companies:
        income = _select_income_account(env, company)
        expense = _select_expense_account(env, company)
        valuation = company.account_stock_valuation_id

        required = [income, expense, valuation]
        if not all(required):
            # Some companies (e.g. the demo "My Company") may not have a chart
            # of accounts installed.  That is expected on SH dev databases; do
            # not spam the build logs.
            _logger.info(
                "Skipping MRP category setup for company %s: no chart of accounts available.",
                company.name,
            )
            continue

        vals = {
            "property_cost_method": "fifo",
            "property_valuation": "real_time",
        }
        if "property_account_income_categ_id" in category_fields:
            vals["property_account_income_categ_id"] = income.id
        if "property_account_expense_categ_id" in category_fields:
            vals["property_account_expense_categ_id"] = expense.id
        if "property_stock_valuation_account_id" in category_fields:
            vals["property_stock_valuation_account_id"] = valuation.id

        for cat in categories:
            cat.with_company(company).write(vals)

        _logger.info(
            "Configured MRP categories for company %s using income=%s expense=%s.",
            company.name,
            income.code,
            expense.code,
        )


def _find_or_create_department_workcenters(env):
    """Return the three central-kitchen workcenters, creating them if missing.

    We first look for the standard codes (WC-BAKERY / WC-ICING / WC-HOT).
    If those are missing we fall back to name matching so that environments
    which already had Bakery / Icing / Hot Meal workcenters keep working.
    """
    Workcenter = env["mrp.workcenter"].with_context(active_test=False)

    hq_company = env.ref("base.main_company", raise_if_not_found=False)
    if not hq_company:
        return {}

    defs = {
        "bakery": {"code": "WC-BAKERY", "name": "Bakery Production", "alt": "Bakery"},
        "icing": {"code": "WC-ICING", "name": "Icing & Decoration", "alt": "Icing"},
        "hot": {"code": "WC-HOT", "name": "Hot Meal Production", "alt": "Hot Meal"},
    }

    result = {}
    for key, info in defs.items():
        wc = Workcenter.search([("code", "=", info["code"])], limit=1)
        if not wc:
            wc = Workcenter.search([("name", "ilike", info["name"])], limit=1)
        if not wc:
            wc = Workcenter.search([("name", "ilike", info["alt"])], limit=1)
        if not wc:
            wc = Workcenter.create({
                "name": info["name"],
                "code": info["code"],
                "company_id": hq_company.id,
                "time_efficiency": 100,
                "oee_target": 100,
                "time_start": 0.0,
                "time_stop": 0.0,
                "costs_hour": 0.0,
                "active": True,
            })
            _logger.info("Created workcenter %s (%s).", wc.name, wc.code)
        else:
            # Make sure the expected code is set (inherited environments may lack it).
            if not wc.code:
                wc.code = info["code"]
        result[key] = wc

    return result


def _archive_duplicate_workcenters(env):
    """Archive obsolete / duplicate workcenters created by earlier module versions."""
    Workcenter = env["mrp.workcenter"].with_context(active_test=True)
    # The old generic workcenter replaced by the three department centers.
    old_wc = env.ref("secret_hq_intercompany.workcenter_main_production", raise_if_not_found=False)
    if old_wc:
        old_wc.write({"active": False})

    # If both a plain "Bakery" and "Bakery Production" exist, keep the production one.
    name_pairs = [
        ("Bakery Production", ["Bakery", "Bakery Production Line"]),
        ("Icing & Decoration", ["Icing", "Icing and Decoration"]),
        ("Hot Meal Production", ["Hot Meal", "Hot Meal Line"]),
    ]
    for canonical_name, dup_names in name_pairs:
        canonical = Workcenter.search([("name", "=", canonical_name)], limit=1)
        if not canonical:
            continue
        duplicates = Workcenter.search([
            ("name", "in", dup_names),
            ("id", "!=", canonical.id),
        ])
        if duplicates:
            duplicates.write({"active": False})
            _logger.info("Archived duplicate workcenters: %s", ", ".join(duplicates.mapped("name")))


def _assign_bom_operations(env):
    """Add a default operation to existing central-kitchen BOMs that have none.

    The existing 309 BOMs already indicate their department in the BOM name.
    We classify by prefix and assign a matching workcenter + operation:

      - "Baking:", "SFG - Bakery:", "Sub SFG - Bakery:" -> Bakery Production
      - "ICING:"                                           -> Icing & Decoration
      - "Hot Meal BoM:"                                     -> Hot Meal Production
    """
    Workcenter = env["mrp.workcenter"].with_context(active_test=True)
    Bom = env["mrp.bom"]
    RoutingWorkcenter = env["mrp.routing.workcenter"]

    hq_company = env.ref("base.main_company", raise_if_not_found=False)
    if not hq_company:
        _logger.info("Main company not found; skipping BOM operation setup.")
        return

    _archive_duplicate_workcenters(env)
    wcs = _find_or_create_department_workcenters(env)
    if not wcs or len(wcs) < 3:
        _logger.info("Central-kitchen workcenters missing; skipping BOM operation setup.")
        return

    wc_bakery = wcs["bakery"]
    wc_icing = wcs["icing"]
    wc_hot = wcs["hot"]

    prefix_rules = [
        (("Baking:", "SFG - Bakery:", "Sub SFG - Bakery:"), wc_bakery, "Mix & Bake"),
        (("ICING:",), wc_icing, "Decorate & Pack"),
        (("Hot Meal BoM:",), wc_hot, "Cook & Pack"),
    ]

    # Central-kitchen BOMs are shared (company_id=False) or belong to HQ.
    boms_without_ops = Bom.search(
        [
            ("operation_ids", "=", False),
            ("company_id", "in", [hq_company.id, False]),
        ]
    )
    if not boms_without_ops:
        _logger.info("No BOMs without operations need default operations.")
        return

    created = 0
    skipped = 0
    for bom in boms_without_ops:
        name = (bom.display_name or "").strip()
        matched = False
        for prefixes, workcenter, operation_name in prefix_rules:
            if any(name.startswith(prefix) for prefix in prefixes):
                # For shared BOMs, force the HQ company so the workcenter link is valid.
                bom_vals = {"bom_id": bom.id, "name": operation_name, "workcenter_id": workcenter.id, "time_cycle_manual": 60.0, "time_mode": "manual"}
                if not bom.company_id:
                    bom.company_id = hq_company.id
                RoutingWorkcenter.create(bom_vals)
                created += 1
                matched = True
                break
        if not matched:
            skipped += 1

    _logger.info("Created default operations on %s BOMs, skipped %s (unrecognised prefix).", created, skipped)


def post_init_hook(env):
    """Run all setup steps after the module is installed."""
    _post_init_setup_categories(env)
    _assign_bom_operations(env)
