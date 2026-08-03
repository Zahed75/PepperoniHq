from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    is_intercompany = fields.Boolean(
        string="Inter-Company",
        compute="_compute_is_intercompany",
        store=True,
        help="Checked when the customer is another company in this database.",
    )

    @api.depends("partner_id", "company_id")
    def _compute_is_intercompany(self):
        for order in self:
            partner = order.partner_id
            customer_company = self.env["res.company"].search(
                [("partner_id", "=", partner.id)], limit=1
            )
            order.is_intercompany = bool(
                customer_company
                and order.company_id
                and customer_company != order.company_id
            )
