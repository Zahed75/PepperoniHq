from odoo import api, fields, models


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
            # Match the vendor partner or any contact under the company partner.
            partner_company = self.env["res.company"].search(
                ["|",
                    ("partner_id", "=", partner.id),
                    ("partner_id", "in", partner.commercial_partner_id.child_ids.ids),
                ],
                limit=1,
            )
            # Also try the inverse: the vendor's commercial partner is a company partner.
            if not partner_company:
                partner_company = self.env["res.company"].search(
                    [("partner_id", "=", partner.commercial_partner_id.id)],
                    limit=1,
                )
            order.is_intercompany = bool(
                partner_company and partner_company != order.company_id
            )

    def button_confirm(self):
        # Refresh inter-company line prices to the vendor's current cost before
        # the receipt is created, so the PO reflects the latest cost.
        for order in self.filtered("is_intercompany"):
            order.order_line.reprice_intercompany_lines()
        return super().button_confirm()
