from odoo import api, fields, models


class PosPaymentMethod(models.Model):
    _inherit = "pos.payment.method"

    is_reference_required = fields.Boolean(
        string="Require Reference Number",
        default=False,
        help=(
            "If checked, the cashier will be prompted to enter a reference/transaction number "
            "when this payment method is used. Non-cash journals default to required; cash journals default to not required."
        ),
    )

    @api.onchange("journal_id")
    def _onchange_journal_id_reference_required(self):
        for method in self:
            if method.journal_id:
                method.is_reference_required = method.journal_id.type != "cash"

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "is_reference_required" not in vals and vals.get("journal_id"):
                journal = self.env["account.journal"].browse(vals["journal_id"])
                vals["is_reference_required"] = journal.type != "cash"
        return super().create(vals_list)

    def write(self, vals):
        if "is_reference_required" not in vals and "journal_id" in vals:
            journal = self.env["account.journal"].browse(vals["journal_id"])
            vals["is_reference_required"] = journal.type != "cash"
        return super().write(vals)

    @api.model
    def _load_pos_data_fields(self, config):
        fields = super()._load_pos_data_fields(config)
        return fields + ["is_reference_required"]
