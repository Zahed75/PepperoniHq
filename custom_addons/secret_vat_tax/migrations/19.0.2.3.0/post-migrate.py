# Copyright 2026 Syscomatic
"""Post-migration for secret_vat_tax 19.0.2.3.0.

No-op migration: the 19.0.2.3.0 version bump is for the stock_picking.py
and account_move.py changes that ensure the landed cost is NOT reversed
when the bill is posted (the bill's price_subtotal is always
total_excluded_currency, so the landed cost is the only way to get the
VAT into the stock move value).
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    _logger.info(
        "secret_vat_tax 19.0.2.3.0: landed cost is no longer reversed "
        "on bill posting (price_subtotal is always total_excluded_currency).")
