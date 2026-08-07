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

        Returns None when the vendor has no cost for this product.
        """
        self.ensure_one()
        product = self.product_id.with_company(vendor_company).sudo()
        cost = product.standard_price
        if not cost:
            return None

        po_line_uom = self.product_uom_id or self.product_id.uom_id
        price_unit = self.product_id.uom_id._compute_price(cost, po_line_uom)

        # Convert from vendor's cost currency to PO currency if needed.
        price_unit = self.product_id.cost_currency_id._convert(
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
