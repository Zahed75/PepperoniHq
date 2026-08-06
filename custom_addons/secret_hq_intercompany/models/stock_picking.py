from odoo import models
from odoo.tools.float_utils import float_is_zero


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def button_validate(self):
        # Inter-company receipts are created from the source company's delivery
        # with a move but no move lines. Cashiers/outlet users often click
        # Validate without manually entering the received quantity, which then
        # raises the standard zero-quantity error. Auto-fill the done quantity
        # to the expected demand for inter-company transit receipts only.
        interco_location = self.env.ref("stock.stock_location_inter_company", False)
        for picking in self:
            if not interco_location or picking.location_id != interco_location:
                continue
            for move in picking.move_ids:
                if (
                    move.product_uom_qty
                    and float_is_zero(move.quantity, precision_rounding=move.product_uom.rounding)
                ):
                    move.quantity = move.product_uom_qty
        return super().button_validate()
