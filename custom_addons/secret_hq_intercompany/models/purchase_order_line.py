from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare
from .purchase_order import _find_company_from_partner


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    is_intercompany = fields.Boolean(
        related="order_id.is_intercompany",
        store=True,
        string="Inter-Company",
    )

    @api.depends(
        "product_id",
        "product_qty",
        "product_uom_id",
        "company_id",
        "order_id.partner_id",
        "order_id.is_intercompany",
    )
    def _compute_price_unit_and_date_planned_and_name(self):
        # Let Odoo compute the scheduled date, description, and default price first.
        super()._compute_price_unit_and_date_planned_and_name()

        # For inter-company PO lines, lock the price to the vendor's current
        # product cost. We detect the vendor company directly (not only via the
        # stored is_intercompany flag) so the price is correct even when the
        # standard intercompany rules create the line before the flag is set.
        for line in self:
            line._apply_intercompany_price()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            line._apply_intercompany_price()
        return lines

    def _apply_intercompany_price(self):
        """Snap the line price to the vendor's current product cost if applicable.

        The price is locked when the vendor is another company in this database.
        """
        self.ensure_one()
        if not self.product_id or not self.company_id:
            return
        vendor_company = self._get_vendor_company()
        if not vendor_company or vendor_company == self.company_id:
            return
        vendor_cost = self._get_vendor_cost(vendor_company)
        if vendor_cost is None:
            return
        self.with_context(force_intercompany_price=True)._reset_price_unit(vendor_cost)

    def _get_vendor_company(self):
        """Return the res.company whose partner is this PO's vendor."""
        self.ensure_one()
        return _find_company_from_partner(self.env, self.order_id.partner_id)

    def _get_vendor_cost(self, vendor_company):
        """Return the vendor company's product cost converted to the PO line currency.

        The price is normally locked to the vendor's inventory cost.  If that
        cost is zero or has been corrupted to an unreasonably low value (e.g.
        after a zero-value stock adjustment), we fall back to the supplier price
        configured for this vendor so the outlet still gets a meaningful
        purchase price.
        """
        self.ensure_one()
        product = self.product_id.with_company(vendor_company).sudo()
        cost = product.standard_price
        po_line_uom = self.product_uom_id or self.product_id.uom_id

        supplier_price = self._get_supplier_fallback_price(po_line_uom)
        if cost:
            price_unit = self.product_id.uom_id._compute_price(cost, po_line_uom)
            price_unit = self._convert_intercompany_price(price_unit, self.product_id.cost_currency_id)
            # Use the cost if it looks reasonable; otherwise fall back.
            if price_unit > 0.01 and (not supplier_price or price_unit >= supplier_price * 0.5):
                return price_unit
        return supplier_price

    def _get_supplier_fallback_price(self, po_line_uom):
        """Return the supplier price for this PO line's vendor and product, converted to PO currency."""
        self.ensure_one()
        supplier = self.env["product.supplierinfo"].sudo().search([
            ("product_tmpl_id", "=", self.product_id.product_tmpl_id.id),
            ("partner_id", "=", self.order_id.partner_id.id),
            "|", ("company_id", "=", self.company_id.id), ("company_id", "=", False),
        ], order="company_id, sequence", limit=1)
        if not supplier or not supplier.price:
            return None

        # Convert supplier price to the PO line UoM.
        seller_uom = supplier.product_uom_id or self.product_id.uom_id
        if seller_uom != po_line_uom:
            price = supplier.price * (po_line_uom.factor / seller_uom.factor)
        else:
            price = supplier.price

        # Convert from supplier currency to PO currency if needed.
        return self._convert_intercompany_price(price, supplier.currency_id)

    def _convert_intercompany_price(self, price_unit, from_currency):
        """Convert a price from the given currency to the PO line currency."""
        self.ensure_one()
        if from_currency and from_currency != self.currency_id:
            price_unit = from_currency._convert(
                price_unit,
                self.currency_id,
                self.company_id,
                self.date_order or fields.Date.context_today(self),
                False,
            )
        return price_unit

    def _reset_price_unit(self, price_unit):
        # Ensure technical_price_unit stays in sync so Odoo does not treat this
        # as a manual user override. Use the intercompany context so the manual
        # edit guard in write() does not reject system-level price updates.
        self.ensure_one()
        self.with_context(force_intercompany_price=True).write({
            "price_unit": price_unit,
            "technical_price_unit": price_unit,
        })

    def write(self, vals):
        # Prevent manual price changes on inter-company PO lines. The price must
        # always come from the vendor company's product cost.
        if "price_unit" in vals and not self.env.context.get("force_intercompany_price"):
            for line in self:
                vendor_company = line._get_vendor_company()
                if not vendor_company or vendor_company == line.company_id:
                    continue
                expected = line._get_vendor_cost(vendor_company)
                if expected is None:
                    continue
                if float_compare(
                    vals["price_unit"],
                    expected,
                    precision_rounding=line.currency_id.rounding,
                ) != 0:
                    raise ValidationError(
                        "Inter-company purchase order lines must use the vendor's product cost. "
                        f"Expected unit price: {expected:.2f}, received: {vals['price_unit']:.2f}."
                    )
        return super().write(vals)

    def reprice_intercompany_lines(self):
        """Public helper used by purchase.order to refresh line prices at confirm time."""
        for line in self:
            line._apply_intercompany_price()
