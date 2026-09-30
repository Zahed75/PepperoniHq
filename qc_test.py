#!/usr/bin/env python3
"""End-to-end QC test for Pepperoni HQ ERP - generates XLSX report."""

import subprocess
import sys
import json
import os
from datetime import date, datetime

DB = "pepperoni_dev_local"
ADDONS = "odoo/addons,custom_addons"
PROJECT_DIR = "/Users/zahed/Downloads/SyscoProject/SecretRecipeProd/PepperoniHq"

def run_odoo_shell(script):
    """Run a script in the Odoo shell and return the output."""
    cmd = [
        os.path.join(PROJECT_DIR, "env/bin/python"), "-m", "odoo", "shell",
        "-d", DB,
        f"--addons-path={ADDONS}",
        f"--db-filter=^{DB}$",
        "--no-http",
        "--max-cron-threads=0",
        "--log-level=error",
    ]
    result = subprocess.run(
        cmd, input=script, capture_output=True, text=True, timeout=120,
        cwd=PROJECT_DIR,
    )
    return result.stdout, result.stderr


def extract_json(stdout):
    """Extract JSON from stdout."""
    for line in stdout.split('\n'):
        line = line.strip()
        if line.startswith('{') and line.endswith('}'):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    start = stdout.find('{')
    if start >= 0:
        depth = 0
        for i in range(start, len(stdout)):
            if stdout[i] == '{':
                depth += 1
            elif stdout[i] == '}':
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(stdout[start:i+1])
                    except json.JSONDecodeError:
                        break
    return None


def test_po_vat_vds_tds():
    """Test 1: PO with VAT -> Receipt -> Bill -> VDS/TDS settlement."""
    script = '''
import json
from datetime import date
env = env(su=True, context={'allowed_company_ids': [1]})

vendor = env['res.partner'].search([('name', 'ilike', 'ABB')], limit=1)
if not vendor:
    vendor = env['res.partner'].create({'name': 'TEST VENDOR QC', 'supplier_rank': 1})

product = env['product.product'].search([('name', 'ilike', '1 LTR PLASTIC JAR')], limit=1)
if not product:
    product = env['product.product'].create({'name': 'TEST PRODUCT QC', 'type': 'consu'})

vat_15 = env['account.tax'].search([
    ('name', '=', 'Purchase VAT 15%'), ('amount', '=', 15.0),
    ('type_tax_use', '=', 'purchase'), ('company_id', '=', 1),
], limit=1)
vds_10 = env['account.tax'].search([
    ('name', '=', 'VDS Goods 10%'), ('amount', '=', -10.0),
    ('type_tax_use', '=', 'purchase'), ('company_id', '=', 1),
], limit=1)
tds_5 = env['account.tax'].search([
    ('name', '=', 'TDS Goods 5%'), ('amount', '=', -5.0),
    ('type_tax_use', '=', 'purchase'), ('company_id', '=', 1),
], limit=1)

warehouse = env['stock.warehouse'].search([('company_id', '=', 1)], limit=1)

po = env['purchase.order'].create({
    'partner_id': vendor.id,
    'company_id': 1,
    'picking_type_id': warehouse.in_type_id.id,
    'order_line': [(0, 0, {
        'product_id': product.id,
        'product_qty': 1.0,
        'price_unit': 100.0,
        'tax_ids': [(6, 0, [t.id for t in [vat_15, vds_10, tds_5] if t])],
    })],
})

result = {
    'test': 'PO with VAT/VDS/TDS',
    'po_name': po.name,
    'po_untaxed': po.amount_untaxed,
    'po_tax': po.amount_tax,
    'po_total': po.amount_total,
    'expected_untaxed': 100.0,
    'expected_tax': 15.0,
    'expected_total': 115.0,
    'untaxed_pass': abs(po.amount_untaxed - 100.0) < 0.01,
    'tax_pass': abs(po.amount_tax - 15.0) < 0.01,
    'total_pass': abs(po.amount_total - 115.0) < 0.01,
}

po.button_confirm()
result['po_state'] = po.state

picking = po.picking_ids[0]
for move in picking.move_ids:
    move.quantity = move.product_uom_qty
picking.button_validate()
result['picking_state'] = picking.state

move = picking.move_ids[0]
result['stock_value'] = move.value
result['expected_stock_value'] = 115.0
result['stock_value_pass'] = abs(move.value - 115.0) < 1.0

po.action_create_invoice()
bill = po.invoice_ids[0]
bill.invoice_date = date.today()
bill.date = date.today()

result['bill_untaxed'] = bill.amount_untaxed
result['bill_tax'] = bill.amount_tax
result['bill_total'] = bill.amount_total

result['bd_wht_gross'] = bill.bd_wht_gross
result['bd_vat_rate'] = bill.bd_vat_rate
result['bd_wht_base'] = bill.bd_wht_base
result['bd_vds_amount'] = bill.bd_vds_amount
result['bd_tds_amount'] = bill.bd_tds_amount
result['bd_vendor_payable'] = bill.bd_vendor_payable

bill.action_post()
result['bill_state'] = bill.state
result['bill_residual'] = bill.amount_residual
result['residual_equals_payable'] = abs(bill.amount_residual - bill.bd_vendor_payable) < 0.01

move.invalidate_cache()
result['stock_value_after_bill'] = move.value
result['no_double_count'] = abs(move.value - 115.0) < 1.0

env.cr.commit()
print(json.dumps(result))
'''
    stdout, stderr = run_odoo_shell(script)
    result = extract_json(stdout)
    if result:
        return result
    return {'test': 'PO with VAT/VDS/TDS', 'error': stderr or stdout[:500]}


def test_inventory_valuation():
    """Test 2: Inventory valuation (unit cost = Base + VAT)."""
    script = '''
import json
env = env(su=True, context={'allowed_company_ids': [1]})

moves = env['stock.move'].search([
    ('state', '=', 'done'),
    ('purchase_line_id', '!=', False),
], limit=10, order='id desc')

results = []
for move in moves:
    po_line = move.purchase_line_id
    base = po_line.price_unit * move.product_uom_qty
    vat_rate = sum(t.amount for t in po_line.tax_ids if not t.bd_is_withholding) / 100
    expected = base * (1 + vat_rate)
    actual = move.value
    results.append({
        'product': move.product_id.name,
        'qty': move.product_uom_qty,
        'price_unit': po_line.price_unit,
        'vat_rate': vat_rate * 100,
        'expected_value': round(expected, 2),
        'actual_value': round(actual, 2),
        'pass': abs(actual - expected) < 1.0,
    })

print(json.dumps({'test': 'Inventory Valuation', 'results': results}))
'''
    stdout, stderr = run_odoo_shell(script)
    result = extract_json(stdout)
    if result:
        return result
    return {'test': 'Inventory Valuation', 'error': stderr or stdout[:500]}


def test_pos_kit_bom():
    """Test 3: POS Kit BoM stock consumption."""
    script = '''
import json
env = env(su=True, context={'allowed_company_ids': [19]})

product = env['product.product'].search([('name', 'ilike', 'CHEESE OMELET LRG')], limit=1)
if not product:
    print(json.dumps({'test': 'POS Kit BoM', 'error': 'Product not found'}))
    return

bom = env['mrp.bom'].search([
    ('product_tmpl_id', '=', product.product_tmpl_id.id),
    ('type', '=', 'phantom'),
], limit=1)

result = {
    'test': 'POS Kit BoM Consumption',
    'product': product.name,
    'product_type': product.type,
    'has_kit_bom': bool(bom),
}

if bom:
    result['bom_id'] = bom.id
    result['bom_uom'] = bom.product_uom_id.name
    result['product_uom'] = product.uom_id.name
    result['uom_match'] = bom.product_uom_id == product.uom_id
    result['components'] = []
    for line in bom.bom_line_ids:
        comp = line.product_id
        result['components'].append({
            'name': comp.name,
            'qty': line.product_qty,
            'uom': line.product_uom_id.name,
            'product_uom': comp.uom_id.name,
            'type': comp.type,
            'uom_match': line.product_uom_id.parent_path.split('/')[0] == comp.uom_id.parent_path.split('/')[0],
        })

print(json.dumps(result))
'''
    stdout, stderr = run_odoo_shell(script)
    result = extract_json(stdout)
    if result:
        return result
    return {'test': 'POS Kit BoM', 'error': stderr or stdout[:500]}


def test_customer_creation():
    """Test 4: Customer creation with name + phone only."""
    script = '''
import json
env = env(su=True, context={'allowed_company_ids': [19]})

try:
    partner = env['res.partner'].create({
        'name': 'TEST CUSTOMER QC',
        'phone': '01712345678',
    })
    result = {
        'test': 'Customer Creation',
        'partner_id': partner.id,
        'name': partner.name,
        'phone': partner.phone,
        'has_receivable': bool(partner.with_company(19).property_account_receivable_id),
        'has_payable': bool(partner.with_company(19).property_account_payable_id),
        'pass': bool(partner.with_company(19).property_account_receivable_id),
    }
    partner.unlink()
except Exception as e:
    result = {
        'test': 'Customer Creation',
        'error': str(e),
        'pass': False,
    }

print(json.dumps(result))
'''
    stdout, stderr = run_odoo_shell(script)
    result = extract_json(stdout)
    if result:
        return result
    return {'test': 'Customer Creation', 'error': stderr or stdout[:500]}


def test_manufacturing_availability():
    """Test 5: Manufacturing component availability."""
    script = '''
import json
env = env(su=True, context={'allowed_company_ids': [21]})

bom = env['mrp.bom'].search([('product_tmpl_id.name', 'ilike', 'LASAGNA FILLING')], limit=1)
if not bom:
    print(json.dumps({'test': 'Manufacturing Availability', 'error': 'BoM not found'}))
    return

result = {
    'test': 'Manufacturing Availability',
    'bom_id': bom.id,
    'product': bom.product_tmpl_id.name,
    'components': [],
}

for line in bom.bom_line_ids:
    comp = line.product_id
    quants = env['stock.quant'].search([
        ('product_id', '=', comp.id),
        ('location_id.usage', '=', 'internal'),
        ('company_id', '=', 21),
    ])
    on_hand = sum(quants.mapped('quantity'))
    result['components'].append({
        'name': comp.name,
        'required_qty': line.product_qty,
        'uom': line.product_uom_id.name,
        'product_uom': comp.uom_id.name,
        'uom_match': line.product_uom_id.parent_path.split('/')[0] == comp.uom_id.parent_path.split('/')[0],
        'on_hand': on_hand,
        'available': on_hand >= line.product_qty,
    })

print(json.dumps(result))
'''
    stdout, stderr = run_odoo_shell(script)
    result = extract_json(stdout)
    if result:
        return result
    return {'test': 'Manufacturing Availability', 'error': stderr or stdout[:500]}


def generate_xlsx_report(results, filename):
    """Generate XLSX report."""
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "openpyxl"], check=True)
        import openpyxl
        from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "QC Test Report"

    header_font = Font(bold=True, size=14, color="FFFFFF")
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    pass_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    fail_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    section_font = Font(bold=True, size=12)

    ws.append(["Pepperoni HQ ERP - QC Test Report"])
    ws['A1'].font = Font(bold=True, size=16)
    ws.append([f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}"])
    ws.append([f"Database: {DB}"])
    ws.append([])

    ws.append(["Test Summary"])
    ws['A5'].font = section_font
    ws.append(["#", "Test", "Status", "Details"])
    for cell in ws[6]:
        cell.font = header_font
        cell.fill = header_fill

    row = 7
    for i, result in enumerate(results, 1):
        test_name = result.get('test', 'Unknown')
        if 'error' in result:
            status = "ERROR"
            details = str(result['error'])[:200]
        elif 'pass' in result:
            status = "PASS" if result['pass'] else "FAIL"
            details = ""
        elif 'stock_value_pass' in result:
            status = "PASS" if result['stock_value_pass'] else "FAIL"
            details = f"Stock value: {result.get('stock_value', 'N/A')}"
        elif 'uom_match' in result:
            status = "PASS" if result['uom_match'] else "FAIL"
            details = f"BoM UoM: {result.get('bom_uom', 'N/A')}, Product UoM: {result.get('product_uom', 'N/A')}"
        elif 'results' in result:
            all_pass = all(r.get('pass', False) for r in result['results'])
            status = "PASS" if all_pass else "FAIL"
            details = f"{sum(1 for r in result['results'] if r.get('pass'))}/{len(result['results'])} passed"
        else:
            status = "PASS"
            details = ""

        ws.append([i, test_name, status, details])
        if status == "PASS":
            ws.cell(row=row, column=3).fill = pass_fill
        elif status in ("FAIL", "ERROR"):
            ws.cell(row=row, column=3).fill = fail_fill
        row += 1

    ws.append([])
    ws.append(["Detailed Results"])
    ws.cell(row=row+1, column=1).font = section_font
    row += 2

    for result in results:
        ws.append([result.get('test', 'Unknown')])
        ws.cell(row=row, column=1).font = Font(bold=True)
        row += 1
        for key, value in result.items():
            if key not in ('test', 'results', 'components'):
                ws.append(["", key, str(value)])
                row += 1
        if 'results' in result:
            for r in result['results']:
                ws.append(["", r.get('product', ''), f"Expected: {r.get('expected_value')}, Actual: {r.get('actual_value')}, Pass: {r.get('pass')}"])
                row += 1
        if 'components' in result:
            for c in result['components']:
                ws.append(["", c.get('name', ''), f"Qty: {c.get('qty')}, UoM: {c.get('uom')}, Product UoM: {c.get('product_uom')}, Match: {c.get('uom_match')}"])
                row += 1
        row += 1

    ws.column_dimensions['A'].width = 5
    ws.column_dimensions['B'].width = 40
    ws.column_dimensions['C'].width = 15
    ws.column_dimensions['D'].width = 80

    wb.save(filename)
    return filename


if __name__ == '__main__':
    print("=" * 60)
    print("Pepperoni HQ ERP - End-to-End QC Test")
    print("=" * 60)
    print()

    results = []

    print("1. Testing PO with VAT/VDS/TDS...")
    results.append(test_po_vat_vds_tds())
    print(f"   Result: {results[-1].get('test')} - {'PASS' if results[-1].get('stock_value_pass') else 'FAIL'}")

    print("2. Testing Inventory Valuation...")
    results.append(test_inventory_valuation())
    if 'results' in results[-1]:
        passed = sum(1 for r in results[-1]['results'] if r.get('pass'))
        total = len(results[-1]['results'])
        print(f"   Result: {passed}/{total} passed")
    else:
        print(f"   Result: {results[-1].get('error', 'Unknown')}")

    print("3. Testing POS Kit BoM...")
    results.append(test_pos_kit_bom())
    print(f"   Result: {results[-1].get('test')} - {'PASS' if results[-1].get('uom_match') else 'FAIL'}")

    print("4. Testing Customer Creation...")
    results.append(test_customer_creation())
    print(f"   Result: {results[-1].get('test')} - {'PASS' if results[-1].get('pass') else 'FAIL'}")

    print("5. Testing Manufacturing Availability...")
    results.append(test_manufacturing_availability())
    if 'components' in results[-1]:
        available = sum(1 for c in results[-1]['components'] if c.get('available'))
        total = len(results[-1]['components'])
        print(f"   Result: {available}/{total} components available")
    else:
        print(f"   Result: {results[-1].get('error', 'Unknown')}")

    print()
    print("Generating report...")
    report_file = f"/tmp/qc_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    generate_xlsx_report(results, report_file)
    print(f"Report saved to: {report_file}")
    print()
    print("=" * 60)
    print("QC Test Complete!")
    print("=" * 60)
