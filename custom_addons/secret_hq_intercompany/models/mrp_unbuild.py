from odoo import _, models
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare


class MrpUnbuild(models.Model):
    _inherit = "mrp.unbuild"

    def action_unbuild(self):
        """Block the conversion when the source product is not in stock.

        Standard Odoo unbuilds (e.g. converting a whole cake into slices)
        without checking availability, silently driving the source location
        negative.  The source product must actually be available at the
        unbuild location before the conversion is allowed.
        """
        Quant = self.env["stock.quant"].sudo()
        for unbuild in self:
            product = unbuild.product_id
            if not product or not product.is_storable:
                continue
            needed = unbuild.product_uom_id._compute_quantity(
                unbuild.product_qty, product.uom_id)
            available = Quant._get_available_quantity(
                product, unbuild.location_id, unbuild.lot_id)
            if float_compare(available, needed, precision_rounding=product.uom_id.rounding) < 0:
                raise UserError(_(
                    "Cannot unbuild/convert %(product)s: need %(needed)s %(uom)s at "
                    "%(location)s, but only %(available)s available. Receive or "
                    "transfer stock first.",
                    product=product.display_name,
                    needed=round(needed, 4),
                    uom=product.uom_id.name,
                    location=unbuild.location_id.display_name,
                    available=round(max(available, 0.0), 4),
                ))
        return super().action_unbuild()
