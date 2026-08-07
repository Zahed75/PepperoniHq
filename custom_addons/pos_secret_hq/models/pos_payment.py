from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PosPayment(models.Model):
    _inherit = "pos.payment"

    reference_number = fields.Char(
        string="Reference Number",
        help="Transaction/reference number captured for non-cash payments.",
    )

    @api.model
    def _load_pos_data_fields(self, config):
        fields = super()._load_pos_data_fields(config)
        # id and write_date are required by the POS dynamic-model sync
        # (devices_synchronisation.js constructOrdersDomain).
        return fields + [
            "id",
            "write_date",
            "reference_number",
            "pos_order_id",
            "payment_method_id",
            "amount",
            "payment_date",
            "payment_status",
            "ticket",
            "is_change",
            "uuid",
            "currency_id",
            "company_id",
            "session_id",
        ]

    def write(self, vals):
        """Allow editing reference_number on posted POS payments.

        The standard _check_amount constraint blocks any write to a payment
        linked to a posted order.  We bypass that constraint when only the
        reference_number is being changed, so cashiers can fix typos in
        transaction references after the session is closed.
        """
        if set(vals.keys()) == {"reference_number"}:
            return super(PosPayment, self.with_context(bypass_pos_payment_check=True)).write(vals)
        return super().write(vals)

    @api.constrains("amount")
    def _check_amount(self):
        if self.env.context.get("bypass_pos_payment_check"):
            return
        # Re-implement the standard guard: block amount changes only.
        for payment in self:
            if payment.pos_order_id.state == "done" or payment.pos_order_id.account_move:
                raise ValidationError(
                    self.env._("You cannot edit a payment for a posted order.")
                )
