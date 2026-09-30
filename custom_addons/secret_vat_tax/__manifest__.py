# Part of secret_vat_tax. See LICENSE file for full copyright and licensing details.
{
    'name': 'BD VAT, VDS & TDS',
    'version': '19.0.3.0.0',
    'category': 'Accounting/Accounting',
    'summary': 'Recoverable purchase VAT, VDS & TDS withholding at bill settlement, and VAT / VDS / TDS registers (Bangladesh)',
    'description': """
Recoverable purchase VAT (19.0.3)
=================================
Purchase VAT (5% / 7.5% / 10% / 15%) is RECOVERABLE input VAT: it posts to
the VAT Input / Rebate account (103006) through the tax repartition and is
claimed back from NBR - it never touches the inventory valuation account,
so the stock unit cost always equals the PO unit price (net) and the total
value equals net price x quantity.  TDS/VDS withholding never changes the
inventory cost either.

The BD tax-report tags ('P_15 Base' / 'P_15 Tax', sign-less Odoo 19 model)
are attached to the VAT tax repartition lines and retro-tagged on existing
journal items, so the standard Tax Report (BD) shows purchases and sales by
rate even though the taxes were imported from a spreadsheet.

The 19.0.3.0.0 migration converts databases that ran the legacy
'absorbed-VAT' logic (VAT capitalized into stock value through automatic
landed costs, tax merged into the bill product line): it re-points the tax
repartitions to the VAT Input account, reverses the absorbed landed costs
(stock back to net price) and restores the affected bills to the standard
recoverable-VAT shape (net product lines + VAT tax lines, obsolete memo
entries removed).  Everything is idempotent.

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
* Withholding taxes (TDS/VDS/AIT) on PO lines are settlement markers only:
  they set the tab's rates and are stripped from the bill's journal lines -
  never from the PO value, the inventory cost or the payable.
* 'BD VAT & Tax' app: VAT report, VDS register, TDS register, bill
  settlement register (list / pivot / graph / Excel export) and PDF registers.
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
