"""19.0.2.1.0 — VDS/TDS fixes.

Runs automatically on "Upgrade" of the module (local and production):

1. flag TDS / VDS / AIT purchase taxes and set their withholding type;
2. re-point withholding taxes that booked into Inventory Valuation (105000)
   to the company VDS / TDS payable accounts (when configured);
3. DRAFT vendor bills and credit notes: re-derive VDS/TDS rates (line withholding taxes
   first, vendor defaults otherwise), drop withholding tax lines and put
   the product lines back to Base + absorbed VAT (TDS no longer absorbed);
4. recompute the stored worksheet columns of every vendor bill.

Posted bills are NOT rewritten silently (payments, VDS/TDS entries and stock
valuation are involved): use Vendor Bills > select > Action >
"Repair VDS/TDS settlement" on the bills that were settled wrongly.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Tax = env['account.tax']
    Tax._bd_flag_withholding_taxes()
    Tax._bd_fix_withholding_repartition()

    Move = env['account.move'].with_context(active_test=False)
    drafts = Move.search([('move_type', 'in', ('in_invoice', 'in_refund')), ('state', '=', 'draft')])
    for bill in drafts:
        try:
            with cr.savepoint():
                vds, tds = bill._bd_wht_default_rates()
                found, _rates, _mixed = bill._bd_wht_line_rates()
                vals = {}
                if found:
                    vals.update(bd_vds_rate=vds, bd_tds_rate=tds)
                # Touching the lines' taxes re-syncs the tax lines without
                # the withholding taxes; the write hook then re-absorbs.
                lines = bill.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
                for line in lines:
                    line.tax_ids = [(6, 0, line.tax_ids.ids)]
                if vals:
                    bill.write(vals)
                bill._secret_vat_absorb_tax_lines()
        except Exception:  # noqa: BLE001 - never block the upgrade on one bill
            _logger.exception("secret_vat_tax: could not refresh draft bill %s", bill.id)

    bills = Move.search([('move_type', 'in', ('in_invoice', 'in_refund'))])
    bills._compute_bd_wht_amounts()
    posted_to_review = bills.filtered(
        lambda b: b.state == 'posted' and b.move_type == 'in_invoice'
        and b.invoice_line_ids.tax_ids.filtered('bd_is_withholding'))
    if posted_to_review:
        _logger.warning(
            "secret_vat_tax: %s posted vendor bill(s) carry TDS/VDS line taxes and were "
            "settled by an older version; review them and run 'Repair VDS/TDS settlement': %s",
            len(posted_to_review), ", ".join(posted_to_review.mapped('name')[:50]))
