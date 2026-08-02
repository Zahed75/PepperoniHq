from odoo import api, fields, models


class PosPayment(models.Model):
    _inherit = "pos.payment"

    reference_number = fields.Char(
        string="Reference Number",
        help="Transaction/reference number captured for non-cash payments.",
    )

    @api.model
    def _load_pos_data_fields(self, config):
        fields = super()._load_pos_data_fields(config)
        return fields + [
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
