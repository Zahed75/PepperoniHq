from odoo import _, models
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    def button_mark_done(self):
        self._secret_check_components_stock()
        return super().button_mark_done()

    def _secret_check_components_stock(self):
        """Block finishing a manufacturing order when a storable component is
        not available at the components location.

        Standard Odoo silently force-consumes missing components and drives
        the location negative (this is why e.g. cake conversions completed
        "smoothly" without any whole cake in stock).  The remaining demand of
        each raw move must be covered by the free stock at the MO's components
        location, plus what the move itself already reserved.
        """
        Quant = self.env["stock.quant"].sudo()
        errors = []
        for production in self:
            location = production.location_src_id
            moves = production.move_raw_ids.filtered(
                lambda m: m.state not in ("done", "cancel") and m.product_id.is_storable)
            for move in moves:
                product = move.product_id
                remaining = max(move.product_uom_qty - move.quantity, 0.0)
                needed = move.product_uom._compute_quantity(remaining, product.uom_id)
                if not needed:
                    continue
                available = Quant._get_available_quantity(product, location)
                own_reserved = sum(
                    ml.product_uom_id._compute_quantity(ml.quantity, product.uom_id)
                    for ml in move.move_line_ids)
                usable = available + own_reserved
                if float_compare(usable, needed, precision_rounding=product.uom_id.rounding) < 0:
                    errors.append(_(
                        "- %(product)s: need %(needed)s %(uom)s, only %(available)s available at %(location)s",
                        product=product.display_name,
                        needed=round(needed, 4),
                        uom=product.uom_id.name,
                        available=round(max(usable, 0.0), 4),
                        location=location.display_name,
                    ))
        if errors:
            raise UserError(_(
                "Cannot finish: insufficient component stock. Transfer or receive "
                "the missing quantities first.\n%(lines)s",
                lines="\n".join(errors)))

