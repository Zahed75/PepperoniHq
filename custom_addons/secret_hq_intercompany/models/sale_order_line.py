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

    @api.depends("product_id", "product_uom_id", "company_id", "order_id.partner_id")
    def _compute_price_unit(self):
        # Let Odoo compute the normal sale price first, then lock inter-company
        # lines to the seller's current product cost.
        super()._compute_price_unit()
        for line in self.filtered(lambda l: l.order_id.is_intercompany and l.product_id):
            product = line.product_id.with_company(line.company_id)
            cost = product.standard_price
            if not cost:
                continue
            so_line_uom = line.product_uom_id or line.product_id.uom_id
            price_unit = line.product_id.uom_id._compute_price(cost, so_line_uom)
            if float_compare(price_unit, line.price_unit, precision_rounding=line.currency_id.rounding) != 0:
                line.price_unit = price_unit

    def _get_customer_company(self):
        """Return the res.company whose partner is this SO's customer."""
        self.ensure_one()
        return self.env["res.company"].search(
            [("partner_id", "=", self.order_id.partner_id.id)], limit=1
        )

    def write(self, vals):
        if "price_unit" in vals and not self.env.context.get("force_intercompany_price"):
            for line in self:
                if not line.is_intercompany:
                    continue
                product = line.product_id.with_company(line.company_id)
                expected = product.standard_price
                if not expected:
                    continue
                so_line_uom = line.product_uom_id or line.product_id.uom_id
                expected = line.product_id.uom_id._compute_price(expected, so_line_uom)
                if not fields.Float.is_zero(
                    vals["price_unit"] - expected,
                    precision_rounding=line.currency_id.rounding,
                ):
                    raise ValidationError(
                        "Inter-company sale order lines must use the seller's product cost. "
                        f"Expected unit price: {expected}, received: {vals['price_unit']}."
                    )
        return super().write(vals)
