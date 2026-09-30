"""Branch-structure validation (pepperoni_branch_test): 14 outlet branches.
Run with:
python -m odoo shell -d pepperoni_branch_test --addons-path=odoo/addons,custom_addons \
  --db-filter=^pepperoni_branch_test$ --no-http < qc_branch_test.py
"""
import logging

from odoo.exceptions import UserError

_logger = logging.getLogger("qc")
results = []

def check(name, ok, detail=""):
    results.append((name, ok, detail))
    _logger.info("[%s] %s %s", "PASS" if ok else "FAIL", name, detail)

env = env  # noqa: F821

branches = env["res.company"].search([("parent_id", "!=", False)])
master = env["res.company"].search([("parent_id", "=", False)], limit=1)
check("14 outlet branches found", len(branches) >= 14, f"count={len(branches)}")

# ---- 1. _bom_find from a branch finds the master company's kit BoM
kit_bom = env["mrp.bom"].search([("type", "=", "phantom")], limit=1)
if kit_bom:
    product = kit_bom.product_tmpl_id.product_variant_id
    detail = []
    all_ok = True
    for branch in branches:
        found = env["mrp.bom"]._bom_find(product, company_id=branch.id, bom_type="phantom")[product]
        ok = found == kit_bom
        all_ok &= ok
        if not ok:
            detail.append(f"{branch.name}: found={found.id}")
    check("Kit BoM (master company) found from every outlet branch",
          all_ok, "; ".join(detail) or f"BoM {kit_bom.id} resolved in all {len(branches)} branches")
else:
    check("Kit BoM lookup", False, "no phantom BoM in DB")

# ---- 2. Partner creation in a branch with only name + phone
detail = []
all_ok = True
for branch in branches:
    try:
        partner = env["res.partner"].with_company(branch).create({
            "name": f"QC CUSTOMER {branch.name}", "phone": "01711111111",
        })
        ar = partner.with_company(branch).property_account_receivable_id
        ap = partner.with_company(branch).property_account_payable_id
        ok = bool(ar and ap)
        all_ok &= ok
        detail.append(f"{branch.name.split(' - ')[0]}: AR={ar.code if ar else 'MISSING'} AP={ap.code if ap else 'MISSING'}")
        partner.unlink()
    except Exception as e:  # noqa: BLE001
        all_ok = False
        detail.append(f"{branch.name.split(' - ')[0]}: ERROR {str(e)[:80]}")
check("Customer creation (name+phone) works in all outlets", all_ok, " | ".join(detail[:5]))

# ---- 3. ir.default present for every company
defaults = env["ir.default"].sudo().search([
    ("field_id", "in", env["ir.model.fields"].sudo().search([
        ("model", "=", "res.partner"),
        ("name", "in", ("property_account_receivable_id", "property_account_payable_id")),
    ]).ids),
])
companies_with_defaults = set(defaults.mapped("company_id").ids)
missing = [c.name for c in env["res.company"].search([]) if c.id not in companies_with_defaults]
check("ir.default AR/AP fallback exists for every company", not missing,
      f"missing: {missing}" if missing else "all companies covered")

env.cr.rollback()

print("\n================= BRANCH QC RESULTS =================")
for name, ok, detail in results:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}")
print("=====================================================")
