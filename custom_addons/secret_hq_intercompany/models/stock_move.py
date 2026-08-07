from odoo import models
from odoo.tools.float_utils import float_compare
from .purchase_order import _find_company_from_partner


class StockMove(models.Model):
    _inherit = "stock.move"

    def _action_done(self, cancel_backorder=False):
        # For inter-company receipts, snap the PO line price to the vendor's
        # current product cost before Odoo values the stock move. This ensures
        # the outlet receives at the latest parent/outlet cost even if it
        # changed after the PO was created.
        self._reprice_intercompany_purchase_lines()
        res = super()._action_done(cancel_backorder)
        # When the source company validates its delivery, keep the linked SO
        # line price in sync with the current seller cost as well, so both the
        # seller invoice and the buyer receipt reflect the same cost price.
        self._sync_intercompany_sale_prices()
        self._sync_intercompany_standard_price()
        return res

    def _get_purchase_vendor_company(self, purchase):
        """Return the res.company whose partner is the PO vendor."""
        return _find_company_from_partner(self.env, purchase.partner_id)

    def _reprice_intercompany_purchase_lines(self):
        """Update inter-company PO line prices and stock move prices to the vendor's current cost."""
        for move in self:
            purchase_line = move.purchase_line_id
            if not purchase_line or not purchase_line.order_id.is_intercompany or not move.product_id:
                continue
            purchase = purchase_line.order_id
            vendor_company = self._get_purchase_vendor_company(purchase)
            if not vendor_company:
                continue

            product = move.product_id.with_company(vendor_company).sudo()
            vendor_cost = product.standard_price
            if not vendor_cost:
                continue
            po_line_uom = purchase_line.product_uom_id or move.product_id.uom_id
            expected_price = move.product_id.uom_id._compute_price(vendor_cost, po_line_uom)

            if float_compare(purchase_line.price_unit, expected_price, precision_rounding=purchase.currency_id.rounding) != 0:
                # Bypass the manual-edit guard so the system can always refresh the price.
                purchase_line.with_context(force_intercompany_price=True).write({
                    "price_unit": expected_price,
                    "technical_price_unit": expected_price,
                })

            # Ensure the stock move is valued at the latest PO line price. For FIFO/AVCO
            # products Odoo uses the move's price_unit at validation time, so we must keep
            # it in sync with the PO line.
            move_price_in_product_uom = purchase_line.product_uom_id._compute_price(
                purchase_line.price_unit, move.product_id.uom_id
            )
            if float_compare(move.price_unit, move_price_in_product_uom, precision_rounding=move.company_id.currency_id.rounding) != 0:
                move.price_unit = move_price_in_product_uom

    def _sync_intercompany_sale_prices(self):
        """Update inter-company SO line prices to the seller's current cost.

        When a source delivery is validated, the linked sales order should also
        reflect the current seller cost so the intercompany invoice/revenue is
        at cost (zero intercompany profit).
        """
        for move in self:
            if not move.sale_line_id or not move.product_id or not move.company_id:
                continue
            sale_line = move.sale_line_id
            sale_order = sale_line.order_id
            if not sale_order.is_intercompany:
                continue
            customer_company = _find_company_from_partner(self.env, sale_order.partner_id)
            if not customer_company or customer_company == move.company_id:
                continue

            product = move.product_id.with_company(move.company_id).sudo()
            cost = product.standard_price
            if not cost:
                continue

            so_line_uom = sale_line.product_uom_id or move.product_id.uom_id
            expected_price = move.product_id.uom_id._compute_price(cost, so_line_uom)

            if float_compare(sale_line.price_unit, expected_price, precision_rounding=sale_line.currency_id.rounding) == 0:
                continue

            sale_line.with_context(force_intercompany_price=True).write({
                "price_unit": expected_price,
                "technical_price_unit": expected_price,
            })

    def _sync_intercompany_standard_price(self):
        """Propagate the vendor's cost into the receiving company's product cost.

        When an outlet receives stock from its parent or from another outlet, the
        product's standard price in the receiving company is updated to the PO
        unit price so that inventory is valued at the seller's cost.

        For AVCO/FIFO products Odoo already values the stock from the PO price,
        so we only force the standard_price field for products using the
        standard cost method.
        """
        for move in self:
            purchase = move.purchase_line_id.order_id
            if not purchase or not purchase.is_intercompany or not move.product_id or not move.company_id:
                continue
            if move.state != "done" or move.quantity <= 0:
                continue

            product = move.product_id.with_company(move.company_id)
            cost_method = product.categ_id.with_company(move.company_id).property_cost_method
            if cost_method != "standard":
                continue

            purchase_line = move.purchase_line_id
            # PO price is per purchase line UoM; convert to product's base UoM.
            cost_in_product_uom = purchase_line.product_uom_id._compute_price(
                purchase_line.price_unit, move.product_id.uom_id
            )

            precision = product.cost_currency_id.rounding
            if float_compare(product.standard_price, cost_in_product_uom, precision_rounding=precision) == 0:
                continue

            # Sudo to bypass multi-company write restrictions on the product.
            product.sudo().write({"standard_price": cost_in_product_uom})
