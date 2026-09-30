from odoo import _, fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _action_done(self):
        # Odoo 19 base _action_done returns True (a bool), not a recordset.
        result = super()._action_done()
        # Create the absorbed-VAT landed cost right at receipt validation,
        # from the PO tax configuration, so the stock value immediately
        # reflects Base + Tax (115) instead of waiting for the vendor bill
        # to be posted. Creation is deduplicated per picking, so the
        # bill-post path never duplicates it.
        # The landed cost is NOT reversed when the bill is posted because
        # the bill's price_subtotal is always total_excluded_currency
        # (without tax), so the landed cost is the only way to get the
        # VAT into the stock move value.
        receipts = self.filtered(
            lambda p: p.picking_type_id.code == 'incoming' and p.move_ids.purchase_line_id)
        for picking in receipts:
            for _target, product_costs in picking._secret_vat_receipt_costs().items():
                picking._secret_vat_make_landed_cost_per_product(product_costs)
        return result

    def _secret_vat_receipt_costs(self):
        """{picking: {product: (amount, account)}} of absorbed VAT for this receipt.

        Computed from the purchase order lines' tax configuration
        (rate x PO untaxed amount, shared proportionally to the received
        quantity), so it works even when no vendor bill exists yet.
        Returns per-product amounts so the landed cost can create one
        cost line per product (avoiding blended-rate splits).
        """
        self.ensure_one()
        costs = {}
        for move in self.move_ids.filtered(lambda m: m.state == 'done' and m.purchase_line_id):
            po_line = move.purchase_line_id
            accounts = move.product_id.product_tmpl_id.get_product_accounts()
            stock_accounts = self.env['account.account']
            for key in ('stock_valuation', 'stock_input'):
                if accounts.get(key):
                    stock_accounts |= accounts[key]
            if not stock_accounts:
                continue
            amount = 0.0
            account = self.env['account.account']
            for tax in po_line.tax_ids:
                # Withholding (TDS/VDS) never changes the inventory cost.
                if tax.bd_is_withholding or tax.amount_type != 'percent':
                    continue
                repartition = tax.invoice_repartition_line_ids.filtered(
                    lambda rl: rl.repartition_type == 'tax' and rl.account_id in stock_accounts)
                if repartition:
                    amount += po_line.price_subtotal * tax.amount / 100
                    account = repartition[0].account_id
            if not amount:
                continue
            ordered = po_line.product_qty or 1.0
            share = amount * (move.quantity / ordered)
            product_costs = costs.setdefault(self, {})
            entry = product_costs.setdefault(move.product_id, [0.0, account])
            entry[0] += share
        return costs

    def _secret_vat_general_journal(self):
        """Miscellaneous journal usable by this receipt's company: its own,
        else a parent company's (branches)."""
        self.ensure_one()
        Journal = self.env['account.journal'].sudo()
        company = self.company_id
        return (Journal.search([('company_id', '=', company.id), ('type', '=', 'general')], limit=1)
                or Journal.search(Journal._check_company_domain(company)
                                  + [('type', '=', 'general')], limit=1))

    def _secret_vat_make_landed_cost_per_product(self, product_costs, bill=None):
        """Create and validate the absorbed-VAT landed cost for this picking,
        with ONE cost line per product so each product gets exactly its own
        VAT amount (no blended-rate split).

        Booked Dr/Cr on the same Inventory Valuation account used by the
        absorbed tax, so the general ledger nets to exactly Base + Tax while
        the stock move value increases by the tax amount. Skips pickings
        that already carry this landed cost.
        """
        self.ensure_one()
        LCost = self.env['stock.landed.cost'].sudo()
        journal = self._secret_vat_general_journal()
        if not journal:
            (bill or self).message_post(body=_(
                "Absorbed VAT: no general journal found, landed cost not created."))
            return self.env['stock.landed.cost']
        lc_product = self.env['account.move']._secret_vat_get_lc_product()
        existing = LCost.search([
            ('picking_ids', 'in', self.ids),
            ('cost_lines.product_id', '=', lc_product.id),
            ('state', '!=', 'cancel'),
        ])
        if existing:
            return existing
        cost_line_vals = []
        for product, (amount, account) in product_costs.items():
            if not amount:
                continue
            cost_line_vals.append((0, 0, {
                'product_id': lc_product.id,
                'name': _('Absorbed VAT - %s - %s',
                          bill.name if bill and bill.name else self.name,
                          product.display_name),
                'price_unit': amount,
                'split_method': 'by_current_cost_price',
                'account_id': account.id,
            }))
        if not cost_line_vals:
            return self.env['stock.landed.cost']
        lc = LCost.create({
            'date': self.date_done.date() if self.date_done else fields.Date.context_today(self),
            'vendor_bill_id': bill.id if bill else False,
            'account_journal_id': journal.id,
            'picking_ids': [(6, 0, self.ids)],
            'cost_lines': cost_line_vals,
        })
        try:
            lc.button_validate()
        except UserError as e:
            (bill or self).message_post(body=_(
                "Absorbed VAT: landed cost could not be validated for "
                "%(picking)s: %(error)s", picking=self.name, error=e.args[0]))
            lc.unlink()
            return self.env['stock.landed.cost']
        return lc

    def _secret_vat_make_landed_cost(self, amount, account, bill=None):
        """Create and validate the absorbed-VAT landed cost for this picking.

        Booked Dr/Cr on the same Inventory Valuation account used by the
        absorbed tax, so the general ledger nets to exactly Base + Tax while
        the stock move value increases by the tax amount. Skips pickings
        that already carry this landed cost (the receipt-validation path and
        the bill-post path may both attempt creation).
        """
        self.ensure_one()
        LCost = self.env['stock.landed.cost'].sudo()
        journal = self._secret_vat_general_journal()
        if not journal:
            (bill or self).message_post(body=_(
                "Absorbed VAT: no general journal found, landed cost not created."))
            return self.env['stock.landed.cost']
        lc_product = self.env['account.move']._secret_vat_get_lc_product()
        existing = LCost.search([
            ('picking_ids', 'in', self.ids),
            ('cost_lines.product_id', '=', lc_product.id),
            ('state', '!=', 'cancel'),
        ])
        if existing:
            return existing
        lc = LCost.create({
            'date': self.date_done.date() if self.date_done else fields.Date.context_today(self),
            'vendor_bill_id': bill.id if bill else False,
            'account_journal_id': journal.id,
            'picking_ids': [(6, 0, self.ids)],
            'cost_lines': [(0, 0, {
                'product_id': lc_product.id,
                'name': _('Absorbed VAT - %s', bill.name if bill and bill.name else self.name),
                'price_unit': amount,
                'split_method': 'by_current_cost_price',
                # Credit side booked on the same Inventory Valuation
                # account used by the absorbed tax -> GL nets to zero;
                # only the stock move value increases by this amount.
                'account_id': account.id,
            })],
        })
        try:
            lc.button_validate()
        except UserError as e:
            (bill or self).message_post(body=_(
                "Absorbed VAT: landed cost could not be validated for "
                "%(picking)s: %(error)s", picking=self.name, error=e.args[0]))
            lc.unlink()
            return self.env['stock.landed.cost']
        return lc

    def _secret_vat_topup_landed_cost(self):
        """Bring this receipt's absorbed-VAT landed cost to the amount the
        PO tax configuration calls for (used by the VDS/TDS repair action:
        older versions also absorbed withholding taxes, so e.g. 10 was
        capitalised instead of 15). Creates one adjustment landed cost for
        the difference; no-op when already right."""
        self.ensure_one()
        lc_product = self.env['account.move']._secret_vat_get_lc_product()
        for _target, product_costs in self._secret_vat_receipt_costs().items():
            total_amount = sum(amt for amt, _acct in product_costs.values())
            account = next(iter(product_costs.values()))[1] if product_costs else False
            existing = self.env['stock.landed.cost'].sudo().search([
                ('picking_ids', 'in', self.ids), ('state', '=', 'done'),
            ]).cost_lines.filtered(lambda cl: cl.product_id == lc_product)
            diff = self.company_id.currency_id.round(total_amount - sum(existing.mapped('price_unit')))
            if self.company_id.currency_id.is_zero(diff):
                continue
            journal = self._secret_vat_general_journal()
            if not journal or not account:
                continue
            lc = self.env['stock.landed.cost'].sudo().create({
                'date': fields.Date.context_today(self),
                'account_journal_id': journal.id,
                'picking_ids': [(6, 0, self.ids)],
                'cost_lines': [(0, 0, {
                    'product_id': lc_product.id,
                    'name': _('Absorbed VAT adjustment - %s', self.name),
                    'price_unit': diff,
                    'split_method': 'by_current_cost_price',
                    'account_id': account.id,
                })],
            })
            try:
                with self.env.cr.savepoint():
                    lc.button_validate()
            except UserError as e:
                self.message_post(body=_(
                    "Absorbed VAT: adjustment landed cost could not be validated: %s",
                    e.args[0]))
                lc.unlink()
