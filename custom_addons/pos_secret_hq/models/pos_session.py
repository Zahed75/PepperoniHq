from odoo import api, models


class PosSession(models.Model):
    _inherit = "pos.session"

    @api.model
    def _load_pos_data_models(self, config):
        models = super()._load_pos_data_models(config)
        # Load partner categories so the POS customer list can filter by
        # the credit_customer tag.
        if "res.partner.category" not in models:
            models.append("res.partner.category")
        return models
