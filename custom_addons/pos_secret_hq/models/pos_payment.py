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
            "credit_customer",
        ]

    def write(self, vals):
        """Allow editing reference_number and payment_method_id on posted POS payments.

        The standard _check_amount constraint blocks any write to a payment
        linked to a posted order.  We bypass that constraint when only the
        reference_number and/or payment_method_id is being changed, so
        cashiers can fix the payment method or transaction reference after the
        order is validated (but before the session is closed).
        """
        allowed_fields = {"reference_number", "payment_method_id"}
        if set(vals.keys()).issubset(allowed_fields):
            if "payment_method_id" in vals:
                self._check_reference_required(vals)
            return super(PosPayment, self.with_context(bypass_pos_payment_check=True)).write(vals)
        return super().write(vals)

    def _check_reference_required(self, vals):
        """Ensure a reference number is provided when the new payment method requires it."""
        for payment in self:
            new_method_id = vals.get("payment_method_id")
            if new_method_id and isinstance(new_method_id, (list, tuple)):
                new_method_id = new_method_id[0]
            if not new_method_id:
                continue
            method = self.env["pos.payment.method"].browse(new_method_id)
            reference = vals.get("reference_number", payment.reference_number)
            if method.is_reference_required and not reference:
                raise ValidationError(
                    self.env._(
                        "A reference number is required for payment method '%s'.",
                        method.name,
                    )
                )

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
