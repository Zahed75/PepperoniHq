from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare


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
        "order_id.is_intercompany",
    )
    def _compute_price_unit_and_date_planned_and_name(self):
        # Let Odoo compute the scheduled date, description, and default price first.
        super()._compute_price_unit_and_date_planned_and_name()

        # For inter-company PO lines, lock the price to the vendor's current
        # product cost. This re-runs whenever the product, UoM, or intercompany
        # flag changes, so the line is always correct even when the user adds a
        # line after the order was created.
        for line in self:
            line._apply_intercompany_price()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            line._apply_intercompany_price()
        return lines

    def _apply_intercompany_price(self):
        """Snap the line price to the vendor's current product cost if applicable."""
        self.ensure_one()
        if not self.is_intercompany or not self.product_id or self.invoice_lines or not self.company_id:
            return
        vendor_cost = self._get_vendor_cost()
        if vendor_cost is None:
            return
        self.with_context(force_intercompany_price=True)._reset_price_unit(vendor_cost)

    def _get_vendor_company(self):
        """Return the res.company whose partner is this PO's vendor."""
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

    def _get_vendor_cost(self):
        """Return the vendor company's product cost converted to the PO line price.

        Returns None when the vendor is not a company or the vendor has no cost.
        """
        self.ensure_one()
        vendor_company = self._get_vendor_company()
        if not vendor_company:
            return None
        product = self.product_id.with_company(vendor_company)
        cost = product.standard_price
        if not cost:
            return None

        po_line_uom = self.product_uom_id or self.product_id.uom_id
        price_unit = self.env["account.tax"]._fix_tax_included_price_company(
            self.product_id.uom_id._compute_price(cost, po_line_uom),
            self.product_id.supplier_taxes_id,
            self.tax_ids,
            self.company_id,
        )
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
        self.with_context(force_intercompany_price=True).update({
            "price_unit": price_unit,
            "technical_price_unit": price_unit,
        })

    def write(self, vals):
        # Prevent manual price changes on inter-company PO lines. The price must
        # always come from the vendor company's product cost.
        if "price_unit" in vals and not self.env.context.get("force_intercompany_price"):
            for line in self:
                if not line.is_intercompany:
                    continue
                expected = line._get_vendor_cost()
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
