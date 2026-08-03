from odoo import api, fields, models
from odoo.exceptions import ValidationError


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
    )
    def _compute_price_unit_and_date_planned_and_name(self):
        # Let Odoo compute the scheduled date and description first; then lock
        # inter-company lines to the vendor's current product cost.
        super()._compute_price_unit_and_date_planned_and_name()

        intercompany_lines = self.filtered(
            lambda l: l.order_id.is_intercompany
            and l.product_id
            and not l.invoice_lines
            and l.company_id
        )
        for line in intercompany_lines:
            vendor_company = line._get_vendor_company()
            if not vendor_company:
                continue
            product = line.product_id.with_company(vendor_company)
            cost = product.standard_price
            if not cost:
                # Keep whatever Odoo computed if vendor has no cost.
                continue
            po_line_uom = line.product_uom_id or line.product_id.uom_id
            price_unit = line.env["account.tax"]._fix_tax_included_price_company(
                line.product_id.uom_id._compute_price(cost, po_line_uom),
                line.product_id.supplier_taxes_id,
                line.tax_ids,
                line.company_id,
            )
            line._reset_price_unit(
                line.product_id.cost_currency_id._convert(
                    price_unit,
                    line.currency_id,
                    line.company_id,
                    line.date_order or fields.Date.context_today(line),
                    False,
                )
            )

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        # Force inter-company lines to vendor cost even if create vals included
        # a different price_unit (compute methods respect manually supplied values).
        for line in lines:
            if line.order_id.is_intercompany and line.product_id and not line.invoice_lines:
                vendor_company = line._get_vendor_company()
                if not vendor_company:
                    continue
                product = line.product_id.with_company(vendor_company)
                cost = product.standard_price
                if not cost:
                    continue
                po_line_uom = line.product_uom_id or line.product_id.uom_id
                price_unit = line.env["account.tax"]._fix_tax_included_price_company(
                    line.product_id.uom_id._compute_price(cost, po_line_uom),
                    line.product_id.supplier_taxes_id,
                    line.tax_ids,
                    line.company_id,
                )
                price_unit = line.product_id.cost_currency_id._convert(
                    price_unit,
                    line.currency_id,
                    line.company_id,
                    line.date_order or fields.Date.context_today(line),
                    False,
                )
                line.with_context(force_intercompany_price=True)._reset_price_unit(price_unit)
        return lines

    def _get_vendor_company(self):
        """Return the res.company whose partner is this PO's vendor."""
        self.ensure_one()
        return self.env["res.company"].search(
            [("partner_id", "=", self.order_id.partner_id.id)], limit=1
        )

    def _reset_price_unit(self, price_unit):
        # Ensure technical_price_unit stays in sync so Odoo does not treat this
        # as a manual user override.
        self.ensure_one()
        self.update({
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
                vendor_company = line._get_vendor_company()
                if not vendor_company:
                    continue
                product = line.product_id.with_company(vendor_company)
                expected = product.standard_price
                if not expected:
                    continue
                po_line_uom = line.product_uom_id or line.product_id.uom_id
                expected = line.product_id.uom_id._compute_price(expected, po_line_uom)
                if not fields.Float.is_zero(
                    vals["price_unit"] - expected,
                    precision_rounding=line.currency_id.rounding,
                ):
                    raise ValidationError(
                        "Inter-company purchase order lines must use the vendor's product cost. "
                        f"Expected unit price: {expected}, received: {vals['price_unit']}."
                    )
        return super().write(vals)
