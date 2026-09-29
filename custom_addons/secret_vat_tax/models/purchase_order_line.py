from odoo import models


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    def _prepare_base_line_for_taxes_computation(self):
        """Withholding taxes (TDS/VDS/AIT) on a PO line only say how the
        bill will be SETTLED; they are not part of the PO value. Keep them
        out of the PO totals: worksheet 'Purchase order' Total = Price +
        VAT (100 + 15 = 115), whatever TDS/VDS the line carries."""
        base_line = super()._prepare_base_line_for_taxes_computation()
        if base_line.get('tax_ids'):
            base_line['tax_ids'] = base_line['tax_ids']._bd_without_withholding()
        return base_line
