from odoo import api, models


class ResPartnerCategory(models.Model):
    _name = "res.partner.category"
    _inherit = ["res.partner.category", "pos.load.mixin"]

    @api.model
    def _load_pos_data_domain(self, data, config):
        # Only load the credit-customer tag into the POS; this is the only tag
        # the customer list needs to filter on.
        return [("name", "ilike", "credit_customer")]

    @api.model
    def _load_pos_data_fields(self, config):
        return ["id", "name"]
