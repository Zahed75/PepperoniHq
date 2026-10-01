# Part of secret_vat_tax. See LICENSE file for full copyright and licensing details.
{
    'name': 'BD VAT, VDS & TDS',
    'version': '19.0.4.0.0',
    'category': 'Accounting/Accounting',
    'summary': 'Absorbed purchase VAT, VDS & TDS withholding at bill settlement, and VAT / VDS / TDS registers (Bangladesh)',
    'description': """
Absorbed VAT / Non-Deductible VAT Report (Bangladesh)
=====================================================

Business case
-------------
Purchase taxes (e.g. Purchase VAT 15%, TDS 5%, VDS 5%) are configured to post
their tax amount directly to the Inventory Valuation account (105000) instead
of the standard VAT Input/Rebate account and tax grids. This correctly absorbs
the tax into stock value (Base 100 + Tax 15 = 115 inventory cost), but as a
side effect Odoo's standard Tax Report shows 0.00 for these taxes because it
relies on tax grids, which this setup does not use.

This module adds an "Absorbed VAT Report" wizard under
Accounting > Reporting that ignores GL accounts and tax grids entirely. It
queries ``account.move.line`` directly to extract, per posted Vendor Bill:

* Base Amount  – sum of product lines carrying the selected purchase taxes
* Tax Amount   – sum of the tax lines of the selected taxes

Results can be viewed on screen or printed as a PDF.

Automatic absorbed-VAT landed costs
-----------------------------------
The absorbed-VAT landed cost is created at receipt validation, computed from
the purchase order lines' tax configuration, so the receipt's stock move
value immediately reflects Base + Tax (100 + 15 = 115) — no need to wait for
the vendor bill to be posted. The landed cost is booked Dr/Cr on the same
Inventory Valuation account, so the general ledger is not double-counted,
and posting the bill later reuses the existing landed cost instead of
duplicating it.
The journal items show the absorbed tax in a 'merge + contra reclass'
presentation: the product line carries Base + Tax ('105000 - product -
115.00'), the 'Purchase VAT 15%' tax line stays visible with its tax tag,
and a contra line 'Purchase VAT 15% (absorbed)' offsets the GL back to
Base + Tax with the opposite base tag — so the client sees 115 on the
product line while the standard Tax Report (BD) still computes
base = 115 - 15 = 100 and tax = 15.

Tax Report (BD) support
-----------------------
The purchase/sales VAT taxes were imported from a spreadsheet and carry no
tax grids, which left the standard Tax Report (BD) at 0.00. On install the
module attaches the official l10n_bd-style tax tags ('+P_15 Base',
'+P_15 Tax', ...) to the VAT tax repartition lines and retro-tags posted
journal items, so the report shows the absorbed purchases and sales by
rate. The Absorbed VAT Report wizard remains available for the same data.

VDS / TDS at bill settlement (19.0.2)
-------------------------------------
Covers the four client scenarios (PO with 15% / 10% / 7.5% VAT, settled with
or without VDS, with TDS):

* Base Value = PO Value / (100 + rate) x 100, rate = VDS % when VDS applies,
  otherwise the VAT % (configurable)
* VDS = Base x VDS %, TDS = Base x TDS %, Vendor payable = PO Value - VDS - TDS
* Default rates per vendor, editable per bill on the 'VDS / TDS' tab with a
  live 'Accounting at bill settle' preview
* On posting, a linked 'VDS/TDS Withholding' entry (Dr Vendor / Cr VDS payable
  / Cr TDS payable) is posted and reconciled, so the bill's Amount Due equals
  the vendor payable. Reset-to-draft / cancel voids it automatically.
* 'BD VAT & Tax' app: VAT (absorbed) report, VDS register, TDS register, bill
  settlement register (list / pivot / graph / Excel export) and PDF registers.

19.0.4.0.0
----------
* Policy (client QA spec): purchase VAT is capitalised into the inventory
  cost at each product's OWN rate -- unit cost = net price + that line's
  VAT (345 + 15 % = 396.75), total value = unit cost x quantity, journal
  items show Base + VAT on the Inventory Valuation account per product
  line, and the Tax Report (BD) still sees base / tax through the memo
  entries.  Migration 19.0.4.0.0 re-applies this on databases converted
  to recoverable-VAT by 19.0.3.0.0 (re-points taxes, re-creates the
  per-product absorbed landed costs, re-merges the bills).  Landed costs
  are always created in the picking's company.

19.0.2.1.0
----------
* TDS / VDS / AIT line taxes are settlement markers: they set the tab's rates
  (over the vendor defaults) and never reduce the PO value, the inventory
  cost or the payable — no more double withholding.
* Withholding taxes are never absorbed into Inventory Valuation (105000);
  their repartition is re-pointed to the VDS / TDS payable accounts.
* Credit notes mirror the settlement of the bill they reverse.
* Absorbed-VAT logic no longer runs inside Odoo's line sync (fixes the crash
  on Upload bill + PO auto-complete); product lines are always Base + VAT.
* Manual rates survive line edits; clear warning for bills created before
  the receipt; no more "-0.00" balance.
* "Repair VDS/TDS settlement" action for bills posted by older versions.
""",
    'author': 'Custom',
    'license': 'LGPL-3',
    'depends': ['account', 'purchase_stock', 'stock_landed_costs'],
    'data': [
        'security/ir.model.access.csv',
        'views/custom_vat_views.xml',
        'reports/vat_report_template.xml',
        'reports/withholding_report_template.xml',
        'views/withholding_views.xml',
    ],
    'installable': True,
    'application': True,
    'post_init_hook': 'post_init_hook',
}
