from odoo import api, fields, models
from .purchase_order import _find_company_from_partner


def _find_company_from_partner_so(env, partner):
    """Return the res.company whose partner is the given partner or its ancestor."""
    return _find_company_from_partner(env, partner)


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
            order.is_intercompany = False
            if not partner or not order.company_id:
                continue
            customer_company = _find_company_from_partner(self.env, partner)
            order.is_intercompany = bool(
                customer_company and customer_company != order.company_id
            )
