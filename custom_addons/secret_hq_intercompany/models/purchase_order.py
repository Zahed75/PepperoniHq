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
            # A vendor is inter-company when its res.partner record is the official
            # partner of another res.company (not the PO's own company).
            partner_company = self.env["res.company"].search(
                [("partner_id", "=", partner.id)], limit=1
            )
            order.is_intercompany = bool(
                partner_company
                and order.company_id
                and partner_company != order.company_id
            )
