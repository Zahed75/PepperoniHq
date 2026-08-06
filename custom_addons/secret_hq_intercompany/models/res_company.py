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
        """
        if not partner_id:
            return False
        company = self.sudo().search([("partner_id", "parent_of", partner_id)], limit=1)
        if company:
            return company
        company = self.sudo().search([("intercompany_vendor_partner_id", "=", partner_id)], limit=1)
        return company or False
