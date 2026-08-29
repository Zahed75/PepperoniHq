# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.2.6.

Move production workcenters from the main company to the Production Unit company
so users logged into Production Unit can access them in the Manufacturing
Work Centers Overview and on Manufacturing Orders.
"""


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})

    production_unit = env["res.company"].search([("name", "=", "Production Unit")], limit=1)
    if not production_unit:
        _logger = env.cr
        # Use the logger via the env pool if available; otherwise skip silently.
        import logging
        _logger = logging.getLogger(__name__)
        _logger.warning("Production Unit company not found; skipping workcenter migration.")
        return

    # Find the Production Unit working-hours calendar so workcenters stay
    # company-consistent when moved.
    calendar = env["resource.calendar"].search([
        ("company_id", "=", production_unit.id),
    ], limit=1, order="id")
    if not calendar:
        calendar = env["resource.calendar"].search([
            ("company_id", "in", [production_unit.id, False]),
        ], limit=1, order="id")
    calendar_id = calendar.id if calendar else False

    workcenters = env["mrp.workcenter"].with_context(active_test=False).search([
        ("code", "in", ["WC-BAKERY", "WC-ICING", "WC-HOT"]),
    ])
    if workcenters:
        workcenters.write({"company_id": production_unit.id, "resource_calendar_id": calendar_id})

    # Also move any active production workcenters by canonical names.
    active_workcenters = env["mrp.workcenter"].search([
        ("name", "in", ["Bakery Production", "Icing & Decoration", "Hot Meal Production"]),
        ("company_id", "!=", production_unit.id),
    ])
    if active_workcenters:
        active_workcenters.write({"company_id": production_unit.id, "resource_calendar_id": calendar_id})

    cr.commit()
