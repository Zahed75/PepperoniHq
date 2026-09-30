from odoo import models, tools


class StockLandedCost(models.Model):
    _inherit = 'stock.landed.cost'

    def _secret_vat_reallocate_per_product(self, line_products):
        """Rewrite this landed cost's valuation adjustment lines so every
        cost line lands ONLY on the moves of the product its amount was
        computed for.

        Odoo's standard split methods ('By Current Cost', ...) spread EACH
        cost line across ALL moves of the picking, which blends the VAT rates
        of the whole receipt onto every product (a receipt with 15% and 7.5%
        lines absorbs ~13.9% on both).  The absorbed-VAT logic computes the
        exact VAT per product, so after ``compute_landed_cost()`` the
        adjustment lines are rewritten to match: within one cost line the
        amount is shared by the product's own moves in proportion to their
        former cost (fallback: quantity, then equal split), and every other
        move gets 0.

        Must be called after ``compute_landed_cost()`` and before
        ``button_validate()``.  ``_check_sum`` stays valid: each cost line's
        adjustments still sum exactly to its ``price_unit`` (the rounding
        remainder goes to the biggest line, like the standard compute).

        :param line_products: {stock.landed.cost.lines: product.product}
        """
        self.ensure_one()
        currency = self.currency_id
        rounding = currency.rounding
        for cost_line, product in line_products.items():
            lines = self.valuation_adjustment_lines.filtered(
                lambda l: l.cost_line_id == cost_line)
            if not lines:
                continue
            target = lines.filtered(lambda l: l.move_id.product_id == product)
            others = lines - target
            if others:
                others.write({'additional_landed_cost': 0.0})
            if not target:
                continue
            amount = cost_line.price_unit
            total_cost = sum(currency.round(l.former_cost) for l in target)
            total_qty = sum(target.mapped('quantity'))
            biggest = max(target, key=lambda l: abs(l.former_cost))
            value_split = 0.0
            for line in target:
                if total_cost:
                    share = currency.round(line.former_cost) / total_cost
                elif total_qty:
                    share = line.quantity / total_qty
                else:
                    share = 1.0 / len(target)
                value = tools.float_round(
                    share * amount, precision_rounding=rounding,
                    rounding_method='HALF-UP')
                line.additional_landed_cost = value
                value_split += value
            diff = currency.round(amount - value_split)
            if not currency.is_zero(diff):
                biggest.additional_landed_cost += diff
