import logging

from odoo import api, SUPERUSER_ID, _
from odoo.tools.float_utils import float_compare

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


def _find_or_create_workcenter(env, code, name, company_id, alt_name=None):
    """Return a workcenter by code, creating it if missing."""
    Workcenter = env["mrp.workcenter"].with_context(active_test=False)
    wc = Workcenter.search([("code", "=", code)], limit=1)
    if not wc and alt_name:
        wc = Workcenter.search([("name", "ilike", alt_name)], limit=1)
    if not wc:
        wc = Workcenter.search([("name", "ilike", name)], limit=1)
    if not wc:
        # Pick a working-hours calendar belonging to the target company so the
        # workcenter stays company-consistent.
        calendar = env["resource.calendar"].search([
            ("company_id", "=", company_id),
        ], limit=1, order="id")
        if not calendar:
            calendar = env["resource.calendar"].search([
                ("company_id", "in", [company_id, False]),
            ], limit=1, order="id")
        wc = Workcenter.create({
            "name": name,
            "code": code,
            "company_id": company_id,
            "resource_calendar_id": calendar.id if calendar else False,
            "time_efficiency": 100,
            "oee_target": 100,
            "time_start": 0.0,
            "time_stop": 0.0,
            "costs_hour": 0.0,
            "active": True,
        })
        _logger.info("Created workcenter %s (%s).", wc.name, wc.code)
    elif not wc.code:
        wc.code = code
    return wc


def _get_production_unit_company(env):
    """Return the 'Production Unit' company, falling back to the main company."""
    production_unit = env["res.company"].search([("name", "=", "Production Unit")], limit=1)
    if production_unit:
        return production_unit
    return env.ref("base.main_company", raise_if_not_found=False)


def _find_or_create_department_workcenters(env):
    """Return the production workcenters, creating them if missing.

    We first look for the standard codes.  If those are missing we fall back
    to name matching so inherited environments keep working.  Workcenters are
    created/moved under the Production Unit company so users working in that
    company can read them.
    """
    production_unit = _get_production_unit_company(env)
    if not production_unit:
        return {}

    workcenters = {
        "bakery": _find_or_create_workcenter(env, "WC-BAKERY", "Bakery Production", production_unit.id, "Bakery"),
        "icing": _find_or_create_workcenter(env, "WC-ICING", "Icing & Decoration", production_unit.id, "Icing"),
        "hot": _find_or_create_workcenter(env, "WC-HOT", "Hot Meal Production", production_unit.id, "Hot Meal"),
    }
    # Ensure existing workcenters are moved to Production Unit if they were
    # created under a different company in earlier module versions.
    calendar = env["resource.calendar"].search([
        ("company_id", "=", production_unit.id),
    ], limit=1, order="id")
    if not calendar:
        calendar = env["resource.calendar"].search([
            ("company_id", "in", [production_unit.id, False]),
        ], limit=1, order="id")
    calendar_id = calendar.id if calendar else False
    for wc in workcenters.values():
        if wc and wc.company_id != production_unit:
            try:
                wc.write({"company_id": production_unit.id, "resource_calendar_id": calendar_id})
            except Exception:
                _logger.warning("Could not move workcenter %s to Production Unit.", wc.name, exc_info=True)
    return workcenters


def _archive_duplicate_workcenters(env):
    """Archive obsolete / duplicate workcenters, keeping exactly 3 canonical ones.

    We keep one workcenter per canonical code (WC-BAKERY, WC-ICING, WC-HOT).
    The keeper is preferred in this order:
      1. Active and already under Production Unit with the canonical code.
      2. Active and already under Production Unit.
      3. Active, regardless of company.
      4. Any remaining record.
    All other matching workcenters (same code, same canonical name, or known
    alias) are archived, including duplicates created by earlier module versions
    or database restores.  Archiving failures are logged but do not block the
    install/upgrade.
    """
    Workcenter = env["mrp.workcenter"].with_context(active_test=False)
    production_unit = _get_production_unit_company(env)
    target_company_id = production_unit.id if production_unit else False

    # The old generic workcenter replaced by the department centers.
    old_wc = env.ref("secret_hq_intercompany.workcenter_main_production", raise_if_not_found=False)
    if old_wc:
        try:
            old_wc.write({"active": False})
        except Exception:
            _logger.warning("Could not archive old main production workcenter.", exc_info=True)

    canonical_wcs = [
        ("WC-BAKERY", "Bakery Production", ["Bakery", "Bakery Production Line"]),
        ("WC-ICING", "Icing & Decoration", ["Icing", "Icing and Decoration"]),
        ("WC-HOT", "Hot Meal Production", ["Hot Meal", "Hot Meal Line"]),
    ]

    archived_names = []
    for code, name, aliases in canonical_wcs:
        names = [name] + aliases
        candidates = Workcenter.search(["|", ("code", "=", code), ("name", "in", names)])
        if not candidates:
            continue

        # Prefer canonical code + Production Unit + active.
        keep = candidates.filtered(
            lambda wc: wc.active and wc.code == code and wc.company_id.id == target_company_id
        )
        if not keep:
            keep = candidates.filtered(lambda wc: wc.active and wc.company_id.id == target_company_id)
        if not keep:
            keep = candidates.filtered(lambda wc: wc.active)
        if not keep:
            keep = candidates[:1]
        keep = keep[0]

        # Ensure canonical values on the keeper and move it to Production Unit.
        vals = {"active": True}
        if keep.code != code:
            vals["code"] = code
        if keep.name != name:
            vals["name"] = name
        if production_unit and keep.company_id != production_unit:
            calendar = env["resource.calendar"].search([
                ("company_id", "=", production_unit.id),
            ], limit=1, order="id") or env["resource.calendar"].search([
                ("company_id", "in", [production_unit.id, False]),
            ], limit=1, order="id")
            vals["company_id"] = production_unit.id
            vals["resource_calendar_id"] = calendar.id if calendar else False
        if len(vals) > 1:
            keep.write(vals)

        to_archive = candidates - keep
        if to_archive:
            for dup in to_archive:
                try:
                    dup.write({"active": False})
                    archived_names.append(dup.name)
                except Exception:
                    _logger.warning("Could not archive duplicate workcenter %s (id=%s).", dup.name, dup.id, exc_info=True)

    if archived_names:
        _logger.info("Archived duplicate workcenters: %s", ", ".join(archived_names))

    # Remove the temporary Beverage Bar workcenter introduced by an earlier
    # version.  Beverage items will be produced on Hot Meal Production.
    beverage_bar = Workcenter.search([("code", "=", "WC-BEVERAGE")], limit=1)
    if beverage_bar:
        hot_meal = Workcenter.search([("code", "=", "WC-HOT")], limit=1)
        if hot_meal:
            env["mrp.routing.workcenter"].search([
                ("workcenter_id", "=", beverage_bar.id),
            ]).write({"workcenter_id": hot_meal.id, "name": "Cook & Pack"})
        try:
            beverage_bar.write({"active": False})
            _logger.info("Archived Beverage Bar workcenter (user requested 3 work centers).")
        except Exception:
            _logger.warning("Could not archive Beverage Bar; it may be linked to existing work orders.")


def _assign_bom_operations(env):
    """Add a default operation to every BOM that has none.

    Classification is category-first, then BOM-name fallback, so both central
    kitchen BOMs and outlet BOMs get a usable workcenter operation.

      - Bakery categories / names                    -> Bakery Production
      - Icing / decoration categories / names      -> Icing & Decoration
      - Beverage categories / names                -> Beverage Bar
      - Hot meal / kitchen / default outlet        -> Hot Meal Production
    """
    Workcenter = env["mrp.workcenter"].with_context(active_test=True)
    Bom = env["mrp.bom"]
    RoutingWorkcenter = env["mrp.routing.workcenter"]

    production_unit = _get_production_unit_company(env)
    if not production_unit:
        _logger.info("Production Unit company not found; skipping BOM operation setup.")
        return

    _archive_duplicate_workcenters(env)
    wcs = _find_or_create_department_workcenters(env)
    if not wcs or len(wcs) < 3:
        _logger.info("Department workcenters missing; skipping BOM operation setup.")
        return

    wc_bakery = wcs["bakery"]
    wc_icing = wcs["icing"]
    wc_hot = wcs["hot"]

    # Category names -> (workcenter, operation name)
    # Only three production workcenters are used: Bakery, Icing, Hot Meal.
    # Beverage and general outlet items are prepared on Hot Meal Production.
    category_map = {
        "raw materials": None,
        "semi-finished goods": None,
        # Central kitchen / generic food categories
        "finished goods": (wc_hot, "Prepare & Pack"),
        "hot meal": (wc_hot, "Cook & Pack"),
        # Outlet sub-categories
        "outlet / breakfast": (wc_hot, "Prepare Breakfast"),
        "outlet / cake": (wc_bakery, "Bake & Decorate"),
        "outlet / chicken": (wc_hot, "Cook Chicken"),
        "outlet / chocolate iced": (wc_icing, "Ice & Pack"),
        "outlet / coffee & frappuccino": (wc_hot, "Prepare Beverage"),
        "outlet / indian menu (kebab)": (wc_hot, "Grill & Serve"),
        "outlet / milkshake & smoothie": (wc_hot, "Prepare Beverage"),
        "outlet / mojito & lemonade": (wc_hot, "Prepare Beverage"),
        "outlet / pasta": (wc_hot, "Cook & Plate"),
        "outlet / pizza": (wc_bakery, "Bake Pizza"),
        "outlet / premium": (wc_hot, "Premium Prep"),
        "outlet / rice bowl": (wc_hot, "Cook Rice Bowl"),
        "outlet / salad": (wc_icing, "Prepare Salad"),
        "outlet / sandwich & burger": (wc_hot, "Assemble & Grill"),
        "outlet / soup": (wc_hot, "Cook Soup"),
        "outlet / starter": (wc_hot, "Prep Starter"),
        "outlet / tea": (wc_hot, "Prepare Tea"),
        "outlet / western": (wc_hot, "Cook Western"),
        # Loose categories used on some products
        "indian menu (kebab)": (wc_hot, "Grill & Serve"),
        "sauce": (wc_hot, "Prepare Sauce"),
        "salad": (wc_icing, "Prepare Salad"),
        "coffee & frappuccino": (wc_hot, "Prepare Beverage"),
        "beverage / general": (wc_hot, "Prepare Beverage"),
        "sellable product": (wc_hot, "Cook & Pack"),
        "general": (wc_hot, "Prepare"),
    }

    prefix_rules = [
        (("Baking:", "Bakery BoM:", "SFG - Bakery:", "Sub SFG - Bakery:"), wc_bakery, "Mix & Bake"),
        (("ICING:", "Icing BoM:"), wc_icing, "Decorate & Pack"),
        (("Hot Meal BoM:", "Hot Meal:"), wc_hot, "Cook & Pack"),
    ]

    def _classify_bom(bom):
        category = (bom.product_tmpl_id.categ_id.complete_name or "").strip().lower()
        mapped = category_map.get(category)
        if mapped:
            return mapped

        # Fallback by product name heuristics.
        name = (bom.product_tmpl_id.display_name or "").strip().lower()
        if any(k in name for k in ("pizza", "bread", "cake", "muffin", "croissant", "danish", "cookie")):
            return (wc_bakery, "Bake")
        if any(k in name for k in ("salad", "sauce", "dressing")):
            return (wc_icing, "Prepare")
        return (wc_hot, "Cook & Pack")

    # Only touch shared / Production Unit BOMs so we do not violate company
    # constraints by attaching workcenters to outlet-company BOMs.
    boms_without_ops = Bom.search([
        ("operation_ids", "=", False),
        ("company_id", "in", [production_unit.id, False]),
    ])
    if not boms_without_ops:
        _logger.info("No BOMs without operations need default operations.")
        return

    created = 0
    skipped = 0
    for bom in boms_without_ops:
        name = (bom.display_name or "").strip()
        matched = False

        # Shared BOMs need a company before a workcenter operation can be linked.
        if not bom.company_id:
            bom.company_id = production_unit.id

        # 1) Central-kitchen BOMs are recognised by name prefix.
        for prefixes, workcenter, operation_name in prefix_rules:
            if any(name.startswith(prefix) for prefix in prefixes):
                RoutingWorkcenter.create({
                    "bom_id": bom.id,
                    "name": operation_name,
                    "workcenter_id": workcenter.id,
                    "time_cycle_manual": 60.0,
                    "time_mode": "manual",
                })
                created += 1
                matched = True
                break

        if matched:
            continue

        # 2) Outlet / finished-goods BOMs are classified by category.
        workcenter, operation_name = _classify_bom(bom)
        if workcenter:
            RoutingWorkcenter.create({
                "bom_id": bom.id,
                "name": operation_name,
                "workcenter_id": workcenter.id,
                "time_cycle_manual": 60.0,
                "time_mode": "manual",
            })
            created += 1
        else:
            skipped += 1

    _logger.info("Created default operations on %s BOMs, skipped %s.", created, skipped)


def _enable_delivery_receipt_sync(env):
    """Turn on automatic quantity/lot sync for intercompany receipts."""
    companies = env["res.company"].search([
        "|",
        ("intercompany_generate_sales_orders", "=", True),
        ("intercompany_generate_purchase_orders", "=", True),
    ])
    if companies:
        companies.write({"intercompany_sync_delivery_receipt": True})


def _fix_intercompany_purchase_journals(env):
    """Ensure every company uses its own purchase journal for intercompany bills.

    Backup/restored databases sometimes store another company's journal in this
    field, which makes Odoo's auto-generated intercompany bills fail the
    company-consistency check.
    """
    purchase_journals = env["account.journal"].search([("type", "=", "purchase")])
    journal_by_company = {j.company_id: j for j in purchase_journals}
    for company in env["res.company"].search([]):
        own_journal = journal_by_company.get(company)
        if own_journal and company.intercompany_purchase_journal_id.company_id != company:
            company.intercompany_purchase_journal_id = own_journal


def _fix_zero_valued_intercompany_stock(env):
    """Revalue zero-cost incoming stock that would break intercompany transfers.

    When a FIFO / AVCO product has a positive standard price but zero total
    stock value (usually caused by an inventory adjustment performed before the
    cost was set), validating an intercompany delivery drives the seller's cost
    down to zero.  This helper creates the required `product.value` revaluation
    records so the stock is valued at the current standard price.
    """
    ProductValue = env["product.value"]
    StockMove = env["stock.move"]
    products = env["product.product"].search([("is_storable", "=", True)])
    fixed_moves = 0
    skipped_products = 0
    for product in products:
        if product.cost_method not in ("fifo", "average"):
            continue
        if float_compare(product.qty_available, 0.0, precision_rounding=product.uom_id.rounding) <= 0:
            continue
        if float_compare(product.total_value, 0.0, precision_rounding=product.cost_currency_id.rounding) > 0:
            continue
        if float_compare(product.standard_price, 0.0, precision_rounding=product.cost_currency_id.rounding) <= 0:
            skipped_products += 1
            continue

        # Only fix products that have at least one done inter-company outgoing move.
        has_interco_out = StockMove.search_count([
            ("product_id", "=", product.id),
            ("is_out", "=", True),
            ("state", "=", "done"),
            ("sale_line_id.order_id.is_intercompany", "=", True),
        ])
        if not has_interco_out:
            continue

        incoming_move = StockMove.search([
            ("product_id", "=", product.id),
            ("is_in", "=", True),
            ("state", "=", "done"),
            ("value", "=", 0.0),
        ], order="date, id", limit=1)
        if not incoming_move or ProductValue.search_count([("move_id", "=", incoming_move.id)]):
            continue

        new_value = incoming_move.product_qty * product.standard_price
        ProductValue.create({
            "product_id": product.id,
            "move_id": incoming_move.id,
            "value": new_value,
            "date": incoming_move.date,
            "description": _(
                "Migration 1.2.0: restored valuation to %(price)s per unit for intercompany transfers",
                price=product.standard_price,
            ),
        })
        fixed_moves += 1

    if fixed_moves:
        _logger.info("Fixed zero-valued stock for %s intercompany product(s).", fixed_moves)
    if skipped_products:
        _logger.info(
            "Skipped %s product(s) with zero total value and zero standard price (no reference cost).",
            skipped_products,
        )


def post_init_hook(env):
    """Run all setup steps after the module is installed."""
    _post_init_setup_categories(env)
    _assign_bom_operations(env)
    _enable_delivery_receipt_sync(env)
    _fix_intercompany_purchase_journals(env)
    _fix_zero_valued_intercompany_stock(env)
    env["res.company"]._ensure_company_defaults()
