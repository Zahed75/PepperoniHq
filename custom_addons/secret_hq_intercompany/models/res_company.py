from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    intercompany_vendor_partner_id = fields.Many2one(
        "res.partner",
        string="Intercompany Vendor Contact",
        default=lambda self: self.partner_id,
        help=(
            "The contact that other companies select as the vendor when they purchase from this company. "
            "Odoo's intercompany rules will treat this contact as the company itself, so a sales order is "
            "generated automatically. If left empty, the company partner is used."
        ),
    )

    # Force the sync flag on by default so that validating a parent-company
    # delivery automatically fills the matching outlet receipt with the same
    # quantity (and lots). Without this, the outlet receipt is created with a
    # zero done quantity and the user cannot validate it.
    intercompany_sync_delivery_receipt = fields.Boolean(default=True)

    @api.model
    def _find_company_from_partner(self, partner_id):
        """Return the company represented by the given partner.

        Standard Odoo only recognises a partner as a company when the company
        partner is an ancestor of the partner (parent_of).  We also recognise an
        explicit vendor contact configured on the company, so that a standalone
        partner such as "Master - Pepperoni Ltd" can still trigger the
        intercompany sales order creation.

        As a last resort we match by name so vendor contacts like
        "Master - Pepperoni Ltd" are linked to the "Pepperoni Ltd." company.
        """
        if not partner_id:
            return False
        partner = self.env["res.partner"].sudo().browse(partner_id)
        if not partner.exists():
            return False

        # 1) Standard parent_of relationship.
        company = self.sudo().search([("partner_id", "parent_of", partner_id)], limit=1)
        if company:
            return company

        # 2) Explicit vendor contact configured on the company.
        company = self.sudo().search([("intercompany_vendor_partner_id", "=", partner_id)], limit=1)
        if company:
            return company

        # 3) Fallback: match by name.  This covers setups where the vendor partner
        #    record (e.g. "Master - Pepperoni Ltd") is not a child of the company
        #    partner ("Pepperoni Ltd.") but clearly represents the same company.
        #    We normalise punctuation/spacing so "Ltd" and "Ltd." match.
        import re

        def _normalise(name):
            name = (name or "").lower()
            name = re.sub(r"[^a-z0-9]", "", name)
            for suffix in ("ltd", "limited", "llc", "plc", "inc", "co", "company"):
                if name.endswith(suffix):
                    name = name[: -len(suffix)]
            return name

        partner_norm = _normalise(partner.name)
        if partner_norm:
            # Prefer exact normalised match, then containment.
            companies = self.sudo().search([])
            exact = companies.filtered(lambda c: _normalise(c.name) == partner_norm)
            if exact:
                return exact[0]
            for rec in companies:
                company_norm = _normalise(rec.name)
                if not company_norm:
                    continue
                if company_norm in partner_norm or partner_norm in company_norm:
                    return rec
        return False
