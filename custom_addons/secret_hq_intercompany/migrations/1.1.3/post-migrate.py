# -*- coding: utf-8 -*-
"""Post-migration for 1.1.3.

Assign default department operations to central-kitchen BOMs that still
have none, using the department prefix already present in the BOM name.
"""

from odoo import api, SUPERUSER_ID
from odoo.addons.secret_hq_intercompany.hooks import (
    _assign_bom_operations,
    _post_init_setup_categories,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _post_init_setup_categories(env)
    _assign_bom_operations(env)
