# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.2.6.

Move production workcenters from the main company to the Production Unit company
so users logged into Production Unit can access them in the Manufacturing
Work Centers Overview and on Manufacturing Orders. Also archive any duplicates
left behind by earlier versions.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})

    production_unit = env["res.company"].search([("name", "=", "Production Unit")], limit=1)
    if not production_unit:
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

    Workcenter = env["mrp.workcenter"].with_context(active_test=False)

    # Move canonical workcenters to Production Unit.
    workcenters = Workcenter.search([
        ("code", "in", ["WC-BAKERY", "WC-ICING", "WC-HOT"]),
    ])
    if workcenters:
        workcenters.write({"company_id": production_unit.id, "resource_calendar_id": calendar_id})

    # Move any active production workcenters by canonical names that are still
    # under another company.
    active_workcenters = Workcenter.search([
        ("name", "in", ["Bakery Production", "Icing & Decoration", "Hot Meal Production"]),
        ("company_id", "!=", production_unit.id),
    ])
    if active_workcenters:
        active_workcenters.write({"company_id": production_unit.id, "resource_calendar_id": calendar_id})

    # Deduplicate: keep one canonical workcenter per code/name and archive the rest.
    canonical_wcs = [
        ("WC-BAKERY", "Bakery Production"),
        ("WC-ICING", "Icing & Decoration"),
        ("WC-HOT", "Hot Meal Production"),
    ]
    archived_names = []
    for code, name in canonical_wcs:
        candidates = Workcenter.search(["|", ("code", "=", code), ("name", "=", name)])
        if not candidates:
            continue

        keep = candidates.filtered(lambda wc: wc.active and wc.company_id == production_unit)
        if not keep:
            keep = candidates.filtered(lambda wc: wc.active)
        if not keep:
            keep = candidates[:1]
        keep = keep[0]

        if keep.code != code or keep.name != name:
            keep.write({"code": code, "name": name})

        to_archive = candidates - keep
        if to_archive:
            to_archive.write({"active": False})
            archived_names.extend(to_archive.mapped("name"))

    if archived_names:
        _logger.info("Archived duplicate workcenters during migration: %s", ", ".join(archived_names))

    cr.commit()
