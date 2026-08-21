from odoo import api, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.model
    def _load_pos_data_fields(self, config):
        fields = super()._load_pos_data_fields(config)
        # Load partner tags so the POS customer list can filter by credit_customer.
        if "category_id" not in fields:
            fields.append("category_id")
        return fields
