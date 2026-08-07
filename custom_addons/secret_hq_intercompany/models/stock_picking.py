from odoo import models
from odoo.tools.float_utils import float_is_zero, float_compare


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def button_validate(self):
        self._auto_fill_intercompany_receipts()
        return super().button_validate()

    def _auto_fill_intercompany_receipts(self):
        """Fill done qty/lots on outlet receipts created by intercompany rules.

        Odoo creates the receipt move with demand but zero done quantity and no
        move lines.  This method copies the source delivery's quantities and lots
        into the receipt before validation so the outlet cashier can simply
        click Validate.
        """
        interco_location = self.env.ref("stock.stock_location_inter_company", False)
        if not interco_location:
            return

        for picking in self.filtered(lambda p: p.location_id == interco_location):
            for move in picking.move_ids:
                if not move.product_uom_qty:
                    # Demand may be zero if the source delivery was partial.
                    # Try to copy the demand from the originating delivery move.
                    orig_qty = sum(
                        orig.product_uom_qty
                        for orig in move.move_orig_ids
                        if orig.state == "done"
                    )
                    if orig_qty:
                        move.product_uom_qty = orig_qty

                if float_is_zero(move.quantity, precision_rounding=move.product_uom.rounding):
                    if move.product_uom_qty:
                        move.quantity = move.product_uom_qty

                # Copy lot/serial numbers from the source delivery move lines.
                if move.product_id.tracking in ("lot", "serial") and not move.move_line_ids:
                    for orig_move in move.move_orig_ids:
                        for orig_line in orig_move.move_line_ids:
                            if float_is_zero(orig_line.quantity, precision_rounding=orig_line.product_uom_id.rounding):
                                continue
                            self.env["stock.move.line"].create({
                                "move_id": move.id,
                                "product_id": move.product_id.id,
                                "product_uom_id": move.product_uom.id,
                                "location_id": move.location_id.id,
                                "location_dest_id": move.location_dest_id.id,
                                "lot_id": orig_line.lot_id.id,
                                "quantity": orig_line.quantity,
                            })

    def _action_done(self):
        # When the HQ/source company validates its delivery, immediately sync
        # the quantities and lots into the already-created outlet receipt.
        # This satisfies the requirement that validating the delivery
        # automatically fills the matching receipt.
        # NOTE: Odoo 19's stock.picking._action_done takes no positional args;
        # cancel_backorder is read from context. Do not pass it to super().
        res = super()._action_done()
        interco_location = self.env.ref("stock.stock_location_inter_company", False)
        for picking in self:
            if not interco_location or picking.location_dest_id != interco_location:
                continue
            picking._sync_to_intercompany_receipt()
        return res

    def _sync_to_intercompany_receipt(self):
        """Push done quantities/lots from a delivery to the generated receipt."""
        for move in self.move_ids.filtered(lambda m: m.state == "done"):
            for receipt_move in move.move_dest_ids:
                if receipt_move.state == "done":
                    continue
                if float_is_zero(receipt_move.quantity, precision_rounding=receipt_move.product_uom.rounding):
                    receipt_move.quantity = move.quantity
                # Merge lot quantities from the delivery lines.
                if move.product_id.tracking in ("lot", "serial"):
                    existing_lots = {ml.lot_id.id: ml for ml in receipt_move.move_line_ids if ml.lot_id}
                    for delivery_line in move.move_line_ids:
                        if not delivery_line.lot_id:
                            continue
                        line = existing_lots.get(delivery_line.lot_id.id)
                        if line:
                            if float_compare(
                                line.quantity,
                                delivery_line.quantity,
                                precision_rounding=line.product_uom_id.rounding,
                            ) != 0:
                                line.quantity = delivery_line.quantity
                        else:
                            self.env["stock.move.line"].create({
                                "move_id": receipt_move.id,
                                "product_id": receipt_move.product_id.id,
                                "product_uom_id": receipt_move.product_uom.id,
                                "location_id": receipt_move.location_id.id,
                                "location_dest_id": receipt_move.location_dest_id.id,
                                "lot_id": delivery_line.lot_id.id,
                                "quantity": delivery_line.quantity,
                            })
