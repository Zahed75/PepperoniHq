from odoo import api, fields, models


class PosPaymentMethod(models.Model):
    _inherit = "pos.payment.method"

    is_reference_required = fields.Boolean(
        string="Require Reference Number",
        default=True,
        help=(
            "If checked, the cashier will be prompted to enter a reference/transaction number "
            "when this payment method is used. Non-cash payment methods (bank journals, customer account, etc.) "
            "default to required; cash journals and methods named 'Cash' default to not required."
        ),
    )

    @api.onchange("journal_id")
    def _onchange_journal_id_reference_required(self):
        for method in self:
            method.is_reference_required = not method._is_cash_payment_method()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "is_reference_required" not in vals:
                vals["is_reference_required"] = not self._is_cash_from_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        if "is_reference_required" not in vals and "journal_id" in vals:
            vals["is_reference_required"] = not self._is_cash_from_vals(vals)
        return super().write(vals)

    @api.model
    def _is_cash_from_vals(self, vals):
        """Return True if the values describe a cash payment method."""
        journal_id = vals.get("journal_id")
        if journal_id:
            journal = self.env["account.journal"].browse(journal_id)
            return journal.type == "cash"
        # No journal: use the name as a fallback (e.g. manual 'Cash' methods).
        name = vals.get("name") or ""
        return "cash" in name.lower()

    def _is_cash_payment_method(self):
        """Return True if this payment method is cash-based."""
        self.ensure_one()
        if self.journal_id:
            return self.journal_id.type == "cash"
        # Fallback for journal-less methods such as Customer Account or manual Cash.
        return "cash" in (self.name or "").lower()


# Hook called right after the module is installed to fix existing records.
def _post_init_reference_required(env):
    """Set is_reference_required on all existing payment methods based on journal type."""
    methods = env["pos.payment.method"].with_context(active_test=False).search([])
    for method in methods:
        method.is_reference_required = not method._is_cash_payment_method()
