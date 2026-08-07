from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare
from .purchase_order import _find_company_from_partner


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    is_intercompany = fields.Boolean(
        related="order_id.is_intercompany",
        store=True,
        string="Inter-Company",
    )

    @api.depends("product_id", "product_uom_id", "company_id", "order_id.partner_id", "order_id.is_intercompany")
    def _compute_price_unit(self):
        # Let Odoo compute the normal sale price first, then lock inter-company
        # lines to the seller's current product cost.
        super()._compute_price_unit()
        for line in self:
            line._apply_intercompany_price()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            line._apply_intercompany_price()
        return lines

    def _apply_intercompany_price(self):
        """Snap the line price to the seller's current product cost if applicable."""
        self.ensure_one()
        if not self.product_id or not self.company_id:
            return
        customer_company = self._get_customer_company()
        if not customer_company or customer_company == self.company_id:
            return
        cost = self._get_product_cost()
        if cost is None:
            return
        if float_compare(cost, self.price_unit, precision_rounding=self.currency_id.rounding) != 0:
            self.with_context(force_intercompany_price=True).price_unit = cost

    def _get_customer_company(self):
        """Return the res.company whose partner is this SO's customer."""
        self.ensure_one()
        return _find_company_from_partner(self.env, self.order_id.partner_id)

    def _get_product_cost(self):
        """Return the seller company's product cost in the SO line UoM."""
        self.ensure_one()
        if not self.company_id:
            return None
        product = self.product_id.with_company(self.company_id).sudo()
        cost = product.standard_price
        if not cost:
            return None
        so_line_uom = self.product_uom_id or self.product_id.uom_id
        return self.product_id.uom_id._compute_price(cost, so_line_uom)

    def write(self, vals):
        if "price_unit" in vals and not self.env.context.get("force_intercompany_price"):
            for line in self:
                customer_company = line._get_customer_company()
                if not customer_company or customer_company == line.company_id:
                    continue
                expected = line._get_product_cost()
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
