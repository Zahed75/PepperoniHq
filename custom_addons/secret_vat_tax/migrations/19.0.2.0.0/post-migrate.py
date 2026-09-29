from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Upgrade from 19.0.1.x: flag existing TDS/VDS/AIT purchase taxes."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['account.tax']._bd_flag_withholding_taxes()
