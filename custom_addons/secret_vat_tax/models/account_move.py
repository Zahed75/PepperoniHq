import logging

from odoo import _, models

_logger = logging.getLogger(__name__)

ABSORB_CTX = 'secret_vat_absorbing'


class AccountMove(models.Model):
    _inherit = 'account.move'

    def create(self, vals_list):
        # The absorbing guard also covers the super() call: Odoo's dynamic
        # line sync writes to the move while it is being created, which
        # would otherwise re-enter the absorb logic mid-construction.
        if self.env.context.get(ABSORB_CTX):
            return super().create(vals_list)
        moves = super(AccountMove, self.with_context(**{ABSORB_CTX: True})).create(vals_list)
        moves.with_context(**{ABSORB_CTX: False})._secret_vat_absorb_tax_lines()
        return moves.with_env(self.env)

    def write(self, vals):
        # Never run the absorb logic INSIDE Odoo's dynamic-line sync (it
        # deletes/rewrites journal items while Odoo is still rebuilding
        # them, which corrupted the payment-term line, e.g. on "Upload
        # bill" + purchase-order auto-complete). Run it once, after the
        # outermost write has fully synced the move.
        if self.env.context.get(ABSORB_CTX):
            return super().write(vals)
        res = super(AccountMove, self.with_context(**{ABSORB_CTX: True})).write(vals)
        self.filtered(lambda m: m.state == 'draft')._secret_vat_absorb_tax_lines()
        return res

    def _post(self, soft=True):
        # Put the bill in its final (absorbed) shape while it is still a
        # draft, so nothing has to touch posted journal items afterwards.
        self.filtered(lambda m: m.state == 'draft')._secret_vat_absorb_tax_lines()
        posted = super()._post(soft=soft)
        posted._secret_vat_absorb_tax_lines()
        bills = posted.filtered(lambda m: m.move_type in ('in_invoice', 'in_refund')).sudo()
        bills._secret_vat_create_tax_memo()
        bills._secret_vat_create_landed_costs()
        return posted

    def button_cancel(self):
        res = super().button_cancel()
        for bill in self:
            memo = bill._secret_vat_tax_memo()
            if memo:
                memo = memo.sudo()
                if memo.state == 'posted':
                    memo.button_cancel()
                memo.button_draft()
                memo.unlink()
        return res

    # ------------------------------------------------------------------
    # Absorbed VAT -> merge tax into the product journal line
    # ------------------------------------------------------------------
    def _secret_vat_absorb_tax_lines(self):
        """Show Base + Tax as the product line's amount on the Inventory
        Valuation account (the client wants to see '115.00' on the product
        line) while the bill's journal total stays Base + Tax (115):

        * the product line's amount is set to price_subtotal + absorbed VAT
          (100 -> 115). This is deterministic, so a line that an older
          version got wrong (e.g. TDS absorbed too: 110) is corrected on
          the next draft save / posting;
        * the absorbed VAT tax lines are REMOVED from the bill (the amount
          lives in the product line) — as are any withholding (TDS/VDS)
          tax lines on vendor bills: withholding is booked by the linked
          VDS/TDS entry, never by the bill itself;
        * legacy '(absorbed)' contra lines from older versions are removed;
        * the standard Tax Report (BD) keeps seeing base = 100 and tax = 15
          through the memo entry created at posting time
          (``_secret_vat_create_tax_memo``).

        Withholding taxes (TDS/VDS/AIT) are NEVER absorbed: they do not
        change the inventory cost (worksheet: Inventory Dr 115 at GRN).
        Idempotent.
        """
        if self.env.context.get(ABSORB_CTX):
            return
        self = self.with_context(**{ABSORB_CTX: True})
        for bill in self:
            if (bill.move_type not in ('in_invoice', 'in_refund')
                    or bill.state != 'draft' and bill.state != 'posted'
                    or not bill.invoice_line_ids):
                continue
            # with_company: product accounts (and so the 'absorbed' test)
            # must resolve in the bill's own company.
            bill = bill.with_company(bill.company_id).sudo()
            if bill.state == 'posted' and not bill._secret_vat_needs_absorb():
                continue  # never rewrite a posted bill that is already right
            sign = 1.0 if bill.move_type == 'in_invoice' else -1.0
            comp_cur = bill.company_currency_id
            absorbed_taxes = bill._secret_vat_absorbed_taxes()
            # 1) Product lines: amount = untaxed + absorbed VAT.
            for line in bill.invoice_line_ids.filtered(lambda l: l.display_type == 'product'):
                target_cur, touch = bill._secret_vat_line_target(line, sign)
                if not touch:
                    continue
                cur = line.currency_id or comp_cur
                if cur.compare_amounts(line.amount_currency, target_cur) == 0:
                    continue
                if cur == comp_cur:
                    balance = target_cur
                else:
                    rate = line.currency_rate or bill.invoice_currency_rate
                    balance = comp_cur.round(target_cur / rate) if rate else target_cur
                line.write({'amount_currency': target_cur, 'balance': balance})
            # 2) Drop absorbed VAT tax lines, withholding tax lines of
            #    vendor bills and legacy '(absorbed)' contra lines.
            #    `dynamic_unlink` bypasses Odoo's tax-line deletion guard and
            #    `check_move_validity=False` the transient imbalance (the
            #    payable line is re-asserted below).
            to_delete = bill.line_ids.filtered(
                lambda l: l.tax_line_id and (
                    l.tax_line_id in absorbed_taxes
                    or (l.tax_line_id.bd_is_withholding
                        and (bill.state == 'draft' or bill.bd_wht_markers_only))))
            to_delete |= bill.line_ids.filtered(
                lambda l: '(absorbed)' in (l.name or '') and not l.tax_line_id)
            if to_delete:
                to_delete.with_context(
                    dynamic_unlink=True, check_move_validity=False,
                    force_delete=True).unlink()
            # 3) Keep the payable line exact (draft auto-balancing can lag
            #    one step behind the edits above).
            others = bill.line_ids.filtered(
                lambda l: l.account_id.account_type != 'liability_payable')
            payable = bill.line_ids.filtered(
                lambda l: l.account_id.account_type == 'liability_payable')
            if len(payable) == 1:
                target_bal = -sum(others.mapped('balance'))
                target_cur = -sum(others.mapped('amount_currency'))
                if (comp_cur.compare_amounts(payable.balance, target_bal)
                        or (payable.currency_id or comp_cur).compare_amounts(
                            payable.amount_currency, target_cur)):
                    payable.with_context(check_move_validity=False).write({
                        'balance': target_bal,
                        'amount_currency': target_cur,
                    })

    def _secret_vat_line_target(self, line, sign):
        """(expected signed amount_currency, should_touch) of one product
        line: price_subtotal + absorbed VAT. Only lines carrying an absorbed
        tax or booked on the product's stock account are managed."""
        absorbed = 0.0
        for tax in line.tax_ids:
            amount, _account = self._secret_vat_tax_absorbed_amount(tax, line)
            absorbed += amount
        cur = line.currency_id or self.company_currency_id
        target = cur.round(sign * (line.price_subtotal + absorbed))
        if absorbed:
            return target, True
        stock_accounts = self._secret_vat_stock_accounts(line)
        return target, bool(stock_accounts and line.account_id in stock_accounts)

    def _secret_vat_needs_absorb(self):
        """True when a posted bill is not in the absorbed shape yet."""
        self.ensure_one()
        sign = 1.0 if self.move_type == 'in_invoice' else -1.0
        absorbed_taxes = self._secret_vat_absorbed_taxes()
        if self.line_ids.filtered(lambda l: l.tax_line_id in absorbed_taxes):
            return True
        for line in self.invoice_line_ids.filtered(lambda l: l.display_type == 'product'):
            target, touch = self._secret_vat_line_target(line, sign)
            cur = line.currency_id or self.company_currency_id
            if touch and cur.compare_amounts(line.amount_currency, target):
                return True
        return False

    def _secret_vat_stock_accounts(self, line):
        """Stock valuation account(s) of the product of an invoice line."""
        stock_accounts = self.env['account.account']
        if not line.product_id:
            return stock_accounts
        accounts = line.product_id.product_tmpl_id.get_product_accounts()
        for key in ('stock_valuation', 'stock_input'):
            if accounts.get(key):
                stock_accounts |= accounts[key]
        return stock_accounts

    def _secret_vat_absorbed_taxes(self):
        """Taxes on this bill whose invoice repartition account is one of
        the product's stock accounts (i.e. absorbed into inventory)."""
        self.ensure_one()
        absorbed = self.env['account.tax']
        for line in self.invoice_line_ids:
            for tax in line.tax_ids:
                _amount, account = self._secret_vat_tax_absorbed_amount(tax, line)
                if account:
                    absorbed |= tax
        return absorbed

    # ------------------------------------------------------------------
    # Absorbed VAT -> memo entry feeding the standard Tax Report
    # ------------------------------------------------------------------
    def _secret_vat_tax_memo(self):
        """The memo entry linked to this bill, if any."""
        self.ensure_one()
        if not self.name:
            return self.env['account.move']
        return self.env['account.move'].sudo().search([
            ('move_type', '=', 'entry'),
            ('journal_id', '=', self.journal_id.id),
            ('ref', '=', f'{self.name} - Absorbed VAT'),
        ], limit=1)

    def _secret_vat_create_tax_memo(self):
        """Create (or repair) the memo entry that keeps the absorbed VAT
        visible in the standard Tax Report (BD) without inflating the
        bill's journal total:

        Dr {tax}   {amount}  tag P_xx Tax   (the tax amount for the report)
        Cr {tax}   {amount}  tag P_xx Base  (brings the report base back
                                              from 115 to 100)

        Both lines sit on the same stock account the tax used, so the GL
        nets to zero. Idempotent: an existing memo is verified and rebuilt
        if its lines drift.
        """
        Tag = self.env['account.account.tag'].sudo()
        Line = self.env['account.move.line'].sudo()
        for bill in self:
            if bill.move_type not in ('in_invoice', 'in_refund') or not bill.name:
                continue
            bill = bill.with_company(bill.company_id).sudo()
            sign = 1.0 if bill.move_type == 'in_invoice' else -1.0
            wanted = []  # (tax, amount, account, tax_tag, base_tag)
            for line in bill.invoice_line_ids:
                for tax in line.tax_ids:
                    amount, account = bill._secret_vat_tax_absorbed_amount(tax, line)
                    if not amount or not account:
                        continue
                    code = tax._secret_vat_bd_report_code()
                    tax_tag = base_tag = Tag.browse()
                    if code:
                        # Odoo 19 tags are sign-less; the report engine
                        # matches (name, country) and applies the sign from
                        # the expression formula.
                        tax_tag = Tag.search(
                            [('name', '=', f'{code} Tax'),
                             ('applicability', '=', 'taxes')], limit=1)
                        base_tag = Tag.search(
                            [('name', '=', f'{code} Base'),
                             ('applicability', '=', 'taxes')], limit=1)
                    wanted.append((tax, amount, account, tax_tag, base_tag))
            if not wanted:
                continue
            memo = bill._secret_vat_tax_memo()
            if memo and memo.line_ids:
                have = {t.name for l in memo.line_ids for t in l.tax_tag_ids}
                need = ({t.name for _x, _a, _c, t, _b in wanted if t}
                        | {b.name for _x, _a, _c, _t, b in wanted if b})
                healthy = (
                    len(memo.line_ids) == 2 * len(wanted)
                    and memo.state == 'posted'
                    and abs(sum(memo.line_ids.mapped('debit'))
                            - sum(w for _t, w, _a, _x, _y in wanted)) < 0.01
                    and need <= have
                )
            else:
                healthy = False
            if memo and not healthy:
                # Broken/stale memo (wrong amounts, wrong/missing tags):
                # rebuild it below.
                memo = memo.sudo()
                if memo.state == 'posted':
                    memo.button_cancel()
                memo.button_draft()
                memo.line_ids.unlink()
            if not memo:
                memo = self.env['account.move'].sudo().create({
                    'move_type': 'entry',
                    'journal_id': bill.journal_id.id,
                    'date': bill.date,
                    'ref': f'{bill.name} - Absorbed VAT',
                    'partner_id': bill.partner_id.id,
                    'company_id': bill.company_id.id,
                })
            if memo.line_ids:
                continue  # existing healthy memo
            # Writing the first line leaves the entry one-sided; the
            # balance check is re-enabled by action_post() at the end.
            memo_lines = Line.with_context(check_move_validity=False)
            for tax, amount, account, tax_tag, base_tag in wanted:
                # debit/credit/balance are computed fields in Odoo 19:
                # values passed at create() are dropped, so create the line
                # bare and force the amounts/tag through write().
                dr = memo_lines.create({
                    'move_id': memo.id,
                    'account_id': account.id,
                    'name': tax.name,
                    'partner_id': bill.partner_id.id,
                })
                dr.write({
                    'debit': amount if sign > 0 else 0.0,
                    'credit': amount if sign < 0 else 0.0,
                    'balance': sign * amount,
                    'amount_currency': sign * amount,
                    'tax_tag_ids': [(6, 0, tax_tag.ids)],
                })
                cr = memo_lines.create({
                    'move_id': memo.id,
                    'account_id': account.id,
                    'name': f'{tax.name} (base memo)',
                    'partner_id': bill.partner_id.id,
                })
                cr.write({
                    'debit': amount if sign < 0 else 0.0,
                    'credit': amount if sign > 0 else 0.0,
                    'balance': -sign * amount,
                    'amount_currency': -sign * amount,
                    'tax_tag_ids': [(6, 0, base_tag.ids)],
                })
            if memo.state != 'posted':
                memo.action_post()

    def _secret_vat_repair_absorbed_bills(self):
        """One-shot migration of POSTED bills still in the pre-19.0.2
        presentation (product line = untaxed amount, separate absorbed VAT
        tax line) to the current one: merge the tax into the product line,
        drop the absorbed tax lines, (re)create the memo entry and refresh
        the stored VDS/TDS worksheet columns.

        Payables and their payment reconciliations are untouched (the tax
        line is on an expense/stock account, not the payable), so the bill
        + its payments stay consistent; only 103006 'VAT Input / Rebate'
        loses the tax debit, which is exactly the absorbed-cost intent.
        Idempotent: bills without absorbed tax lines are skipped.
        """
        for bill in self.filtered(
                lambda m: m.move_type in ('in_invoice', 'in_refund') and m.state == 'posted'):
            bill = bill.with_company(bill.company_id).sudo()
            absorbed_taxes = bill._secret_vat_absorbed_taxes()
            if not absorbed_taxes:
                continue
            if not bill.line_ids.filtered(lambda l: l.tax_line_id in absorbed_taxes):
                continue  # already migrated
            bill._secret_vat_absorb_tax_lines()
            bill._secret_vat_create_tax_memo()
            bill._compute_bd_wht_amounts()
            bill.message_post(body=_(
                "Migrated to the absorbed-VAT presentation: VAT merged into "
                "the product line and the tax-report memo entry ensured."))

    def _secret_vat_tax_absorbed_amount(self, tax, line):
        """(amount, account) the absorbed `tax` adds to one invoice line,
        computed from the tax configuration (rate x untaxed amount).
        Withholding taxes (TDS/VDS/AIT) are never absorbed."""
        if tax.bd_is_withholding or tax.amount_type != 'percent':
            return 0.0, self.env['account.account']
        stock_accounts = self._secret_vat_stock_accounts(line)
        if not stock_accounts:
            return 0.0, self.env['account.account']
        repartition = tax.invoice_repartition_line_ids.filtered(
            lambda rl: rl.repartition_type == 'tax' and rl.account_id in stock_accounts)
        if not repartition:
            return 0.0, self.env['account.account']
        return line.price_subtotal * tax.amount / 100, repartition[0].account_id

    # ------------------------------------------------------------------
    # Absorbed VAT -> automatic landed cost
    # ------------------------------------------------------------------
    def _secret_vat_get_lc_product(self):
        """Landed-cost product used to push absorbed tax into stock value.

        Must return the SAME product on every call: the landed-cost dedup
        matches on it, and a fresh product per call would silently defeat
        the dedup and duplicate landed costs.
        """
        product = self.env.ref('secret_vat_tax.product_absorbed_vat_lc', raise_if_not_found=False)
        if product:
            return product
        existing = self.env['product.product'].sudo().search(
            [('name', '=', 'Absorbed VAT (Auto Landed Cost)')], limit=1)
        if existing:
            return existing
        return self.env['product.product'].sudo().create({
            'name': 'Absorbed VAT (Auto Landed Cost)',
            'type': 'service',
            'landed_cost_ok': True,
            'sale_ok': False,
            'purchase_ok': False,
        })

    def _secret_vat_absorbed_tax_lines(self):
        """Tax lines of this bill whose tax is 'absorbed' into stock.

        A tax is absorbed when its invoice repartition account is one of the
        stock accounts (stock valuation / stock input) of a product on the
        bill — i.e. the configuration done for Purchase VAT 15%.

        :return: tuple (absorbed tax lines, stock account used)
        """
        stock_accounts = self.env['account.account']
        for line in self.invoice_line_ids.filtered('product_id'):
            accounts = line.product_id.product_tmpl_id.get_product_accounts()
            for key in ('stock_valuation', 'stock_input'):
                if accounts.get(key):
                    stock_accounts |= accounts[key]
        if not stock_accounts:
            return self.env['account.move.line'], stock_accounts
        absorbed = self.line_ids.filtered(
            lambda l: l.tax_line_id and not l.tax_line_id.bd_is_withholding
            and l.tax_line_id.invoice_repartition_line_ids.filtered(
                lambda rl: rl.repartition_type == 'tax' and rl.account_id in stock_accounts))
        return absorbed, stock_accounts

    def _secret_vat_invoice_line_absorbed(self, line):
        """(amount, account) of the absorbed taxes on a bill invoice line,
        computed from the tax configuration (rate x untaxed amount) rather
        than from the journal lines, so it is independent of how the tax
        lines are presented."""
        if not line.product_id:
            return 0.0, self.env['account.account']
        accounts = line.product_id.product_tmpl_id.get_product_accounts()
        stock_accounts = self.env['account.account']
        for key in ('stock_valuation', 'stock_input'):
            if accounts.get(key):
                stock_accounts |= accounts[key]
        if not stock_accounts:
            return 0.0, self.env['account.account']
        amount = 0.0
        account = self.env['account.account']
        for tax in line.tax_ids:
            if tax.bd_is_withholding or tax.amount_type != 'percent':
                continue
            repartition = tax.invoice_repartition_line_ids.filtered(
                lambda rl: rl.repartition_type == 'tax' and rl.account_id in stock_accounts)
            if repartition:
                amount += line.price_subtotal * tax.amount / 100
                account = repartition[0].account_id
        return amount, account

    def _secret_vat_picking_costs(self):
        """Group the absorbed amounts per receipt picking and product:
        {stock.picking: {product: (amount, stock account)}}."""
        self.ensure_one()
        # Product accounts and tax repartitions are company-dependent:
        # resolve everything in the bill's own company.
        bill = self.with_company(self.company_id)
        result = {}
        for line in bill.invoice_line_ids.filtered('purchase_line_id'):
            amount, account = bill._secret_vat_invoice_line_absorbed(line)
            if not amount:
                continue
            done_moves = line.purchase_line_id.move_ids.filtered(
                lambda m: m.state == 'done' and m.picking_id)
            qty_total = sum(done_moves.mapped('quantity'))
            if not qty_total:
                continue
            for move in done_moves:
                share = amount * (move.quantity / qty_total)
                product_costs = result.setdefault(move.picking_id, {})
                entry = product_costs.setdefault(
                    move.product_id, [0.0, self.env['account.account']])
                entry[0] += share
                entry[1] = account
        return result

    def _secret_vat_create_landed_costs(self):
        """Create and validate one landed cost per receipt picking so the
        absorbed tax is added to the inventory valuation (stock move value)
        without double-counting in the GL: the landed cost is booked
        Dr/Cr on the same Inventory Valuation account the tax used, so the
        account total stays exactly Base + Tax.

        IMPORTANT: The bill's price_subtotal on account.move.line is always
        computed as total_excluded_currency (WITHOUT tax), even after the
        absorb logic merges the VAT into amount_currency/balance.  This
        means `_get_value_from_bill()` returns only the base price, NOT
        Base + VAT.  The landed cost is therefore the ONLY way to get the
        VAT into the stock move value, and it must NOT be reversed.

        Usually a no-op: receipt validation normally already created the
        landed cost from the PO data; creation is deduplicated per picking.
        """
        for bill in self:
            for picking, product_costs in bill._secret_vat_picking_costs().items():
                picking._secret_vat_make_landed_cost_per_product(product_costs, bill=bill)

    def _secret_vat_repair_landed_costs(self):
        """Top up the absorbed-VAT landed cost of the receipts behind these
        bills (see stock.picking._secret_vat_topup_landed_cost)."""
        pickings = self.invoice_line_ids.purchase_line_id.move_ids.filtered(
            lambda m: m.state == 'done' and m.picking_id
            and m.picking_id.picking_type_id.code == 'incoming').picking_id
        for picking in pickings:
            picking._secret_vat_topup_landed_cost()


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def write(self, vals):
        if self.env.context.get(ABSORB_CTX):
            return super().write(vals)
        res = super(AccountMoveLine, self.with_context(**{ABSORB_CTX: True})).write(vals)
        moves = self.move_id.filtered(
            lambda m: m.move_type in ('in_invoice', 'in_refund') and m.state == 'draft')
        if moves:
            moves._secret_vat_absorb_tax_lines()
        return res
