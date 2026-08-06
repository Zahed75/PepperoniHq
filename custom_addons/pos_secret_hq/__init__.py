from . import models


def _post_init_reference_required(env):
    """Set is_reference_required on all existing payment methods after install."""
    methods = env["pos.payment.method"].with_context(active_test=False).search([])
    for method in methods:
        method.is_reference_required = not method._is_cash_payment_method()
