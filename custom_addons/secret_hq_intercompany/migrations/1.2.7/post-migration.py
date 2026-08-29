# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.2.7.

Deduplicate production workcenters and make sure the three canonical
workcenters live under the Production Unit company with a consistent
working-hours calendar.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    Workcenter = env["mrp.workcenter"].with_context(active_test=False)

    production_unit = env["res.company"].search([("name", "=", "Production Unit")], limit=1)
    target_company_id = production_unit.id if production_unit else False

    # Find the Production Unit working-hours calendar so workcenters stay
    # company-consistent when moved.
    calendar = env["resource.calendar"].search([
        ("company_id", "=", production_unit.id),
    ], limit=1, order="id") if production_unit else False
    if not calendar:
        calendar = env["resource.calendar"].search([
            ("company_id", "in", [production_unit.id, False] if production_unit else [False]),
        ], limit=1, order="id")
    calendar_id = calendar.id if calendar else False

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

        # Keep one canonical workcenter under Production Unit if possible.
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

        vals = {"active": True}
        if keep.code != code:
            vals["code"] = code
        if keep.name != name:
            vals["name"] = name
        if production_unit and keep.company_id != production_unit:
            vals["company_id"] = production_unit.id
            vals["resource_calendar_id"] = calendar_id
        if len(vals) > 1:
            keep.write(vals)

        to_archive = candidates - keep
        for dup in to_archive:
            try:
                dup.write({"active": False})
                archived_names.append(dup.name)
            except Exception:
                _logger.warning(
                    "Could not archive duplicate workcenter %s (id=%s).",
                    dup.name,
                    dup.id,
                    exc_info=True,
                )

    if archived_names:
        _logger.info("Archived duplicate workcenters during 1.2.7 migration: %s", ", ".join(archived_names))

    cr.commit()
