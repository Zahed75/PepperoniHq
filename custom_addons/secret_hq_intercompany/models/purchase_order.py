from odoo import api, fields, models


def _find_company_from_partner(env, partner):
    """Return the res.company whose partner is the given partner or its ancestor.

    This mirrors the standard Odoo intercompany rule so that a vendor/contact
    created under the company partner is still recognised as intercompany.
    """
    if not partner:
        return env["res.company"]
    company = env["res.company"].sudo().search(
        [("partner_id", "parent_of", partner.id)], limit=1
    )
    return company


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    is_intercompany = fields.Boolean(
        string="Inter-Company",
        compute="_compute_is_intercompany",
        store=True,
        help="Checked when the vendor is another company in this database.",
    )

    @api.depends("partner_id", "company_id")
    def _compute_is_intercompany(self):
        for order in self:
            partner = order.partner_id
            order.is_intercompany = False
            if not partner or not order.company_id:
                continue
            partner_company = _find_company_from_partner(self.env, partner)
            order.is_intercompany = bool(
                partner_company and partner_company != order.company_id
            )

    def button_confirm(self):
        # Refresh inter-company line prices to the vendor's current cost before
        # the receipt is created, so the PO reflects the latest cost.
        for order in self.filtered("is_intercompany"):
            order.order_line.reprice_intercompany_lines()
        return super().button_confirm()
