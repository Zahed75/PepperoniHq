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
        """Snap the line price to the seller's current product cost if applicable.

        For auto-generated SOs created from a PO, the price was already copied from
        the PO line, which is locked to the vendor's cost (or a fallback).  We
        keep that price to avoid overwriting it with a corrupted/cleared parent
        inventory cost.
        """
        self.ensure_one()
        if not self.product_id or not self.company_id:
            return
        customer_company = self._get_customer_company()
        if not customer_company or customer_company == self.company_id:
            return
        # Auto-generated SO from a PO: trust the PO price (already locked).
        if self.order_id.auto_purchase_order_id:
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
        """Return the seller company's product cost in the SO line UoM.

        If the seller's inventory cost is zero or unreasonably low (usually
        because of a zero-value stock adjustment), fall back to the supplier
        price configured for the customer as a vendor, so the inter-company sale
        keeps a meaningful price consistent with the related PO.
        """
        self.ensure_one()
        if not self.company_id:
            return None
        product = self.product_id.with_company(self.company_id).sudo()
        cost = product.standard_price
        so_line_uom = self.product_uom_id or self.product_id.uom_id
        cost_price = None
        if cost:
            cost_price = self.product_id.uom_id._compute_price(cost, so_line_uom)

        # Fallback supplier price for the customer partner.
        customer = self.order_id.partner_id
        supplier = self.env["product.supplierinfo"].sudo().search([
            ("product_tmpl_id", "=", self.product_id.product_tmpl_id.id),
            ("partner_id", "=", customer.id),
            "|", ("company_id", "=", self.company_id.id), ("company_id", "=", False),
        ], order="company_id, sequence", limit=1)
        supplier_price = None
        if supplier and supplier.price:
            seller_uom = supplier.product_uom_id or self.product_id.uom_id
            if seller_uom != so_line_uom:
                supplier_price = supplier.price * (so_line_uom.factor / seller_uom.factor)
            else:
                supplier_price = supplier.price

        if cost_price and cost_price > 0.01 and (not supplier_price or cost_price >= supplier_price * 0.5):
            return cost_price
        return supplier_price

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
