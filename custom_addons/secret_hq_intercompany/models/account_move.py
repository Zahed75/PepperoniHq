from odoo import api, fields, models, _


class AccountMove(models.Model):
    _inherit = "account.move"

    def _inter_company_prepare_invoice_data(self, invoice_type):
        """Override to enforce the generated intercompany bill uses a journal
        belonging to the receiving company.

        The standard implementation sets both ``company_id`` and ``journal_id``
        from ``self.env.company``.  In restored / multi-company databases the
        field ``intercompany_purchase_journal_id`` on a company sometimes points
        to a journal owned by a different company, which makes Odoo reject the
        auto-generated bill with:

            "Draft Bill ... belongs to company X while Journal 'Purchases'
             belongs to another company."

        Here we compute the destination company from the customer partner and
        explicitly pick (or fall back to) a purchase journal in that same
        company so the generated move always passes the company-consistency
        check.
        """
        invoice_vals = super()._inter_company_prepare_invoice_data(invoice_type)

        # Find the company that should receive the generated invoice/bill.
        company_b = self.env["res.company"]._find_company_from_partner(
            self.partner_id.id
        )
        if not company_b:
            return invoice_vals

        # Force the move to belong to the destination company.
        invoice_vals["company_id"] = company_b.id

        # Use the configured intercompany purchase journal only if it really
        # belongs to the destination company; otherwise pick the first purchase
        # journal available in that company.
        journal = company_b.intercompany_purchase_journal_id
        if not journal or journal.company_id != company_b:
            journal = (
                self.env["account.journal"]
                .with_company(company_b.id)
                .search(
                    [
                        ("type", "=", "purchase"),
                        ("company_id", "=", company_b.id),
                        ("active", "=", True),
                    ],
                    limit=1,
                )
            )
        if journal:
            invoice_vals["journal_id"] = journal.id

        return invoice_vals
