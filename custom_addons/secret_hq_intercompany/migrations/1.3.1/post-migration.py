# Copyright 2026 Syscomatic
"""Post-migration for secret_hq_intercompany 1.3.1.

Fixes:
1. UoM mismatches on OPEN manufacturing orders (created before the 1.3.0 BoM
   fixes): raw moves whose UoM family differs from the component product's UoM
   compared forecast (move UoM) against demand (product UoM), so components
   showed "Not Available" while stock was available.  The move UoM is aligned
   with the product UoM (the quantity number is kept, same rule as 1.3.0).
2. Kit BoM parent products and components must be storable goods
   (type='consu' AND is_storable=True).  1.3.0 only set the type, so converted
   components still produced no quant movements when a kit was sold via POS.
3. Re-run the company defaults: every company (including outlet branches) now
   gets AR/AP ir.default fallbacks (102001 / 201001 through the company chain)
   and the default POS receivable account — POS customer creation works in
   every outlet with just a name and phone number.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})

    _fix_open_mo_uoms(env)
    _fix_kit_stockability(env)
    env["res.company"]._ensure_company_defaults()

    cr.commit()


def _uom_root(uom):
    return uom.parent_path.split("/")[0] if uom and uom.parent_path else ""


def _fix_open_mo_uoms(env):
    """Align UoMs on open manufacturing orders with their products."""
    Production = env["mrp.production"]
    open_mos = Production.search([
        ("state", "in", ("draft", "confirmed", "progress", "to_close")),
    ])
    fixed_mo = 0
    fixed_moves = 0
    for mo in open_mos:
        product_uom = mo.product_id.uom_id
        if product_uom and mo.product_uom_id and _uom_root(product_uom) != _uom_root(mo.product_uom_id):
            _logger.warning(
                "MO %s (product %s): MO UoM %s incompatible with product UoM %s; fixed.",
                mo.name, mo.product_id.display_name,
                mo.product_uom_id.name, product_uom.name)
            mo.with_context(secret_uom_fix=True).product_uom_id = product_uom.id
            fixed_mo += 1
        for move in mo.move_raw_ids.filtered(lambda m: m.state not in ("done", "cancel")):
            comp_uom = move.product_id.uom_id
            if comp_uom and move.product_uom and _uom_root(comp_uom) != _uom_root(move.product_uom):
                _logger.warning(
                    "MO %s raw move (component %s): move UoM %s incompatible with "
                    "product UoM %s; fixed.",
                    mo.name, move.product_id.display_name,
                    move.product_uom.name, comp_uom.name)
                move.with_context(secret_uom_fix=True).product_uom = comp_uom.id
                fixed_moves += 1
    _logger.info(
        "MO UoM fix: %d manufacturing order(s), %d raw move(s) corrected.",
        fixed_mo, fixed_moves)


def _fix_kit_stockability(env):
    """Ensure kit BoM parents and components are storable goods.

    In Odoo 19 a product only touches stock quants when type='consu' AND
    is_storable=True.  Kit parents must be storable so the POS creates a
    picking (whose move then explodes into components), and components must
    be storable so the exploded moves actually decrement inventory.
    """
    kit_boms = env["mrp.bom"].search([("type", "=", "phantom")])
    if not kit_boms:
        _logger.info("No Kit BoMs found.")
        return

    templates = env["product.template"].browse()
    for bom in kit_boms:
        templates |= bom.product_tmpl_id
        templates |= bom.bom_line_ids.product_id.product_tmpl_id

    fixed = 0
    for tmpl in templates:
        vals = {}
        if tmpl.type != "consu":
            vals["type"] = "consu"
        if "is_storable" in tmpl._fields and not tmpl.is_storable:
            vals["is_storable"] = True
        if not vals:
            continue
        try:
            with env.cr.savepoint():
                tmpl.write(vals)
            fixed += 1
            _logger.info("Kit product %s (ID %d): set %s.", tmpl.name, tmpl.id, vals)
        except Exception:  # noqa: BLE001 - e.g. products with stock history
            _logger.exception(
                "Could not make kit product %s (ID %d) storable; fix it manually.",
                tmpl.name, tmpl.id)
    _logger.info("Kit stockability: %d product(s) corrected.", fixed)
