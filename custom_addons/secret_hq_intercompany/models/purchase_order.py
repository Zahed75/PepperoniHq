from odoo import api, fields, models, _


def _find_company_from_partner(env, partner):
    """Return the res.company represented by the given partner.

    This delegates to the company-level helper so it recognises both the
    standard parent_of relationship and an explicit vendor contact configured
    on the company (e.g. "Master - Pepperoni Ltd").
    """
    if not partner:
        return env["res.company"]
    company = env["res.company"].sudo()._find_company_from_partner(partner.id)
    return company or env["res.company"]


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

    def button_approve(self, force=False):
        """Safety net: create the intercompany SO if the standard rules didn't.

        The standard intercompany module creates the sales order in
        button_approve().  When that happens the new SO has
        auto_purchase_order_id set to this PO.  If that field is still empty
        and this PO is intercompany, create the SO ourselves using the same
        standard helper.
        """
        res = super().button_approve(force=force)
        for order in self.filtered(lambda o: o.is_intercompany and not o.auto_sale_order_id):
            vendor_company = order.order_line[:1]._get_vendor_company()
            if not vendor_company or not vendor_company.intercompany_generate_sales_orders:
                continue
            # Make sure the standard module hasn't already generated the SO via
            # the auto_purchase_order_id link (belt-and-suspenders check).
            existing_so = self.env["sale.order"].sudo().search(
                [("auto_purchase_order_id", "=", order.id)], limit=1
            )
            if existing_so:
                continue
            order.with_user(vendor_company.intercompany_user_id).with_context(
                default_company_id=vendor_company.id
            ).with_company(vendor_company).inter_company_create_sale_order(vendor_company)
        return res
