from odoo import api


def migrate(cr, version):
    """Recompute is_reference_required for all POS payment methods.

    Before this version the flag defaulted to False and was only set when a
    journal existed. Journal-less methods such as 'Customer Account' therefore
    did not require a reference. We now require a reference for every payment
    method except cash.

    We update via SQL because the ORM blocks writes to payment methods while
    POS sessions are open.
    """
    env = api.Environment(cr, api.SUPERUSER_ID, {})
    methods = env["pos.payment.method"].with_context(active_test=False).search([])
    for method in methods:
        is_required = not method._is_cash_payment_method()
        cr.execute(
            "UPDATE pos_payment_method SET is_reference_required = %s WHERE id = %s",
            (is_required, method.id),
        )
