from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    is_intercompany = fields.Boolean(
        related="order_id.is_intercompany",
        store=True,
        string="Inter-Company",
    )

    @api.depends("product_id", "product_uom_id", "company_id", "order_id.is_intercompany")
    def _compute_price_unit(self):
        # Let Odoo compute the normal sale price first, then lock inter-company
        # lines to the seller's current product cost.
        super()._compute_price_unit()
        for line in self:
            if not line.is_intercompany or not line.product_id or not line.company_id:
                continue
            cost = self._get_product_cost(line)
            if cost is None:
                continue
            if float_compare(cost, line.price_unit, precision_rounding=line.currency_id.rounding) != 0:
                line.with_context(force_intercompany_price=True).price_unit = cost

    def _get_customer_company(self):
        """Return the res.company whose partner is this SO's customer."""
        self.ensure_one()
        partner = self.order_id.partner_id
        if not partner:
            return self.env["res.company"]
        company = self.env["res.company"].search(
            [("partner_id", "=", partner.id)], limit=1
        )
        if not company:
            company = self.env["res.company"].search(
                [("partner_id", "=", partner.commercial_partner_id.id)], limit=1
            )
        if not company and partner.commercial_partner_id.child_ids:
            company = self.env["res.company"].search(
                [("partner_id", "in", partner.commercial_partner_id.child_ids.ids)],
                limit=1,
            )
        return company

    def _get_product_cost(self, line):
        """Return the seller company's product cost in the SO line UoM."""
        if not line.company_id:
            return None
        product = line.product_id.with_company(line.company_id)
        cost = product.standard_price
        if not cost:
            return None
        so_line_uom = line.product_uom_id or line.product_id.uom_id
        return line.product_id.uom_id._compute_price(cost, so_line_uom)

    def write(self, vals):
        if "price_unit" in vals and not self.env.context.get("force_intercompany_price"):
            for line in self:
                if not line.is_intercompany:
                    continue
                expected = line._get_product_cost(line)
                if expected is None:
                    continue
                if float_compare(
                    vals["price_unit"],
                    expected,
                    precision_rounding=line.currency_id.rounding,
                ) != 0:
                    raise ValidationError(
                        "Inter-company sale order lines must use the seller's product cost. "
                        f"Expected unit price: {expected:.2f}, received: {vals['price_unit']:.2f}."
                    )
        return super().write(vals)
