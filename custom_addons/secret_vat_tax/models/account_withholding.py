"""VDS / TDS withholding at bill settlement (Bangladesh).

Client worksheet (scenarios 01-04):

    PO Value     = Price + VAT                          (e.g. 100 + 15 = 115)
    Base Value   = PO Value / (100 + rate) x 100
                   rate = VDS %  when VDS applies        (scenario 03/04)
                        = VAT %  when there is no VDS    (scenario 01/02)
    VDS          = Base Value x VDS %
    TDS          = Base Value x TDS %
    Vendor payable = PO Value - VDS - TDS

    Accounting at bill settle:
        Dr Payable/Clearing GR/IR   PO Value
        Cr VDS payable              VDS
        Cr TDS payable              TDS
        Cr Vendor ledger            Vendor payable

Implementation: the vendor bill itself is left untouched (the absorbed-VAT
logic of this module owns its lines). When the bill is posted, a linked
'VDS/TDS Withholding' journal entry is posted and reconciled with the bill:

        Dr Vendor ledger   VDS + TDS
        Cr VDS payable     VDS
        Cr TDS payable     TDS

Bill + withholding entry = exactly the worksheet's 'Accounting at Bill
settle', and the bill's Amount Due becomes the Vendor payable, so Register
Payment proposes the right amount.

Withholding taxes on the lines (e.g. 'TDS Goods 5%', 'VDS 10%') are the
natural way users flag a settlement on the PO. They are treated as MARKERS:

* they set the tab's VDS % / TDS % (taking precedence over the vendor
  defaults, which only apply when no line carries a withholding tax);
* they are removed from the tax computation of vendor bills and purchase
  orders, so they never reduce the PO Value, the inventory cost or the
  bill's payable — the VDS/TDS entry is the single place where
  withholding is booked (no double deduction).
"""
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_amount

from .res_config import DIVISOR_MODES

# Vendor bills and vendor credit notes. A credit note mirrors the
# settlement of the bill it reverses: same rates, withholding entry in the
# opposite direction (Dr VDS / Dr TDS payable, Cr Vendor).
WHT_MOVE_TYPES = ('in_invoice', 'in_refund')


class AccountMove(models.Model):
    _inherit = 'account.move'

    # ------------------------------------------------------------------
    # Fields
    # ------------------------------------------------------------------
    bd_wht_applicable = fields.Boolean(compute='_compute_bd_wht_applicable')
    bd_vds_rate = fields.Float(
        string='VDS %', digits=(16, 2), aggregator=None,
        compute='_compute_bd_wht_rates', store=True, readonly=False, precompute=True,
        tracking=True,
        help="VAT Deducted at Source. Proposed from the vendor; 0 = no VDS.")
    bd_tds_rate = fields.Float(
        string='TDS %', digits=(16, 2), aggregator=None,
        compute='_compute_bd_wht_rates', store=True, readonly=False, precompute=True,
        tracking=True,
        help="Tax Deducted at Source. Proposed from the vendor; 0 = no TDS.")
    bd_wht_rates_origin = fields.Char(
        compute='_compute_bd_wht_rates', store=True, readonly=True, precompute=True,
        copy=False,
        help="Technical: where the current rates were taken from ('lines', "
             "'source', 'vendor:<id>'). Vendor defaults are re-applied only when "
             "the vendor changes, so manual rates survive edits of the lines.")
    bd_wht_divisor_mode = fields.Selection(
        DIVISOR_MODES, string='Base Rule',
        compute='_compute_bd_wht_divisor_mode', store=True, readonly=False, precompute=True,
        help="Frozen on the bill from the company setting, so changing the "
             "setting later never alters already-posted bills.")
    bd_wht_gross = fields.Monetary(
        string='PO Value', compute='_compute_bd_wht_amounts', store=True,
        currency_field='currency_id',
        help="Untaxed amount + VAT of the bill lines (withholding taxes excluded).")
    bd_vat_rate = fields.Float(
        string='VAT %', digits=(16, 2), aggregator=None,
        compute='_compute_bd_wht_amounts', store=True,
        help="Effective VAT rate of the bill (VAT / untaxed amount).")
    bd_wht_divisor_rate = fields.Float(
        string='Base Divisor %', digits=(16, 2), aggregator=None,
        compute='_compute_bd_wht_amounts', store=True,
        help="Rate used in Base Value = PO Value / (100 + rate) x 100.")
    bd_wht_base = fields.Monetary(
        string='Base Value', compute='_compute_bd_wht_amounts', store=True,
        currency_field='currency_id')
    bd_vds_amount = fields.Monetary(
        string='VDS Amount', compute='_compute_bd_wht_amounts', store=True,
        currency_field='currency_id')
    bd_tds_amount = fields.Monetary(
        string='TDS Amount', compute='_compute_bd_wht_amounts', store=True,
        currency_field='currency_id')
    bd_vendor_payable = fields.Monetary(
        string='Vendor Payable', compute='_compute_bd_wht_amounts', store=True,
        currency_field='currency_id')
    # Signed copies for the registers / pivot: credit notes count negative
    # so VDS / TDS totals net out returns.
    bd_wht_gross_signed = fields.Monetary(
        string='PO Value (signed)', compute='_compute_bd_wht_signed', store=True,
        currency_field='currency_id')
    bd_wht_base_signed = fields.Monetary(
        string='Base Value (signed)', compute='_compute_bd_wht_signed', store=True,
        currency_field='currency_id')
    bd_vds_amount_signed = fields.Monetary(
        string='VDS (signed)', compute='_compute_bd_wht_signed', store=True,
        currency_field='currency_id')
    bd_tds_amount_signed = fields.Monetary(
        string='TDS (signed)', compute='_compute_bd_wht_signed', store=True,
        currency_field='currency_id')
    bd_vendor_payable_signed = fields.Monetary(
        string='Vendor Payable (signed)', compute='_compute_bd_wht_signed', store=True,
        currency_field='currency_id')
    bd_wht_move_id = fields.Many2one(
        'account.move', string='Withholding Entry', readonly=True, copy=False,
        index='btree_not_null')
    bd_wht_source_bill_id = fields.Many2one(
        'account.move', string='Withheld Bill', readonly=True, copy=False,
        index='btree_not_null')
    bd_wht_markers_only = fields.Boolean(
        string='Withholding taxes as markers', copy=False, readonly=True,
        help="Technical: set when the bill is posted by version 19.0.2.1+. Its line "
             "withholding taxes (TDS/VDS) are then excluded from the bill's own tax "
             "computation (booked by the VDS/TDS entry instead). Bills posted by "
             "older versions keep the standard computation so their Amount Due stays "
             "consistent with their journal items until they are repaired.")
    bd_wht_scenario = fields.Char(
        string='Scenario', compute='_compute_bd_wht_display')
    bd_wht_preview = fields.Html(
        string='Settlement Preview', compute='_compute_bd_wht_display', sanitize=False)
    bd_wht_warning = fields.Char(compute='_compute_bd_wht_display')
    bd_wht_rate_source = fields.Char(
        string='Rates from', compute='_compute_bd_wht_display',
        help="Where the VDS / TDS rates come from: the withholding taxes on "
             "the bill lines, or the vendor's default rates.")
    # Display values reflecting what the bill ACTUALLY withholds: for
    # posted bills the raw rates/amounts are frozen at posting, so the tab
    # would show 0 even though the bill (or its withholding entry) settled
    # with VDS/TDS. These read the effective amounts instead.
    bd_vds_rate_shown = fields.Float(
        string='VDS % (settled)', digits=(16, 2), aggregator=None,
        compute='_compute_bd_wht_shown')
    bd_tds_rate_shown = fields.Float(
        string='TDS % (settled)', digits=(16, 2), aggregator=None,
        compute='_compute_bd_wht_shown')
    bd_vds_amount_shown = fields.Monetary(
        string='VDS Amount (settled)', currency_field='currency_id',
        compute='_compute_bd_wht_shown')
    bd_tds_amount_shown = fields.Monetary(
        string='TDS Amount (settled)', currency_field='currency_id',
        compute='_compute_bd_wht_shown')
    bd_vendor_payable_shown = fields.Monetary(
        string='Vendor Payable (settled)', currency_field='currency_id',
        compute='_compute_bd_wht_shown')
    bd_wht_line_breakdown = fields.Html(
        string='Per-Line Breakdown', compute='_compute_bd_wht_display', sanitize=False,
        help="Per-line VDS/TDS calculation: each line uses its own VAT rate and "
             "withholding rates.")

    @api.model_create_multi
    def create(self, vals_list):
        # Rates given explicitly (form save, imports, code) must be kept.
        # Creating a bill syncs its journal lines afterwards, which would
        # recompute the rates once the creation is over; re-assert the given
        # rates and mark them as matching the current line taxes.
        explicit = [
            {k: vals[k] for k in ('bd_vds_rate', 'bd_tds_rate') if k in vals}
            for vals in vals_list
        ]
        moves = super().create(vals_list)
        for move, given in zip(moves, explicit):
            if not given or move.move_type not in WHT_MOVE_TYPES or move.state != 'draft':
                continue
            if move._bd_wht_source_document():
                continue
            found, rates, _mixed = move._bd_wht_line_rates()
            pid = move.partner_id.commercial_partner_id.id or 0
            wanted = {
                'bd_vds_rate': given.get('bd_vds_rate', move.bd_vds_rate),
                'bd_tds_rate': given.get('bd_tds_rate', move.bd_tds_rate),
                'bd_wht_rates_origin': (self._bd_wht_lines_signature(rates) if found
                                        else f"manual:{pid}"),
            }
            if any(move[k] != v for k, v in wanted.items()):
                move.write(wanted)
        return moves

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.depends('move_type')
    def _compute_bd_wht_applicable(self):
        for move in self:
            move.bd_wht_applicable = move.move_type in WHT_MOVE_TYPES

    @api.depends('partner_id', 'move_type', 'invoice_line_ids.tax_ids', 'reversed_entry_id')
    def _compute_bd_wht_rates(self):
        for move in self:
            if move.move_type not in WHT_MOVE_TYPES:
                move.bd_vds_rate = 0.0
                move.bd_tds_rate = 0.0
                move.bd_wht_rates_origin = False
                continue
            if move.state != 'draft':
                # Posted/cancelled: never change what was settled.
                move.bd_vds_rate = move.bd_vds_rate
                move.bd_tds_rate = move.bd_tds_rate
                move.bd_wht_rates_origin = move.bd_wht_rates_origin
                continue
            source = move._bd_wht_source_document()
            found, rates, _mixed = move._bd_wht_line_rates()
            pid = move.partner_id.commercial_partner_id.id or 0
            vendor_key = f"vendor:{pid}"
            if source:
                (vds, tds), origin = (source.bd_vds_rate, source.bd_tds_rate), 'source'
            elif found:
                signature = move._bd_wht_lines_signature(rates)
                if move.bd_wht_rates_origin == signature:
                    # Line taxes unchanged since they were applied: keep the
                    # current (possibly manually edited) rates.
                    (vds, tds) = (move.bd_vds_rate, move.bd_tds_rate)
                else:
                    # The lines' withholding taxes are the complete
                    # settlement spec (client worksheet: scenario 03/04
                    # carry both VDS and TDS on the line). Vendor defaults
                    # only apply when the lines carry none at all.
                    (vds, tds) = rates
                origin = signature
            elif move.bd_wht_rates_origin in (vendor_key, f"manual:{pid}"):
                # Same vendor, still no withholding tax on the lines: keep
                # the current (possibly manually edited) rates.
                (vds, tds), origin = (move.bd_vds_rate, move.bd_tds_rate), vendor_key
            else:
                partner = move.partner_id.commercial_partner_id
                (vds, tds), origin = (partner.bd_vds_rate, partner.bd_tds_rate), vendor_key
            move.bd_vds_rate = vds
            move.bd_tds_rate = tds
            move.bd_wht_rates_origin = origin

    def _bd_wht_line_rates(self):
        """Withholding rates carried by the bill lines' taxes.

        :return: (found, (vds %, tds %), mixed) — `found` when at least one
            product line carries a withholding tax; the rates of the
            largest line; `mixed` when lines disagree (the tab applies one
            rate to the whole bill).
        """
        self.ensure_one()
        lines = self.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        found = False
        best, best_amount = (0.0, 0.0), -1.0
        seen = set()
        for line in lines:
            rates = line.tax_ids._bd_withholding_rates()
            seen.add(rates)
            if rates == (0.0, 0.0) and not line.tax_ids.flatten_taxes_hierarchy().filtered(
                    'bd_is_withholding'):
                continue
            found = True
            if abs(line.price_subtotal) > best_amount:
                best, best_amount = rates, abs(line.price_subtotal)
        return found, best, found and len(seen) > 1

    @api.model
    def _bd_wht_lines_signature(self, rates):
        return f"lines:{rates[0]:g}|{rates[1]:g}"

    def _bd_wht_source_document(self):
        """The vendor bill a credit note reverses, when that bill was
        settled by this module (rates to mirror); empty otherwise."""
        self.ensure_one()
        source = self.reversed_entry_id
        if (self.move_type == 'in_refund' and source.move_type == 'in_invoice'
                and (source.bd_vds_rate or source.bd_tds_rate)):
            return source
        return self.browse()

    def _bd_wht_direction(self):
        """+1 for a bill (withholding reduces what we owe), -1 for a
        credit note (withholding reduces what the vendor owes back)."""
        self.ensure_one()
        return -1.0 if self.move_type == 'in_refund' else 1.0

    def _bd_wht_default_rates(self):
        """(vds %, tds %) proposed on a draft bill: the withholding taxes
        of its lines when there are any (what was agreed on the PO),
        otherwise the vendor's default rates."""
        self.ensure_one()
        source = self._bd_wht_source_document()
        if source:
            # Credit note of a bill: reverse exactly what the bill withheld.
            return source.bd_vds_rate, source.bd_tds_rate
        found, rates, _mixed = self._bd_wht_line_rates()
        if found:
            return rates
        partner = self.partner_id.commercial_partner_id
        return partner.bd_vds_rate, partner.bd_tds_rate

    def _prepare_product_base_line_for_taxes_computation(self, product_line):
        """Vendor bills: withholding taxes (TDS/VDS/AIT) are settlement
        markers, not taxes of the bill. Removing them here keeps them out
        of the generated tax lines, the totals widget, the payable and the
        Amount Due — the VDS/TDS entry books them instead."""
        base_line = super()._prepare_product_base_line_for_taxes_computation(product_line)
        if (self.move_type in WHT_MOVE_TYPES and base_line.get('tax_ids')
                and (self.state == 'draft' or self.bd_wht_markers_only)):
            base_line['tax_ids'] = base_line['tax_ids']._bd_without_withholding()
        return base_line

    @api.depends('company_id', 'reversed_entry_id')
    def _compute_bd_wht_divisor_mode(self):
        for move in self:
            if move.state == 'draft' or not move.bd_wht_divisor_mode:
                source = move._bd_wht_source_document() if move.move_type else move.browse()
                move.bd_wht_divisor_mode = (
                    source.bd_wht_divisor_mode or move.company_id.bd_wht_base_divisor or 'vds')
            else:
                move.bd_wht_divisor_mode = move.bd_wht_divisor_mode

    @api.depends(
        'move_type', 'currency_id', 'bd_vds_rate', 'bd_tds_rate', 'bd_wht_divisor_mode',
        'invoice_line_ids.display_type', 'invoice_line_ids.price_subtotal',
        'invoice_line_ids.tax_ids')
    def _compute_bd_wht_amounts(self):
        for move in self:
            move.update(move._bd_wht_compute_values())

    @api.depends('move_type', 'bd_wht_gross', 'bd_wht_base', 'bd_vds_amount',
                 'bd_tds_amount', 'bd_vendor_payable')
    def _compute_bd_wht_signed(self):
        for move in self:
            sign = -1.0 if move.move_type == 'in_refund' else 1.0
            move.bd_wht_gross_signed = sign * move.bd_wht_gross
            move.bd_wht_base_signed = sign * move.bd_wht_base
            move.bd_vds_amount_signed = sign * move.bd_vds_amount
            move.bd_tds_amount_signed = sign * move.bd_tds_amount
            move.bd_vendor_payable_signed = sign * move.bd_vendor_payable

    def _bd_wht_compute_values(self):
        """Pure computation of the worksheet columns for one bill.

        Per client worksheet, the calculation is done PER LINE using each
        line's own VAT rate and withholding rates, then summed:

            PO Value     = price_subtotal + VAT (line's own VAT rate)
            Base Value   = PO Value / (100 + rate) x 100
                           rate = line's VDS % when VDS applies,
                                  else line's VAT %
            VDS          = Base Value x line's VDS %
            TDS          = Base Value x line's TDS %
            Vendor payable = PO Value - VDS - TDS

        Bill-level bd_vds_rate / bd_tds_rate are used only as fallback
        when a line carries no withholding taxes of its own.
        """
        self.ensure_one()
        zero = {
            'bd_wht_gross': 0.0, 'bd_vat_rate': 0.0, 'bd_wht_divisor_rate': 0.0,
            'bd_wht_base': 0.0, 'bd_vds_amount': 0.0, 'bd_tds_amount': 0.0,
            'bd_vendor_payable': 0.0,
        }
        if self.move_type not in WHT_MOVE_TYPES:
            return zero
        currency = self.currency_id or self.company_id.currency_id
        bill_vds = (self.bd_vds_rate or 0.0) / 100.0
        bill_tds = (self.bd_tds_rate or 0.0) / 100.0
        divisor_mode = self.bd_wht_divisor_mode or 'vds'
        untaxed = vat_total = gross = base = 0.0
        vds_amount = tds_amount = 0.0
        for line in self.invoice_line_ids.filtered(lambda l: l.display_type == 'product'):
            subtotal = line.price_subtotal
            vat_rate = line._bd_vat_rate()
            line_vat = currency.round(subtotal * vat_rate)
            line_gross = subtotal + line_vat
            # Per-line withholding rates: when a line carries ANY
            # withholding tax, its rates are the complete spec for that
            # line (a missing kind means 0, not the bill default).
            # Bill-level rates are the fallback only for lines with NO
            # withholding taxes at all.
            line_vds_pct, line_tds_pct = line.tax_ids._bd_withholding_rates()
            has_line_wht = bool(line.tax_ids.flatten_taxes_hierarchy().filtered(
                'bd_is_withholding'))
            if has_line_wht:
                line_vds = line_vds_pct / 100.0
                line_tds = line_tds_pct / 100.0
            else:
                line_vds = bill_vds
                line_tds = bill_tds
            # Divisor: VDS rate when VDS applies, else the line's VAT rate.
            use_vds_divisor = bool(line_vds) and divisor_mode == 'vds'
            divisor = line_vds if use_vds_divisor else vat_rate
            line_base = line_gross / (1.0 + divisor) if divisor > -1.0 else line_gross
            untaxed += subtotal
            vat_total += line_vat
            gross += line_gross
            base += line_base
            vds_amount += currency.round(line_base * line_vds)
            tds_amount += currency.round(line_base * line_tds)
        gross = currency.round(gross)
        base = currency.round(base)
        vds_amount = currency.round(vds_amount)
        tds_amount = currency.round(tds_amount)
        vat_pct = round(vat_total / untaxed * 100.0, 2) if untaxed else 0.0
        # Effective divisor rate for display: weighted average of the
        # per-line divisor rates (in %).
        eff_divisor = 0.0
        if untaxed:
            weighted = 0.0
            for line in self.invoice_line_ids.filtered(lambda l: l.display_type == 'product'):
                line_vds_pct, _line_tds_pct = line.tax_ids._bd_withholding_rates()
                has_wht = bool(line.tax_ids.flatten_taxes_hierarchy().filtered(
                    'bd_is_withholding'))
                line_vds_rate = (line_vds_pct / 100.0) if has_wht else bill_vds
                line_vat_rate = line._bd_vat_rate()
                use_vds = bool(line_vds_rate) and divisor_mode == 'vds'
                line_divisor = line_vds_rate if use_vds else line_vat_rate
                weighted += line_divisor * line.price_subtotal
            eff_divisor = round(weighted / untaxed * 100.0, 2)
        return {
            'bd_wht_gross': gross,
            'bd_vat_rate': vat_pct,
            'bd_wht_divisor_rate': eff_divisor,
            'bd_wht_base': base,
            'bd_vds_amount': vds_amount,
            'bd_tds_amount': tds_amount,
            'bd_vendor_payable': currency.round(gross - vds_amount - tds_amount),
        }

    def _bd_wht_effective_amounts(self):
        """What the bill ACTUALLY settles with: {untaxed, vat, gross, vds,
        tds, vendor}.

        - draft: the worksheet values (rates editable on the tab);
        - posted with a withholding entry: the entry's credited amounts;
        - posted without an entry: withholding still applied the old way
          (withholding taxes on the bill lines), so take VDS/TDS from
          those tax lines and the vendor payable as PO Value minus them.
        """
        self.ensure_one()
        cur = self.currency_id or self.company_id.currency_id
        untaxed = sum(self.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product').mapped('price_subtotal'))
        gross = self.bd_wht_gross
        vat = cur.round(gross - untaxed)
        vds = tds = 0.0
        if self.bd_wht_move_id and self.bd_wht_move_id.state == 'posted':
            vds_account = self._bd_wht_account('vds')
            for line in self.bd_wht_move_id.line_ids:
                if line.account_id.account_type == 'liability_payable':
                    continue  # the vendor side
                amount = abs(line.amount_currency)
                if (vds_account and line.account_id == vds_account) or \
                        (line.name or '').upper().startswith('VDS'):
                    vds += amount
                else:
                    tds += amount
        elif self.state == 'posted':
            for line in self.line_ids.filtered('tax_line_id'):
                tax = line.tax_line_id
                if not tax.bd_is_withholding:
                    continue
                name = (tax.name or '').upper()
                if 'VDS' in name:
                    vds += abs(line.balance)
                elif 'TDS' in name or 'AIT' in name:
                    tds += abs(line.balance)
        else:
            vds, tds = self.bd_vds_amount, self.bd_tds_amount
        vds = cur.round(vds)
        tds = cur.round(tds)
        return {
            'untaxed': cur.round(untaxed) + 0.0, 'vat': vat + 0.0, 'gross': gross,
            'vds': vds + 0.0, 'tds': tds + 0.0,
            # "+ 0.0" turns a rounded -0.0 into 0.0 (no "-0.00" display).
            'vendor': cur.round(gross - vds - tds) + 0.0,
        }

    @api.depends(
        'state', 'bd_vds_rate', 'bd_tds_rate', 'bd_vds_amount', 'bd_tds_amount',
        'bd_vendor_payable', 'bd_wht_move_id', 'bd_wht_move_id.state',
        'line_ids.balance', 'line_ids.tax_line_id')
    def _compute_bd_wht_shown(self):
        for move in self:
            if move.move_type not in WHT_MOVE_TYPES:
                move.bd_vds_amount_shown = move.bd_tds_amount_shown = 0.0
                move.bd_vendor_payable_shown = 0.0
                move.bd_vds_rate_shown = move.bd_tds_rate_shown = 0.0
                continue
            eff = move._bd_wht_effective_amounts()
            move.bd_vds_amount_shown = eff['vds']
            move.bd_tds_amount_shown = eff['tds']
            move.bd_vendor_payable_shown = eff['vendor']
            base = move.bd_wht_base or eff['untaxed']
            for fname, amount in (('bd_vds_rate_shown', eff['vds']),
                                  ('bd_tds_rate_shown', eff['tds'])):
                rate = move.bd_vds_rate if fname == 'bd_vds_rate_shown' else move.bd_tds_rate
                if not rate and base:
                    rate = round(amount / base * 100.0, 2)
                setattr(move, fname, rate)

    @api.depends(
        'bd_wht_gross', 'bd_vat_rate', 'bd_vds_rate', 'bd_tds_rate', 'bd_vds_amount',
        'bd_tds_amount', 'bd_vendor_payable', 'invoice_line_ids.tax_ids', 'company_id',
        'bd_wht_move_id', 'bd_wht_move_id.state', 'line_ids.balance', 'line_ids.tax_line_id',
        'invoice_line_ids.quantity', 'invoice_line_ids.purchase_line_id',
        'invoice_line_ids.purchase_line_id.qty_to_invoice', 'partner_id', 'state')
    def _compute_bd_wht_display(self):
        for move in self:
            if move.move_type not in WHT_MOVE_TYPES:
                move.bd_wht_scenario = False
                move.bd_wht_preview = False
                move.bd_wht_warning = False
                move.bd_wht_rate_source = False
                move.bd_wht_line_breakdown = False
                continue
            vat = f"{move.bd_vat_rate:g}% VAT" if move.bd_vat_rate else _("no VAT")
            vds = (_("%s%% VDS", f"{move.bd_vds_rate_shown:g}") if move.bd_vds_rate_shown
                   else _("no VDS"))
            tds = (_("%s%% TDS", f"{move.bd_tds_rate_shown:g}") if move.bd_tds_rate_shown
                   else _("no TDS"))
            move.bd_wht_scenario = _("PO with %(vat)s · settled with %(vds)s & %(tds)s",
                                     vat=vat, vds=vds, tds=tds)
            move.bd_wht_preview = move._bd_wht_preview_html()
            warnings = []
            wht_taxes = move.invoice_line_ids.tax_ids.flatten_taxes_hierarchy().filtered(
                'bd_is_withholding')
            found, rates, mixed = move._bd_wht_line_rates()
            if found:
                move.bd_wht_rate_source = _("Line taxes: %s", ", ".join(wht_taxes.mapped('name')))
            else:
                move.bd_wht_rate_source = _("Vendor defaults (%s)",
                                            move.partner_id.commercial_partner_id.display_name
                                            or _("no vendor"))
            if mixed:
                warnings.append(_(
                    "Bill lines carry different withholding taxes; each line is "
                    "withheld at its own rate (see the per-line breakdown below)."))
            if move.state == 'draft' and found and (
                    (move.bd_vds_rate, move.bd_tds_rate) != rates):
                warnings.append(_(
                    "Rates differ from the line taxes (VDS %(vds)s%% / TDS %(tds)s%%): "
                    "the rates on this tab will be used.",
                    vds=f"{rates[0]:g}", tds=f"{rates[1]:g}"))
            if move.bd_vds_rate and not move._bd_wht_account('vds'):
                warnings.append(_("VDS Payable Account is not set in Settings."))
            if move.bd_tds_rate and not move._bd_wht_account('tds'):
                warnings.append(_("TDS Payable Account is not set in Settings."))
            # Silent-zero guard: a bill created (e.g. via Upload Bill) after
            # the purchase order was already fully billed gets quantity 0 on
            # its lines (Odoo copies qty_to_invoice), which makes every
            # amount on the bill — totals, journal, this tab — show 0. Say
            # so explicitly and point at the bill that consumed the PO.
            if move.state == 'draft':
                po_lines = move.invoice_line_ids.purchase_line_id
                zero_lines = move.invoice_line_ids.filtered(
                    lambda l: l.display_type == 'product' and not l.quantity)
                if po_lines and zero_lines and all(
                        l.qty_to_invoice <= 0.0001 for l in po_lines):
                    not_received = zero_lines.purchase_line_id.filtered(
                        lambda pl: pl.product_id.type != 'service'
                        and pl.qty_received < pl.product_qty
                        and pl.qty_invoiced >= pl.qty_received)
                    done = po_lines.order_id.invoice_ids.filtered(
                        lambda b: b.state == 'posted' and b not in move)
                    if not_received:
                        warnings.append(_(
                            "Nothing received yet on %(po)s: the bill is created from "
                            "received quantities, so its lines have quantity 0 and "
                            "every amount shows 0. Validate the receipt first, then "
                            "set the quantities (or recreate the bill).",
                            po=", ".join(not_received.order_id.mapped('name'))))
                    else:
                        warnings.append(_(
                            "This purchase order is already fully billed%(bills)s. "
                            "No quantity is left to invoice, so this draft shows "
                            "0 everywhere — set the quantity manually if this bill "
                            "is really additional, or cancel it.",
                            bills=_(" (%s)", ", ".join(done.mapped('name')))
                            if done else ""))
            move.bd_wht_warning = " ".join(warnings) or False
            move.bd_wht_line_breakdown = move._bd_wht_line_breakdown_html()

    def _bd_wht_line_breakdown_html(self):
        """Per-line VDS/TDS calculation table for the VDS/TDS tab.

        Shows each product line with its own VAT rate, withholding rates,
        PO Value, Base Value, VDS, TDS and Vendor Payable — matching the
        client worksheet's per-line calculation.
        """
        self.ensure_one()
        cur = self.currency_id or self.company_id.currency_id
        bill_vds = (self.bd_vds_rate or 0.0) / 100.0
        bill_tds = (self.bd_tds_rate or 0.0) / 100.0
        divisor_mode = self.bd_wht_divisor_mode or 'vds'

        def amt(value):
            return escape(format_amount(self.env, value, cur))

        lines = self.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        if not lines:
            return False
        header = Markup(
            '<table class="table table-sm table-bordered mb-2 o_bd_wht_lines">'
            '<thead><tr class="table-light">'
            '<th>%s</th><th class="text-end">%s</th><th class="text-center">%s</th>'
            '<th class="text-end">%s</th><th class="text-end">%s</th>'
            '<th class="text-center">%s</th><th class="text-center">%s</th>'
            '<th class="text-end">%s</th><th class="text-end">%s</th>'
            '<th class="text-end">%s</th><th class="text-end">%s</th>'
            '</tr></thead><tbody>') % (
            _("Product"), _("Untaxed"), _("VAT %"), _("VAT Amt"), _("PO Value"),
            _("VDS %"), _("TDS %"), _("Base Value"), _("VDS Amt"),
            _("TDS Amt"), _("Vendor Payable"))
        rows = []
        tot_untaxed = tot_vat = tot_gross = tot_base = 0.0
        tot_vds = tot_tds = tot_vendor = 0.0
        for line in lines:
            subtotal = line.price_subtotal
            vat_rate = line._bd_vat_rate()
            line_vat = cur.round(subtotal * vat_rate)
            line_gross = subtotal + line_vat
            line_vds_pct, line_tds_pct = line.tax_ids._bd_withholding_rates()
            has_line_wht = bool(line.tax_ids.flatten_taxes_hierarchy().filtered(
                'bd_is_withholding'))
            if has_line_wht:
                line_vds = line_vds_pct / 100.0
                line_tds = line_tds_pct / 100.0
            else:
                line_vds = bill_vds
                line_tds = bill_tds
            use_vds_divisor = bool(line_vds) and divisor_mode == 'vds'
            divisor = line_vds if use_vds_divisor else vat_rate
            line_base = line_gross / (1.0 + divisor) if divisor > -1.0 else line_gross
            line_vds_amt = cur.round(line_base * line_vds)
            line_tds_amt = cur.round(line_base * line_tds)
            line_vendor = cur.round(line_gross - line_vds_amt - line_tds_amt)
            tot_untaxed += subtotal
            tot_vat += line_vat
            tot_gross += line_gross
            tot_base += line_base
            tot_vds += line_vds_amt
            tot_tds += line_tds_amt
            tot_vendor += line_vendor
            rows.append(Markup(
                '<tr><td>%s</td><td class="text-end">%s</td>'
                '<td class="text-center">%s</td><td class="text-end">%s</td>'
                '<td class="text-end">%s</td>'
                '<td class="text-center">%s</td><td class="text-center">%s</td>'
                '<td class="text-end">%s</td><td class="text-end">%s</td>'
                '<td class="text-end">%s</td><td class="text-end fw-bold">%s</td></tr>'
            ) % (
                escape(line.product_id.display_name or line.name or ''),
                amt(subtotal),
                f"{vat_rate * 100:g}%",
                amt(line_vat),
                amt(line_gross),
                f"{line_vds * 100:g}%" if line_vds else '—',
                f"{line_tds * 100:g}%" if line_tds else '—',
                amt(line_base),
                amt(line_vds_amt),
                amt(line_tds_amt),
                amt(line_vendor),
            ))
        footer = Markup(
            '</tbody><tfoot><tr class="table-light fw-bold">'
            '<td>%s</td><td class="text-end">%s</td><td></td>'
            '<td class="text-end">%s</td><td class="text-end">%s</td>'
            '<td></td><td></td>'
            '<td class="text-end">%s</td><td class="text-end">%s</td>'
            '<td class="text-end">%s</td><td class="text-end">%s</td></tr></tfoot></table>'
        ) % (
            _("Total"), amt(tot_untaxed), amt(tot_vat), amt(tot_gross),
            amt(tot_base), amt(tot_vds), amt(tot_tds), amt(tot_vendor),
        )
        return Markup('%s%s%s') % (header, Markup('').join(rows), footer)

    def _bd_wht_preview_html(self):
        """The worksheet's 'Accounting at Bill settle' block, built from what
        the bill ACTUALLY settles with (see _bd_wht_effective_amounts): the
        VAT part of the PO Value is shown as a caption, and VDS / TDS rows
        appear only when they are withheld (via the withholding entry, or
        for older bills via withholding taxes on the lines). All amounts
        display positive; D/C carries the direction."""
        self.ensure_one()
        cur = self.currency_id or self.company_id.currency_id
        eff = self._bd_wht_effective_amounts()

        def amt(value):
            return escape(format_amount(self.env, value, cur))

        caption = ''
        if not cur.is_zero(eff['vat']):
            caption = Markup(
                '<div class="text-muted small mb-1">%(po)s + %(vat)s = %(gross)s</div>'
            ) % {
                'po': Markup('<strong>%s</strong>') % amt(eff['untaxed']),
                'vat': Markup('%s (%s)') % (_("VAT"), amt(eff['vat'])),
                'gross': Markup('<strong>%s</strong>') % amt(eff['gross']),
            }
        rows = [(_("Payable / Clearing GR/IR"), 'DR', eff['gross'])]
        if not cur.is_zero(eff['vds']):
            rows.append((_("VDS payable"), 'CR', eff['vds']))
        if not cur.is_zero(eff['tds']):
            rows.append((_("TDS payable"), 'CR', eff['tds']))
        rows.append((_("Vendor ledger"), 'CR', eff['vendor']))
        body = Markup('').join(
            Markup('<tr><td>%s</td><td class="text-center">%s</td>'
                   '<td class="text-end">%s</td></tr>') % (label, dc, amt(value))
            for label, dc, value in rows)
        balance = cur.round(eff['gross'] - eff['vds'] - eff['tds'] - eff['vendor']) + 0.0
        # A balanced entry shows '—' (as on the client's worksheet) instead
        # of a bare 0.00, which kept being read as wrong/missing data.
        balance_txt = escape(_("Balanced")) if cur.is_zero(balance) else amt(balance)
        return Markup('%s%s') % (caption, Markup(
            '<table class="table table-sm table-bordered mb-0 o_bd_wht_preview">'
            '<thead><tr class="table-light"><th>%s</th><th class="text-center">D/C</th>'
            '<th class="text-end">%s</th></tr></thead><tbody>%s</tbody>'
            '<tfoot><tr><td colspan="2"><strong>%s</strong></td>'
            '<td class="text-end"><strong>%s</strong></td></tr></tfoot></table>'
        ) % (_("Accounting at bill settle"), _("Amount"), body, _("Balance"), balance_txt))

    @api.constrains('bd_vds_rate', 'bd_tds_rate')
    def _check_bd_wht_rates(self):
        for move in self:
            for rate in (move.bd_vds_rate, move.bd_tds_rate):
                if rate < 0 or rate >= 100:
                    raise ValidationError(_("VDS / TDS rates must be between 0 and 100."))

    # ------------------------------------------------------------------
    # Posting / reset / cancel
    # ------------------------------------------------------------------
    def _bd_wht_needs_entry(self):
        self.ensure_one()
        cur = self.currency_id or self.company_id.currency_id
        return (self.move_type in WHT_MOVE_TYPES
                and not (cur.is_zero(self.bd_vds_amount) and cur.is_zero(self.bd_tds_amount)))

    def _bd_wht_check_config(self):
        for bill in self.filtered(lambda m: m._bd_wht_needs_entry()):
            company = bill.company_id
            cur = bill.currency_id
            missing = []
            if not cur.is_zero(bill.bd_vds_amount) and not bill._bd_wht_account('vds'):
                missing.append(_("VDS Payable Account"))
            if not cur.is_zero(bill.bd_tds_amount) and not bill._bd_wht_account('tds'):
                missing.append(_("TDS Payable Account"))
            if missing:
                raise UserError(_(
                    "Bill %(bill)s withholds VDS/TDS but the %(fields)s is not configured.\n"
                    "Set it in BD VAT & Tax > Configuration > Settings (Bangladesh VDS / TDS).",
                    bill=bill.name or bill.ref or '', fields=_(" and ").join(missing)))
            if not bill._bd_wht_journal():
                raise UserError(_(
                    "No miscellaneous journal found for %s to book the VDS/TDS entry.",
                    company.name))
            if bill.bd_vendor_payable < 0:
                raise UserError(_(
                    "Document %s: VDS + TDS exceed the PO value. Check the rates.",
                    bill.name or bill.ref or ''))

    def _bd_wht_account(self, kind):
        """Liability account crediting the VDS ('vds') or TDS ('tds')
        withheld: the company setting, else the account configured on a
        matching withholding tax of the bill lines (when it is a
        liability account — never the stock account)."""
        self.ensure_one()
        company = self.company_id
        account = company._bd_wht_payable_account(kind)
        if account:
            return account
        allowed = self.env['account.account']._check_company_domain(company)
        taxes = self.invoice_line_ids.tax_ids.flatten_taxes_hierarchy().filtered(
            lambda t: t.bd_is_withholding and t._bd_wht_kind() == kind)
        for rep_line in taxes.invoice_repartition_line_ids:
            acc = rep_line.account_id
            if rep_line.repartition_type == 'tax' and acc and \
                    acc.account_type.startswith('liability') and acc.filtered_domain(allowed):
                return acc
        return self.env['account.account']

    def _bd_wht_journal(self):
        self.ensure_one()
        company = self.company_id
        Journal = self.env['account.journal'].sudo()
        allowed = Journal._check_company_domain(company)
        if company.bd_wht_journal_id and company.bd_wht_journal_id.filtered_domain(allowed):
            return company.bd_wht_journal_id
        # Own miscellaneous journal first, else a parent's (branches).
        return (Journal.search([('company_id', '=', company.id), ('type', '=', 'general')], limit=1)
                or Journal.search(allowed + [('type', '=', 'general')], limit=1))

    def _post(self, soft=True):
        bills = self.filtered(lambda m: m.move_type in WHT_MOVE_TYPES)
        bills._bd_wht_check_config()
        to_flag = bills.filtered(lambda m: not m.bd_wht_markers_only)
        if to_flag:
            to_flag.write({'bd_wht_markers_only': True})
        posted = super()._post(soft=soft)
        posted.filtered(lambda m: m.move_type in WHT_MOVE_TYPES)._bd_wht_create_entries()
        return posted

    def _bd_wht_create_entries(self):
        for bill in self:
            if not bill._bd_wht_needs_entry():
                continue
            if bill.bd_wht_move_id and bill.bd_wht_move_id.state == 'posted':
                continue
            bill._bd_wht_create_entry()

    def _bd_wht_create_entry(self):
        """Create, post and reconcile the VDS/TDS entry of one posted bill."""
        self.ensure_one()
        bill = self
        company = bill.company_id
        cur = bill.currency_id
        comp_cur = company.currency_id
        payable_lines = bill.line_ids.filtered(
            lambda l: l.account_id.account_type == 'liability_payable' and not l.reconciled)
        if not payable_lines:
            bill.message_post(body=_(
                "VDS/TDS entry not created: the bill has no open payable line."))
            return
        account = payable_lines[0].account_id
        # Company-currency conversion at the bill's own rate (no FX difference).
        amount_currency = sum(payable_lines.mapped('amount_currency'))
        ratio = (sum(payable_lines.mapped('balance')) / amount_currency
                 if amount_currency else 1.0)
        partner = bill.commercial_partner_id
        vds, tds = bill.bd_vds_amount, bill.bd_tds_amount
        credits = []
        if not cur.is_zero(vds):
            credits.append((bill._bd_wht_account('vds'), vds, _(
                "VDS %(rate)s%% on %(bill)s", rate=f"{bill.bd_vds_rate:g}", bill=bill.name)))
        if not cur.is_zero(tds):
            credits.append((bill._bd_wht_account('tds'), tds, _(
                "TDS %(rate)s%% on %(bill)s", rate=f"{bill.bd_tds_rate:g}", bill=bill.name)))
        # Bill: Dr Vendor / Cr VDS, TDS payable. Credit note: the reverse.
        direction = bill._bd_wht_direction()
        line_vals = []
        total_cur = total_bal = 0.0
        for cr_account, amount, label in credits:
            balance = comp_cur.round(amount * ratio)
            total_cur += amount
            total_bal += balance
            line_vals.append({
                'name': label,
                'account_id': cr_account.id,
                'partner_id': partner.id,
                'currency_id': cur.id,
                'amount_currency': -direction * amount,
                'balance': -direction * balance,
            })
        line_vals.insert(0, {
            'name': (_("VDS/TDS withheld on %s", bill.name) if direction > 0
                     else _("VDS/TDS reversed on %s", bill.name)),
            'account_id': account.id,
            'partner_id': partner.id,
            'currency_id': cur.id,
            'amount_currency': direction * total_cur,
            'balance': direction * total_bal,
            'date_maturity': bill.invoice_date_due or bill.date,
        })
        wht_move = self.env['account.move'].sudo().create({
            'move_type': 'entry',
            'journal_id': bill._bd_wht_journal().id,
            'company_id': company.id,
            'date': bill.date,
            'ref': _("%s - VDS/TDS Withholding", bill.name),
            'partner_id': partner.id,
            'bd_wht_source_bill_id': bill.id,
            'line_ids': [(0, 0, vals) for vals in line_vals],
        })
        wht_move.action_post()
        bill.sudo().bd_wht_move_id = wht_move
        to_reconcile = wht_move.line_ids.filtered(lambda l: l.account_id == account)
        (payable_lines | to_reconcile).reconcile()
        bill.message_post(body=Markup(_(
            "VDS/TDS withheld: VDS %(vds)s, TDS %(tds)s. Vendor payable %(net)s "
            "(entry %(entry)s).")) % {
                'vds': format_amount(self.env, vds, cur),
                'tds': format_amount(self.env, tds, cur),
                'net': format_amount(self.env, bill.bd_vendor_payable, cur),
                'entry': wht_move._get_html_link(),
        })

    def _bd_wht_void(self):
        """Cancel (or, on a locked journal, reverse) the withholding entries
        linked to these bills and unlink them from the bills."""
        for bill in self.filtered('bd_wht_move_id'):
            wht_move = bill.bd_wht_move_id.sudo().with_context(bd_wht_voiding=True)
            if wht_move.state == 'posted':
                try:
                    with self.env.cr.savepoint():
                        wht_move.button_cancel()
                except UserError:
                    wht_move.line_ids.remove_move_reconcile()
                    wht_move._reverse_moves(
                        [{'ref': _("Reversal of %s", wht_move.ref or wht_move.name),
                          'date': fields.Date.context_today(self)}], cancel=True)
            elif wht_move.state == 'draft':
                wht_move.button_cancel()
            bill.sudo().bd_wht_move_id = False
            bill.message_post(body=_("VDS/TDS entry %s voided.", wht_move.name))

    def button_draft(self):
        if not self.env.context.get('bd_wht_voiding'):
            linked = self.filtered(
                lambda m: m.bd_wht_source_bill_id
                and m.bd_wht_source_bill_id.bd_wht_move_id == m)
            if linked:
                raise UserError(_(
                    "%(entry)s is the VDS/TDS entry of bill %(bill)s. Reset the bill "
                    "to draft instead; its withholding entry follows automatically.",
                    entry=linked[0].name, bill=linked[0].bd_wht_source_bill_id.name))
        bills = self.filtered(lambda m: m.move_type in WHT_MOVE_TYPES and m.bd_wht_move_id)
        res = super().button_draft()
        bills._bd_wht_void()
        return res

    def button_cancel(self):
        bills = self.filtered(lambda m: m.move_type in WHT_MOVE_TYPES and m.bd_wht_move_id)
        res = super().button_cancel()
        bills._bd_wht_void()
        return res

    # ------------------------------------------------------------------
    # UI actions
    # ------------------------------------------------------------------
    def action_bd_open_wht_move(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("VDS/TDS Entry"),
            'res_model': 'account.move',
            'res_id': self.bd_wht_move_id.id,
            'view_mode': 'form',
        }

    def action_bd_open_source_bill(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Bill"),
            'res_model': 'account.move',
            'res_id': self.bd_wht_source_bill_id.id,
            'view_mode': 'form',
        }

    def action_bd_apply_vendor_rates(self):
        """Re-apply the default VDS/TDS rates on draft bills: the line
        withholding taxes when present, otherwise the vendor defaults."""
        for move in self.filtered(lambda m: m.state == 'draft'
                                  and m.move_type in WHT_MOVE_TYPES):
            vds, tds = move._bd_wht_default_rates()
            move.write({'bd_vds_rate': vds, 'bd_tds_rate': tds})

    def action_bd_wht_repair(self):
        """Re-settle POSTED vendor bills with the corrected logic.

        For bills posted by older versions (TDS absorbed into the product
        line, vendor-default VDS applied although the lines said otherwise,
        double withholding...): reset to draft (voids the old VDS/TDS
        entry), re-derive the rates from the line withholding taxes (the
        bill's own rates are kept when the lines carry none), re-post
        (absorbed VAT, new VDS/TDS entry), re-reconcile the payments that
        were matched before, and top up the receipt's absorbed-VAT landed
        cost when it was valued too low.
        """
        bills = self.filtered(lambda m: m.move_type in WHT_MOVE_TYPES and m.state == 'posted')
        for bill in bills:
            payable = bill.line_ids.filtered(
                lambda l: l.account_id.account_type == 'liability_payable')
            counterparts = (payable.matched_debit_ids.debit_move_id
                            | payable.matched_credit_ids.credit_move_id)
            counterparts = counterparts.filtered(
                lambda l: l.move_id != bill and l.move_id != bill.bd_wht_move_id)
            old = (bill.bd_vds_amount_shown, bill.bd_tds_amount_shown,
                   bill.bd_vendor_payable_shown)
            found, rates, _mixed = bill._bd_wht_line_rates()
            keep_rates = (bill.bd_vds_rate, bill.bd_tds_rate)
            bill.button_draft()
            bill.write({'bd_vds_rate': rates[0] if found else keep_rates[0],
                        'bd_tds_rate': rates[1] if found else keep_rates[1]})
            bill.action_post()
            open_payable = bill.line_ids.filtered(
                lambda l: l.account_id.account_type == 'liability_payable' and not l.reconciled)
            open_counterparts = counterparts.filtered(lambda l: not l.reconciled)
            if open_payable and open_counterparts:
                (open_payable | open_counterparts).reconcile()
            bill._secret_vat_repair_landed_costs()
            bill.message_post(body=_(
                "VDS/TDS settlement repaired: VDS %(v1)s → %(v2)s, TDS %(t1)s → %(t2)s, "
                "vendor payable %(p1)s → %(p2)s.",
                v1=old[0], v2=bill.bd_vds_amount_shown, t1=old[1], t2=bill.bd_tds_amount_shown,
                p1=old[2], p2=bill.bd_vendor_payable_shown))
        return True


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _bd_vat_rate(self):
        """VAT rate (fraction) of this invoice line, withholding taxes excluded."""
        self.ensure_one()
        rate = 0.0
        for tax in self.tax_ids.flatten_taxes_hierarchy():
            if tax.bd_is_withholding:
                continue
            if tax.amount_type == 'percent':
                rate += tax.amount / 100.0
        return rate
