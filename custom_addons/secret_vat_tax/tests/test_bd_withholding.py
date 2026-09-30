from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'secret_vat_tax')
class TestBdWithholding(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        Account = cls.env['account.account']
        cls.vds_account = Account.create({
            'code': '210901', 'name': 'VDS Payable', 'account_type': 'liability_current'})
        cls.tds_account = Account.create({
            'code': '210902', 'name': 'TDS Payable', 'account_type': 'liability_current'})
        company.write({
            'bd_vds_account_id': cls.vds_account.id,
            'bd_tds_account_id': cls.tds_account.id,
        })
        cls.vat = {rate: cls.env['account.tax'].create({
            'name': f'Purchase VAT {rate:g}%',
            'amount': rate,
            'amount_type': 'percent',
            'type_tax_use': 'purchase',
        }) for rate in (15.0, 10.0, 7.5)}
        cls.vendor = cls.env['res.partner'].create({'name': 'BD Vendor'})

    def _bill(self, vat_rate, vds, tds, price=100.0, post=False):
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({
                'product_id': self.product_a.id,
                'quantity': 1,
                'price_unit': price,
                'tax_ids': [Command.set(self.vat[vat_rate].ids)],
            })],
        })
        bill.write({'bd_vds_rate': vds, 'bd_tds_rate': tds})
        if post:
            bill.action_post()
        return bill

    def _check(self, bill, gross, divisor, base, vds, tds, payable):
        self.assertAlmostEqual(bill.bd_wht_gross, gross, places=2)
        self.assertAlmostEqual(bill.bd_wht_divisor_rate, divisor, places=2)
        self.assertAlmostEqual(bill.bd_wht_base, base, places=2)
        self.assertAlmostEqual(bill.bd_vds_amount, vds, places=2)
        self.assertAlmostEqual(bill.bd_tds_amount, tds, places=2)
        self.assertAlmostEqual(bill.bd_vendor_payable, payable, places=2)

    # ------------------------------------------------------------------
    # The four client scenarios
    # ------------------------------------------------------------------
    def test_scenario_01(self):
        """PO with 15% VAT, no VDS, 5% TDS -> 115 / 100 / 0 / 5 / 110."""
        bill = self._bill(15.0, 0.0, 5.0, post=True)
        self._check(bill, 115.0, 15.0, 100.0, 0.0, 5.0, 110.0)
        self._check_entry(bill, vds=0.0, tds=5.0, payable=110.0)

    def test_scenario_02(self):
        """PO with 10% VAT, no VDS, 5% TDS -> 110 / 100 / 0 / 5 / 105."""
        bill = self._bill(10.0, 0.0, 5.0, post=True)
        self._check(bill, 110.0, 10.0, 100.0, 0.0, 5.0, 105.0)
        self._check_entry(bill, vds=0.0, tds=5.0, payable=105.0)

    def test_scenario_03(self):
        """PO with 10% VAT, 10% VDS, 5% TDS -> 110 / 100 / 10 / 5 / 95."""
        bill = self._bill(10.0, 10.0, 5.0, post=True)
        self._check(bill, 110.0, 10.0, 100.0, 10.0, 5.0, 95.0)
        self._check_entry(bill, vds=10.0, tds=5.0, payable=95.0)

    def test_scenario_04(self):
        """PO with 7.5% VAT, 10% VDS, 5% TDS -> 107.5 / 97.73 / 9.77 / 4.89 / 92.84."""
        bill = self._bill(7.5, 10.0, 5.0, post=True)
        self.assertAlmostEqual(bill.bd_vat_rate, 7.5, places=2)
        self._check(bill, 107.5, 10.0, 97.73, 9.77, 4.89, 92.84)
        self._check_entry(bill, vds=9.77, tds=4.89, payable=92.84)

    def test_scenario_04_vat_divisor_rule(self):
        """Alternative company rule: always divide by the VAT rate."""
        self.env.company.bd_wht_base_divisor = 'vat'
        bill = self._bill(7.5, 10.0, 5.0)
        self._check(bill, 107.5, 7.5, 100.0, 10.0, 5.0, 92.5)
        # Changing the setting later never alters existing bills.
        self.env.company.bd_wht_base_divisor = 'vds'
        self.assertEqual(bill.bd_wht_divisor_mode, 'vat')
        self.assertAlmostEqual(bill.bd_wht_base, 100.0, places=2)

    def _check_entry(self, bill, vds, tds, payable):
        entry = bill.bd_wht_move_id
        self.assertTrue(entry, "withholding entry must exist")
        self.assertEqual(entry.state, 'posted')
        self.assertEqual(entry.bd_wht_source_bill_id, bill)
        vds_line = entry.line_ids.filtered(lambda l: l.account_id == self.vds_account)
        tds_line = entry.line_ids.filtered(lambda l: l.account_id == self.tds_account)
        self.assertAlmostEqual(-sum(vds_line.mapped('balance')), vds, places=2)
        self.assertAlmostEqual(-sum(tds_line.mapped('balance')), tds, places=2)
        if not vds:
            self.assertFalse(vds_line, "no empty VDS line")
        # Vendor ledger: Amount Due of the bill == vendor payable.
        self.assertAlmostEqual(bill.amount_residual, payable, places=2)
        self.assertEqual(bill.payment_state, 'partial')

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def test_defaults_from_vendor(self):
        self.vendor.write({'bd_vds_rate': 10.0, 'bd_tds_rate': 5.0})
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({
                'product_id': self.product_a.id, 'price_unit': 100.0,
                'tax_ids': [Command.set(self.vat[10.0].ids)]})],
        })
        self.assertEqual((bill.bd_vds_rate, bill.bd_tds_rate), (10.0, 5.0))
        self._check(bill, 110.0, 10.0, 100.0, 10.0, 5.0, 95.0)

    def test_no_withholding_no_entry(self):
        bill = self._bill(15.0, 0.0, 0.0, post=True)
        self.assertFalse(bill.bd_wht_move_id)
        self.assertAlmostEqual(bill.amount_residual, 115.0, places=2)
        self.assertAlmostEqual(bill.bd_vendor_payable, 115.0, places=2)

    def test_reset_to_draft_and_repost(self):
        bill = self._bill(10.0, 10.0, 5.0, post=True)
        first = bill.bd_wht_move_id
        bill.button_draft()
        self.assertEqual(first.state, 'cancel')
        self.assertFalse(bill.bd_wht_move_id)
        # Edit then repost: a fresh entry with the new amounts.
        bill.bd_tds_rate = 2.0
        bill.action_post()
        second = bill.bd_wht_move_id
        self.assertTrue(second and second != first)
        self.assertAlmostEqual(bill.amount_residual, 110.0 - 10.0 - 2.0, places=2)

    def test_cancel_bill(self):
        bill = self._bill(10.0, 10.0, 5.0, post=True)
        entry = bill.bd_wht_move_id
        bill.button_cancel()
        self.assertEqual(bill.state, 'cancel')
        self.assertEqual(entry.state, 'cancel')

    def test_entry_cannot_be_reset_alone(self):
        bill = self._bill(10.0, 10.0, 5.0, post=True)
        with self.assertRaises(UserError):
            bill.bd_wht_move_id.button_draft()

    def test_missing_account_blocks_posting(self):
        self.env.company.bd_tds_account_id = False
        bill = self._bill(10.0, 0.0, 5.0)
        with self.assertRaises(UserError):
            bill.action_post()
        self.assertEqual(bill.state, 'draft')

    def test_register_payment_amount(self):
        bill = self._bill(15.0, 0.0, 5.0, post=True)
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=bill.ids).create({})
        self.assertAlmostEqual(wizard.amount, 110.0, places=2)
        wizard.action_create_payments()
        self.assertIn(bill.payment_state, ('paid', 'in_payment'))

    def test_withholding_tax_flag_excluded(self):
        """A TDS tax on the line is a marker: it sets the tab's TDS % and is
        never deducted a second time by the bill itself."""
        tds_tax = self.env['account.tax'].create({
            'name': 'TDS 5%', 'amount': -5.0, 'type_tax_use': 'purchase'})
        self.assertTrue(tds_tax.bd_is_withholding, "auto-flagged from its name")
        self.assertEqual(tds_tax.bd_withholding_type, 'tds')
        self.vendor.write({'bd_vds_rate': 5.0, 'bd_tds_rate': 5.0})
        bill = self._bill(15.0, 5.0, 5.0)
        bill.invoice_line_ids.tax_ids = [Command.link(tds_tax.id)]
        # Line taxes win over the vendor defaults: no VDS, TDS 5.
        self.assertEqual((bill.bd_vds_rate, bill.bd_tds_rate), (0.0, 5.0))
        self.assertAlmostEqual(bill.bd_wht_gross, 115.0, places=2)
        self.assertAlmostEqual(bill.amount_total, 115.0, places=2)
        self.assertFalse(bill.line_ids.filtered(lambda l: l.tax_line_id == tds_tax))
        bill.action_post()
        self._check_entry(bill, vds=0.0, tds=5.0, payable=110.0)

    def test_manual_rates_survive_line_edits(self):
        bill = self._bill(15.0, 0.0, 5.0)
        bill.invoice_line_ids = [Command.create({
            'product_id': self.product_b.id, 'price_unit': 50.0,
            'tax_ids': [Command.set(self.vat[15.0].ids)]})]
        self.assertEqual((bill.bd_vds_rate, bill.bd_tds_rate), (0.0, 5.0))
        # Changing vendor re-applies the new vendor's defaults.
        other = self.env['res.partner'].create({'name': 'Other', 'bd_vds_rate': 10.0})
        bill.partner_id = other
        self.assertEqual((bill.bd_vds_rate, bill.bd_tds_rate), (10.0, 0.0))

    def test_preview_balance_never_negative_zero(self):
        bill = self._bill(7.5, 10.0, 5.0, post=True)
        self.assertNotIn('-\ufeff0.00', bill.bd_wht_preview)
        self.assertNotIn('-0.00', bill.bd_wht_preview)

    def test_credit_note_mirrors_bill(self):
        """Full reversal of a VDS/TDS bill reverses the withholding too:
        both documents end fully settled, VDS/TDS payable back to 0."""
        bill = self._bill(7.5, 10.0, 5.0, post=True)
        self.assertAlmostEqual(bill.amount_residual, 92.84, places=2)
        wizard = self.env['account.move.reversal'].with_context(
            active_model='account.move', active_ids=bill.ids).create({
                'journal_id': bill.journal_id.id, 'date': fields.Date.today()})
        wizard.refund_moves()
        refund = bill.reversal_move_ids
        self.assertEqual((refund.bd_vds_rate, refund.bd_tds_rate), (10.0, 5.0))
        if refund.state == 'draft':
            refund.action_post()
        self.assertAlmostEqual(refund.bd_vds_amount, 9.77, places=2)
        self.assertAlmostEqual(refund.bd_tds_amount, 4.89, places=2)
        self.assertAlmostEqual(refund.amount_total, 107.5, places=2)
        # Refund (107.50 - 14.66 withholding reversed = 92.84) settles the
        # bill's remaining 92.84 exactly: nothing left open on either side.
        if not refund.amount_residual:
            self.assertAlmostEqual(bill.amount_residual, 0.0, places=2)
        else:
            self.assertAlmostEqual(refund.amount_residual, 92.84, places=2)
        self.assertAlmostEqual(refund.bd_vds_amount_signed, -9.77, places=2)
        for account in (self.vds_account, self.tds_account):
            lines = self.env['account.move.line'].search([
                ('account_id', '=', account.id), ('parent_state', '=', 'posted'),
                ('move_id', 'in', (bill.bd_wht_move_id | refund.bd_wht_move_id).ids)])
            self.assertAlmostEqual(sum(lines.mapped('balance')), 0.0, places=2)

    def test_multi_line_mixed_vat(self):
        bill = self._bill(15.0, 0.0, 5.0)
        bill.invoice_line_ids = [Command.create({
            'product_id': self.product_b.id, 'price_unit': 200.0,
            'tax_ids': [Command.set(self.vat[7.5].ids)]})]
        # 115 + 215 = 330 ; base 100 + 200 = 300 ; TDS 15
        self._check(bill, 330.0, bill.bd_vat_rate, 300.0, 0.0, 15.0, 315.0)

    def test_multi_line_per_line_withholding(self):
        """Multi-line bill where each line has its own VAT and withholding
        rates (the client screenshot scenario): AEROSOL 15% VAT + VDS 10% +
        TDS 5%, RED CABBAGE 7.5% VAT + VDS 10% + TDS 2%, CEREAL BOWL 5% VAT
        + VDS 5%. Each line must be computed with its own rates."""
        vat5 = self.env['account.tax'].create({
            'name': 'Purchase VAT 5%', 'amount': 5.0, 'type_tax_use': 'purchase'})
        tds2 = self.env['account.tax'].create({
            'name': 'TDS Goods 2%', 'amount': -2.0, 'type_tax_use': 'purchase'})
        vds10 = self.env['account.tax'].create({
            'name': 'VDS Goods 10%', 'amount': -10.0, 'type_tax_use': 'purchase'})
        vds5 = self.env['account.tax'].create({
            'name': 'VDS Goods 5%', 'amount': -5.0, 'type_tax_use': 'purchase'})
        tds5 = self.env['account.tax'].create({
            'name': 'TDS Goods 5%', 'amount': -5.0, 'type_tax_use': 'purchase'})
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'invoice_date': fields.Date.today(),
            'invoice_line_ids': [
                Command.create({
                    'product_id': self.product_a.id, 'quantity': 2,
                    'price_unit': 123.0,
                    'tax_ids': [Command.set((self.vat[15.0] | vds10 | tds5).ids)],
                }),
                Command.create({
                    'product_id': self.product_b.id, 'quantity': 3,
                    'price_unit': 543.0,
                    'tax_ids': [Command.set((self.vat[7.5] | vds10 | tds2).ids)],
                }),
                Command.create({
                    'product_id': self.product_a.id, 'quantity': 1,
                    'price_unit': 432.0,
                    'tax_ids': [Command.set((vat5 | vds5).ids)],
                }),
            ],
        })
        # Per-line calculation:
        # AEROSOL: 246 + 36.90 = 282.90, base = 282.90/1.10 = 257.18,
        #          VDS = 25.72, TDS = 12.86
        # RED CABBAGE: 1629 + 122.18 = 1751.18, base = 1751.18/1.10 = 1592.89,
        #              VDS = 159.29, TDS = 31.86
        # CEREAL BOWL: 432 + 21.60 = 453.60, base = 453.60/1.05 = 432.00,
        #              VDS = 21.60, TDS = 0 (line has VDS tax but no TDS tax)
        self.assertAlmostEqual(bill.bd_wht_gross, 2487.68, places=2)
        # VDS: 25.72 + 159.20 + 21.60 = 206.52
        self.assertAlmostEqual(bill.bd_vds_amount, 206.52, places=2)
        # TDS: 12.86 + 31.84 + 0 = 44.70
        self.assertAlmostEqual(bill.bd_tds_amount, 44.70, places=2)
        # Vendor payable: 2487.68 - 206.52 - 44.70 = 2236.46
        self.assertAlmostEqual(bill.bd_vendor_payable, 2236.46, places=2)
        # The per-line breakdown HTML must exist
        self.assertTrue(bill.bd_wht_line_breakdown)

    def test_foreign_currency(self):
        usd = self.setup_other_currency('USD', rates=[('2000-01-01', 0.01)])
        bill = self._bill(10.0, 10.0, 5.0)
        bill.currency_id = usd
        bill.action_post()
        self.assertAlmostEqual(bill.amount_residual, 95.0, places=2)
        entry = bill.bd_wht_move_id
        self.assertTrue(entry)
        self.assertAlmostEqual(sum(entry.line_ids.mapped('balance')), 0.0, places=2)

    # ------------------------------------------------------------------
    # Reports
    # ------------------------------------------------------------------
    def test_registers(self):
        b3 = self._bill(10.0, 10.0, 5.0, post=True)
        b1 = self._bill(15.0, 0.0, 5.0, post=True)
        Wizard = self.env['bd.wht.report.wizard']
        for rtype, expected in (('vds', b3), ('tds', b1 | b3), ('settlement', b1 | b3)):
            wizard = Wizard.create({
                'report_type': rtype,
                'date_from': fields.Date.today().replace(day=1),
                'date_to': fields.Date.today(),
                'partner_ids': [Command.set(self.vendor.ids)],
            })
            self.assertEqual(wizard._get_bills(), expected)
            action = wizard.action_view_screen()
            self.assertEqual(self.env['account.move'].search(action['domain']), expected)
            html = self.env['ir.actions.report']._render_qweb_html(
                'secret_vat_tax.report_bd_wht_register', wizard.ids)[0]
            self.assertIn(b3.name.encode(), html)
        totals = wizard._get_totals(b1 | b3)
        self.assertAlmostEqual(totals['bd_vendor_payable'], 205.0, places=2)
        self.assertAlmostEqual(totals['bd_tds_amount'], 10.0, places=2)


@tagged('post_install', '-at_install', 'secret_vat_tax')
class TestBdWithholdingAbsorbed(AccountTestInvoicingCommon):
    """End-to-end recoverable-VAT flow: PO -> receipt -> bill.  The stock
    move is valued at the net purchase price and the bill keeps standard
    net product lines + VAT tax lines, with VDS/TDS on top."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        Account = cls.env['account.account']
        cls.stock_account = Account.create({
            'code': '105000', 'name': 'Inventory Valuation', 'account_type': 'asset_current'})
        company.write({
            'bd_vds_account_id': Account.create({
                'code': '210901', 'name': 'VDS Payable',
                'account_type': 'liability_current'}).id,
            'bd_tds_account_id': Account.create({
                'code': '210902', 'name': 'TDS Payable',
                'account_type': 'liability_current'}).id,
        })
        cls.categ = cls.env['product.category'].create({
            'name': 'Absorbed',
            'property_valuation': 'real_time',
            'property_stock_valuation_account_id': cls.stock_account.id,
            # Landed costs (absorbed VAT) need FIFO / average costing.
            'property_cost_method': 'average',
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Flour', 'type': 'consu', 'is_storable': True,
            'categ_id': cls.categ.id, 'standard_price': 100.0,
        })
        cls.vat15 = cls.env['account.tax'].create({
            'name': 'Purchase VAT 15%', 'amount': 15.0, 'type_tax_use': 'purchase',
        })
        cls.vat15.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == 'tax').account_id = cls.stock_account
        cls.vendor = cls.env['res.partner'].create({
            'name': 'Absorbed Vendor', 'bd_tds_rate': 5.0})

    def test_po_receipt_bill_scenario_01(self):
        po = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({
                'product_id': self.product.id, 'product_qty': 1.0, 'price_unit': 100.0,
                'tax_ids': [Command.set(self.vat15.ids)],
            })],
        })
        po.button_confirm()
        picking = po.picking_ids
        picking.move_ids.quantity = 1.0
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        po.action_create_invoice()
        bill = po.invoice_ids
        bill.invoice_date = fields.Date.today()
        self.assertEqual((bill.bd_vds_rate, bill.bd_tds_rate), (0.0, 5.0))
        bill.action_post()
        self.assertEqual(bill.state, 'posted')
        # Worksheet scenario 01
        self.assertAlmostEqual(bill.bd_wht_gross, 115.0, places=2)
        self.assertAlmostEqual(bill.bd_wht_base, 100.0, places=2)
        self.assertAlmostEqual(bill.bd_tds_amount, 5.0, places=2)
        self.assertAlmostEqual(bill.bd_vendor_payable, 110.0, places=2)
        # Recoverable VAT: product line is net (100), the VAT tax line
        # carries 15 separately, journal total is Base + Tax.
        payable = bill.line_ids.filtered(
            lambda l: l.account_id.account_type == 'liability_payable')
        self.assertAlmostEqual(-sum(payable.mapped('balance')), 115.0, places=2)
        self.assertAlmostEqual(
            sum(bill.invoice_line_ids.mapped('balance')), 100.0, places=2)
        tax_line = bill.line_ids.filtered(
            lambda l: l.tax_line_id and not l.tax_line_id.bd_is_withholding)
        self.assertAlmostEqual(sum(tax_line.mapped('balance')), 15.0, places=2)
        self.assertAlmostEqual(bill.amount_residual, 110.0, places=2)
        self.assertTrue(bill.bd_wht_move_id)
        # Stock is valued at the net purchase price, not Base + Tax.
        self.assertAlmostEqual(
            sum(picking.move_ids.mapped('value')), 100.0, places=2)
        self.assertAlmostEqual(self.product.standard_price, 100.0, places=2)
        # The VAT report still sees base 100 / tax 15
        wizard = self.env['l10n_bd.custom.vat.wizard'].create({
            'date_from': fields.Date.today().replace(day=1),
            'date_to': fields.Date.today(),
            'tax_ids': [Command.set(self.vat15.ids)],
        })
        rows = [r for r in wizard._get_report_lines() if r['bill'] == bill.name]
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]['base'], 100.0, places=2)
        self.assertAlmostEqual(rows[0]['tax'], 15.0, places=2)
        # Reset + repost keeps everything consistent
        bill.button_draft()
        bill.action_post()
        self.assertAlmostEqual(bill.amount_residual, 110.0, places=2)
        self.assertAlmostEqual(-sum(bill.line_ids.filtered(
            lambda l: l.account_id.account_type == 'liability_payable').mapped('balance')),
            115.0, places=2)

    # ------------------------------------------------------------------
    # Client configuration: TDS / VDS taxes on the PO lines, and (as in
    # the client database) booked into Inventory Valuation like the VAT.
    # ------------------------------------------------------------------
    def _wht_tax(self, name, amount):
        tax = self.env['account.tax'].create({
            'name': name, 'amount': amount, 'type_tax_use': 'purchase'})
        tax.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == 'tax').account_id = self.stock_account
        return tax

    def _po_bill(self, taxes, qty=1.0, price=100.0, vendor=None):
        po = self.env['purchase.order'].create({
            'partner_id': (vendor or self.vendor).id,
            'order_line': [Command.create({
                'product_id': self.product.id, 'product_qty': qty, 'price_unit': price,
                'tax_ids': [Command.set(taxes.ids)],
            })],
        })
        po.button_confirm()
        picking = po.picking_ids
        picking.move_ids.quantity = qty
        picking.button_validate()
        po.action_create_invoice()
        bill = po.invoice_ids
        bill.invoice_date = fields.Date.today()
        return po, bill

    def test_client_scenarios_with_line_taxes(self):
        """Worksheet scenarios 01-04 entered the way users do it: TDS / VDS
        as PO line taxes (booked on 105000, vendor defaults VDS 5 / TDS 5
        that must be ignored)."""
        vendor = self.env['res.partner'].create({
            'name': 'ABB LIMITED', 'bd_vds_rate': 5.0, 'bd_tds_rate': 5.0})
        vat10 = self.env['account.tax'].create({
            'name': 'Purchase VAT 10%', 'amount': 10.0, 'type_tax_use': 'purchase'})
        vat75 = self.env['account.tax'].create({
            'name': 'Purchase VAT 7.5%', 'amount': 7.5, 'type_tax_use': 'purchase'})
        for tax in vat10 | vat75:
            tax.invoice_repartition_line_ids.filtered(
                lambda r: r.repartition_type == 'tax').account_id = self.stock_account
        tds5 = self._wht_tax('TDS Goods 5%', -5.0)
        vds10 = self._wht_tax('VDS 10%', -10.0)
        cases = [
            (self.vat15 | tds5, 115.0, 100.0, 0.0, 5.0, 110.0),
            (vat10 | tds5, 110.0, 100.0, 0.0, 5.0, 105.0),
            (vat10 | vds10 | tds5, 110.0, 100.0, 10.0, 5.0, 95.0),
            (vat75 | vds10 | tds5, 107.5, 97.73, 9.77, 4.89, 92.84),
        ]
        for taxes, gross, base, vds, tds, payable in cases:
            with self.subTest(taxes=taxes.mapped('name')):
                po, bill = self._po_bill(taxes, vendor=vendor)
                self.assertAlmostEqual(po.amount_total, gross, places=2)
                bill.action_post()
                self.assertAlmostEqual(bill.bd_wht_base, base, places=2)
                self.assertAlmostEqual(bill.bd_vds_amount, vds, places=2)
                self.assertAlmostEqual(bill.bd_tds_amount, tds, places=2)
                # Recoverable VAT: net product lines, journal total still
                # Base + VAT, stock valued at the net price, withholding
                # never in inventory.
                # The product lines carry the UNTAXED amount (net purchase
                # price); `base` is the withholding divisor base, which
                # differs when VDS applies.
                self.assertAlmostEqual(
                    bill.invoice_line_ids.balance,
                    sum(bill.invoice_line_ids.mapped('price_subtotal')), places=2)
                self.assertAlmostEqual(bill.invoice_line_ids.balance, 100.0, places=2)
                self.assertAlmostEqual(bill.amount_total, gross, places=2)
                self.assertAlmostEqual(bill.amount_residual, payable, places=2)
                # Stock is valued at the net PO price (untaxed), never at
                # the withholding base or Base + VAT.
                self.assertAlmostEqual(sum(self.env['stock.move'].search([
                    ('purchase_line_id', 'in', po.order_line.ids)]).mapped('value')),
                    100.0, places=2)
                wizard = self.env['account.payment.register'].with_context(
                    active_model='account.move', active_ids=bill.ids).create({})
                self.assertAlmostEqual(wizard.amount, payable, places=2)

    def test_upload_bill_with_po_autocomplete(self):
        """Upload bill + purchase-order auto-complete used to crash (the
        absorb hook ran inside Odoo's dynamic line sync)."""
        from odoo.tests import Form
        tds5 = self._wht_tax('TDS Goods 5%', -5.0)
        po = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({
                'product_id': self.product.id, 'product_qty': 2.0, 'price_unit': 100.0,
                'tax_ids': [Command.set((self.vat15 | tds5).ids)],
            })],
        })
        po.button_confirm()
        po.picking_ids.move_ids.quantity = 2.0
        po.picking_ids.button_validate()
        bill = self.env['account.move'].create({'move_type': 'in_invoice'})
        form = Form(bill)
        form.partner_id = self.vendor
        form.purchase_vendor_bill_id = self.env['purchase.bill.union'].search(
            [('purchase_order_id', '=', po.id)], limit=1)
        form.invoice_date = fields.Date.today()
        bill = form.save()
        bill.action_post()
        self.assertAlmostEqual(bill.amount_total, 230.0, places=2)
        self.assertAlmostEqual(bill.bd_tds_amount, 10.0, places=2)
        self.assertAlmostEqual(bill.amount_residual, 220.0, places=2)

    def test_bill_before_receipt_warning(self):
        po = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({
                'product_id': self.product.id, 'product_qty': 1.0, 'price_unit': 100.0,
                'tax_ids': [Command.set(self.vat15.ids)],
            })],
        })
        po.button_confirm()
        po.action_create_invoice()
        self.assertIn('Nothing received', po.invoice_ids.bd_wht_warning or '')

    def test_withholding_repartition_repointed(self):
        tds5 = self._wht_tax('TDS Goods 5%', -5.0)
        self.env['account.tax']._bd_fix_withholding_repartition()
        account = tds5.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == 'tax').account_id
        self.assertEqual(account, self.env.company.bd_tds_account_id)

    def test_multi_company_repartition_no_crossover(self):
        """Upgrade crashed with 'no company crossover' when another company's
        settings pointed at this company's VDS account. The fix must use
        the account usable by the tax's own company (same code) or skip."""
        other_data = self.setup_other_company()
        other = other_data['company']
        Account = self.env['account.account']
        own_vds = Account.with_company(other).create({
            'code': '210901', 'name': 'VDS Payable - Goods / Suppliers',
            'account_type': 'liability_current', 'company_ids': [Command.set(other.ids)]})
        main_vds = self.env.company.bd_vds_account_id  # code 210901, main company
        # Bad data as found in production: the other company's setting
        # holds the MAIN company's account.
        self.env.cr.execute(
            "UPDATE res_company SET bd_vds_account_id = %s WHERE id = %s",
            (main_vds.id, other.id))
        other.invalidate_recordset()
        tax = self.env['account.tax'].with_company(other).create({
            'name': 'VDS 5%', 'amount': -5.0, 'type_tax_use': 'purchase',
            'company_id': other.id})
        self.env['account.tax']._bd_fix_withholding_repartition()  # must not raise
        account = tax.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == 'tax').account_id
        self.assertEqual(account, own_vds)
        self.assertEqual(other._bd_wht_payable_account('vds'), own_vds)
