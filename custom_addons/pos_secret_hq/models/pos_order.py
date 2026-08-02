from odoo import api, fields, models


class PosOrder(models.Model):
    _inherit = "pos.order"

    payment_reference_numbers = fields.Char(
        string="Payment References",
        compute="_compute_payment_reference_numbers",
        store=False,
        help="Reference numbers captured from POS payments, shown in the orders list.",
    )

    @api.depends("payment_ids.reference_number")
    def _compute_payment_reference_numbers(self):
        for order in self:
            refs = [p.reference_number for p in order.payment_ids if p.reference_number]
            order.payment_reference_numbers = ", ".join(refs) if refs else False
