from odoo import SUPERUSER_ID, api


def _enable_intercompany_delivery_receipt_sync(env):
    """Turn on the standard delivery->receipt sync on every company.

    When a parent company validates an outgoing delivery, Odoo will then
    automatically fill the matching outlet receipt with the same quantity
    (and lots). Without this flag the receipt is created with a zero done
    quantity and the user gets the 'validating a zero quantity transfer' error.
    """
    companies = env["res.company"].sudo().search([])
    for company in companies:
        if not company.intercompany_sync_delivery_receipt:
            company.intercompany_sync_delivery_receipt = True


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _enable_intercompany_delivery_receipt_sync(env)
