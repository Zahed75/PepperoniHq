import re

from odoo import SUPERUSER_ID, api


def _normalized(name):
    """Strip spaces and punctuation so names can be compared loosely."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _map_intercompany_vendor_partners(env):
    """Map standalone vendor contacts to the company they represent.

    For companies that have a separate vendor contact such as
    "Master - Pepperoni Ltd", set the new ``intercompany_vendor_partner_id``
    field so that Odoo's standard intercompany rules recognise the vendor and
    create the mirror sales order automatically.
    """
    companies = env["res.company"].sudo().search([])
    for company in companies:
        partner = company.partner_id
        if not partner:
            continue
        company_norm = _normalized(partner.name)
        if not company_norm:
            continue
        # Prefer contacts named "Master - ..." that contain the company name.
        candidates = env["res.partner"].sudo().search(
            [("id", "!=", partner.id), ("name", "ilike", "Master -%")],
            order="id",
        )
        for cand in candidates:
            if company_norm in _normalized(cand.name):
                company.intercompany_vendor_partner_id = cand
                break


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _map_intercompany_vendor_partners(env)
