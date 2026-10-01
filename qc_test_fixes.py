"""Validation script for the six reported issues. Run with:
python -m odoo shell -d pepperoni_test_fixes --addons-path=odoo/addons,custom_addons \
  --db-filter=^pepperoni_test_fixes$ --no-http < qc_test_fixes.py
"""
import logging

from odoo.exceptions import UserError

_logger = logging.getLogger("qc")
logging.getLogger("qc").setLevel(logging.INFO)

results = []

def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}", flush=True)

env = env  # noqa: F821  (odoo shell)

company = env["res.company"].browse(1)

# ---------------------------------------------------------------- A. VAT valuation
beef = env["product.product"].search([("name", "=", "BEEF SHORT RIBS")], limit=1)
categ = beef.categ_id
vendor = env["res.partner"].search([("name", "=", "QC TEST VENDOR")], limit=1) \
    or env["res.partner"].create({"name": "QC TEST VENDOR"})

def mk_product(name):
    return env["product.product"].create({
        "name": name, "type": "consu", "is_storable": True, "categ_id": categ.id,
    })

p1 = mk_product("QC SHORT RIBS")
p2 = mk_product("QC SIRLOIN")
p3 = mk_product("QC STROGANOFF")

def co_tax(name):
    return env["account.tax"].search([("name", "=", name), ("company_id", "=", company.id)], limit=1)

tax15 = co_tax("Purchase VAT 15%")
tax75 = co_tax("Purchase VAT 7.5%")
vds5 = co_tax("VDS Goods 5%")
tds2 = co_tax("TDS Goods 2%")

po = env["purchase.order"].create({
    "partner_id": vendor.id,
    "company_id": company.id,
    "order_line": [
        (0, 0, {"product_id": p1.id, "product_qty": 4, "price_unit": 250.0,
                "tax_ids": [(6, 0, [tax15.id])]}),
        (0, 0, {"product_id": p2.id, "product_qty": 3, "price_unit": 356.0,
                "tax_ids": [(6, 0, [tax75.id])]}),
        (0, 0, {"product_id": p3.id, "product_qty": 10, "price_unit": 500.0,
                "tax_ids": [(6, 0, [tax15.id, vds5.id, tds2.id])]}),
    ],
})
check("PO totals (untaxed 7068 / VAT 980.10 / total 8048.10)",
      abs(po.amount_untaxed - 7068.0) < 0.01
      and abs(po.amount_tax - 980.10) < 0.01
      and abs(po.amount_total - 8048.10) < 0.01,
      f"untaxed={po.amount_untaxed} tax={po.amount_tax} total={po.amount_total}")

po.button_confirm()
picking = po.picking_ids
picking.move_ids.quantity = 0
for mv, q in zip(picking.move_ids, (4, 3, 10)):
    mv.quantity = q
picking.button_validate()

def val_info(p):
    p.invalidate_recordset()
    return p.with_company(company).total_value, p.with_company(company).qty_available

v1 = val_info(p1); v2 = val_info(p2); v3 = val_info(p3)
check("Short ribs unit cost = 250 + 15% VAT = 287.50 (value 1150)",
      abs(v1[0] - 1150.0) < 0.01 and abs(v1[0] / v1[1] - 287.5) < 0.01,
      f"value={v1[0]} qty={v1[1]} unit={v1[0]/v1[1]:.2f}")
check("Sirloin unit cost = 356 + 7.5% VAT = 382.70 (value 1148.10)",
      abs(v2[0] - 1148.10) < 0.01 and abs(v2[0] / v2[1] - 382.7) < 0.01,
      f"value={v2[0]} qty={v2[1]} unit={v2[0]/v2[1]:.2f}")
check("Stroganoff unit cost = 500 + 15% VAT = 575.00 (value 5750; TDS/VDS NOT absorbed)",
      abs(v3[0] - 5750.0) < 0.01 and abs(v3[0] / v3[1] - 575.0) < 0.01,
      f"value={v3[0]} qty={v3[1]} unit={v3[0]/v3[1]:.2f}")

# ---------------------------------------------------------------- B. Partner defaults
other_companies = env["res.company"].search([("id", "!=", company.id)], limit=3)
partner_ok = True
detail = []
for c in other_companies:
    try:
        partner = env["res.partner"].with_company(c).create({
            "name": f"QC CUSTOMER {c.name}", "phone": "01700000000",
        })
        ar = partner.with_company(c).property_account_receivable_id
        ap = partner.with_company(c).property_account_payable_id
        ok = bool(ar and ap)
        partner_ok &= ok
        detail.append(f"{c.name}: AR={ar.code if ar else None} AP={ap.code if ap else None}")
    except Exception as e:  # noqa: BLE001
        partner_ok = False
        detail.append(f"{c.name}: ERROR {e}")
check("Customer creation (name+phone) in other outlets with AR/AP defaults",
      partner_ok, "; ".join(detail))

# ---------------------------------------------------------------- C. Kit explosion
kit_bom = env["mrp.bom"].search([("type", "=", "phantom"), ("company_id", "in", [False, company.id])])
kit_bom = kit_bom.filtered(lambda b: b.product_tmpl_id.product_variant_ids)[:1]
if kit_bom:
    kit_product = kit_bom.product_tmpl_id.product_variant_ids[:1]
    assert kit_product, "kit product has no variant"
    comps = kit_bom.bom_line_ids.product_id
    wh = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
    stock_loc = wh.lot_stock_id
    # put stock for components
    env["stock.quant"]._update_available_quantity(comps[0], stock_loc, 100.0)
    before = env["stock.quant"]._get_available_quantity(comps[0], stock_loc)
    # simulate the POS move path: create picking + move, confirm, done
    ptype = wh.out_type_id
    cust_loc = env.ref("stock.stock_location_customers")
    pick = env["stock.picking"].create({
        "picking_type_id": ptype.id, "location_id": stock_loc.id,
        "location_dest_id": cust_loc.id, "company_id": company.id,
    })
    mv = env["stock.move"].create({
        "product_id": kit_product.id, "product_uom": kit_product.uom_id.id,
        "product_uom_qty": 1.0, "picking_id": pick.id,
        "location_id": stock_loc.id, "location_dest_id": cust_loc.id,
        "company_id": company.id,
    })
    mv._action_confirm()
    comp_moves = pick.move_ids.filtered(lambda m: m.product_id == comps[0])
    exploded = bool(comp_moves) and kit_product not in pick.move_ids.product_id
    if exploded:
        pick.move_ids.quantity = 0
        for m in pick.move_ids:
            m.quantity = m.product_uom_qty
        pick.button_validate()
        after = env["stock.quant"]._get_available_quantity(comps[0], stock_loc)
        line = kit_bom.bom_line_ids.filtered(lambda l: l.product_id == comps[0])
        consumed = line.product_uom_id._compute_quantity(line.product_qty, comps[0].uom_id)
        check("Kit BoM explodes and component stock is consumed",
              abs((before - after) - consumed) < 0.0001,
              f"before={before} after={after} expected_consumed={consumed}")
    else:
        check("Kit BoM explodes into component moves", False,
              f"moves={pick.move_ids.mapped('product_id.name')}")
else:
    check("Kit BoM explosion", False, "no phantom BoM found")

# ---------------------------------------------------------------- D. MO availability + block
normal_bom = env["mrp.bom"].search(
    [("type", "=", "normal"), ("bom_line_ids", "!=", False),
     ("company_id", "in", [False, company.id])], limit=1)
if normal_bom:
    blocked = False
    mo = env["mrp.production"].create({
        "product_id": normal_bom.product_tmpl_id.product_variant_id.id,
        "bom_id": normal_bom.id, "product_qty": 1.0, "company_id": company.id,
    })
    mo.action_confirm()
    # availability field computes without crash
    _ = mo.components_availability
    # make sure a component has no stock at the source location
    for move in mo.move_raw_ids:
        quants = env["stock.quant"].search([
            ("product_id", "=", move.product_id.id),
            ("location_id", "child_of", mo.location_src_id.id)])
        quants.unlink()
    try:
        mo.button_mark_done()
    except UserError as e:
        blocked = "insufficient component stock" in str(e)
    check("MO finish blocked when component stock is missing", blocked)
    if not blocked and mo.state == "done":
        check("MO finish blocked when component stock is missing", False, "MO was done with no stock")
else:
    check("MO block", False, "no normal BoM found")

# ---------------------------------------------------------------- E. Unbuild block
prod_no_stock = env["product.product"].create({
    "name": "QC WHOLE CAKE", "type": "consu", "is_storable": True,
    "categ_id": categ.id,
})
comp = env["product.product"].create({
    "name": "QC CAKE SLICE", "type": "consu", "is_storable": True,
    "categ_id": categ.id,
})
cake_bom = env["mrp.bom"].create({
    "product_tmpl_id": prod_no_stock.product_tmpl_id.id,
    "product_qty": 1.0, "type": "normal",
    "bom_line_ids": [(0, 0, {"product_id": comp.id, "product_qty": 12})],
})
stock_loc = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1).lot_stock_id
unbuild = env["mrp.unbuild"].create({
    "product_id": prod_no_stock.id, "bom_id": cake_bom.id, "product_qty": 1.0,
    "location_id": stock_loc.id,
    "location_dest_id": stock_loc.id, "company_id": company.id,
})
blocked = False
try:
    unbuild.action_unbuild()
except UserError as e:
    blocked = "only 0" in str(e) or "available" in str(e)
check("Cake conversion blocked when no whole cake in stock", blocked)
# with stock it must pass
env["stock.quant"]._update_available_quantity(prod_no_stock, stock_loc, 2.0)
unbuild2 = env["mrp.unbuild"].create({
    "product_id": prod_no_stock.id, "bom_id": cake_bom.id, "product_qty": 1.0,
    "location_id": stock_loc.id, "location_dest_id": stock_loc.id, "company_id": company.id,
})
try:
    unbuild2.action_unbuild()
    left = env["stock.quant"]._get_available_quantity(prod_no_stock, stock_loc)
    check("Cake conversion works WITH stock (1 converted, 1 left)",
          unbuild2.state == "done" and abs(left - 1.0) < 0.0001,
          f"state={unbuild2.state} left={left}")
except Exception as e:  # noqa: BLE001
    check("Cake conversion works WITH stock", False, str(e))

env.cr.rollback()  # keep the test DB clean of transaction data

print("\n================= QC RESULTS =================")
for name, ok, detail in results:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}")
print("==============================================")
