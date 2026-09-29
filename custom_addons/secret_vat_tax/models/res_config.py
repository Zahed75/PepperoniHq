import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

# Taxes whose name looks like a withholding (TDS / VDS / AIT) are excluded
# from the VAT-inclusive "PO Value" used for the bill settlement.
WITHHOLDING_NAME_RE = re.compile(r'\b(TDS|VDS|AIT)\b', re.IGNORECASE)

DIVISOR_MODES = [
    ('vds', 'VDS rate when VDS applies, otherwise the VAT rate'),
    ('vat', "Always the bill's VAT rate"),
]


class ResCompany(models.Model):
    _inherit = 'res.company'

    bd_vds_account_id = fields.Many2one(
        'account.account', string='VDS Payable Account',
        help="Liability account credited with the VAT deducted at source (VDS).")
    bd_tds_account_id = fields.Many2one(
        'account.account', string='TDS Payable Account',
        help="Liability account credited with the income tax deducted at source (TDS).")
    bd_wht_journal_id = fields.Many2one(
        'account.journal', string='Withholding Journal',
        help="Miscellaneous journal used for the automatic VDS/TDS settlement "
             "entries. Leave empty to use the first miscellaneous journal.")
    bd_wht_base_divisor = fields.Selection(
        DIVISOR_MODES, string='Withholding Base Rule', default='vds', required=True,
        help="Base Value = PO Value / (100 + rate) x 100. This setting chooses the rate.\n"
             "- VDS rate when VDS applies (client worksheet, scenario 04: 107.50 / 1.10 = 97.73)\n"
             "- Always the VAT rate (107.50 / 1.075 = 100.00)")

    def _bd_wht_payable_account(self, kind):
        """VDS ('vds') / TDS ('tds') payable account USABLE by this company.

        Multi-company / branch safe. Tries, in order: this company's
        setting, then its parent companies' settings (branches), and each
        of them is accepted only if Odoo allows it for this company
        (own account, or a parent's account for a branch). An account
        belonging to another company is never returned: the account with
        the same code in this company's chart is used instead, else the
        result is empty (the caller then skips / asks for configuration).

        Every candidate is additionally checked against the KIND: a TDS
        resolution never returns a VDS account and vice versa — a
        misconfigured setting (e.g. bd_tds_account_id pointing at 'VDS
        Payable - Services') would otherwise silently book TDS on the
        wrong liability.
        """
        self.ensure_one()
        fname = 'bd_vds_account_id' if kind == 'vds' else 'bd_tds_account_id'
        keyword = 'VDS' if kind == 'vds' else 'TDS'
        Account = self.env['account.account'].sudo().with_company(self)
        allowed = Account._check_company_domain(self)

        def kind_ok(account):
            return account and keyword.lower() in (account.name or '').lower()

        # Own setting first, then the parents (nearest first), then any other
        # company's setting as a source of account CODE only.
        companies = self.sudo().parent_ids[::-1]
        others = self.env['res.company'].sudo().search([('id', 'not in', companies.ids)])
        candidates = [c[fname] for c in companies] + [c[fname] for c in others]
        for account in candidates:
            if not kind_ok(account):
                continue
            if account.filtered_domain(allowed):
                return account
        for account in candidates:
            if not kind_ok(account):
                continue
            codes = {account.with_company(c).code for c in account.company_ids} - {False, ''}
            if codes:
                match = Account.search(
                    allowed + [('code', 'in', list(codes)), ('name', 'ilike', keyword)],
                    limit=1)
                if match:
                    return match
        return Account.browse()

    def write(self, vals):
        res = super().write(vals)
        if 'bd_vds_account_id' in vals or 'bd_tds_account_id' in vals:
            # Withholding taxes must credit the VDS/TDS payable, never stock.
            self.env['account.tax'].sudo()._bd_fix_withholding_repartition()
        return res


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    bd_vds_account_id = fields.Many2one(
        related='company_id.bd_vds_account_id', readonly=False)
    bd_tds_account_id = fields.Many2one(
        related='company_id.bd_tds_account_id', readonly=False)
    bd_wht_journal_id = fields.Many2one(
        related='company_id.bd_wht_journal_id', readonly=False)
    bd_wht_base_divisor = fields.Selection(
        related='company_id.bd_wht_base_divisor', readonly=False)


class ResPartner(models.Model):
    _inherit = 'res.partner'

    bd_vds_rate = fields.Float(
        string='Default VDS %', digits=(16, 2), aggregator=None,
        help="VAT Deducted at Source rate proposed on this vendor's bills. 0 = no VDS.")
    bd_tds_rate = fields.Float(
        string='Default TDS %', digits=(16, 2), aggregator=None,
        help="Tax Deducted at Source rate proposed on this vendor's bills. 0 = no TDS.")

    @api.constrains('bd_vds_rate', 'bd_tds_rate')
    def _check_bd_wht_rates(self):
        for partner in self:
            for rate in (partner.bd_vds_rate, partner.bd_tds_rate):
                if rate < 0 or rate >= 100:
                    raise ValidationError(_("VDS / TDS rates must be between 0 and 100."))


class AccountTax(models.Model):
    _inherit = 'account.tax'

    bd_is_withholding = fields.Boolean(
        string='BD Withholding (TDS/VDS)',
        compute='_compute_bd_withholding', store=True, readonly=False,
        help="Tick for TDS / VDS / AIT taxes (auto-detected from the tax name).\n"
             "Withholding taxes never change the PO Value nor the inventory cost: "
             "on vendor bills they only tell the 'VDS / TDS' tab which rate to "
             "apply, and the withholding is booked by the linked VDS/TDS entry "
             "(Base Value = PO Value / (100 + rate) x 100).")
    bd_withholding_type = fields.Selection(
        [('vds', 'VDS (VAT deducted at source)'), ('tds', 'TDS / AIT (income tax)')],
        string='Withholding Type',
        compute='_compute_bd_withholding', store=True, readonly=False)

    @api.depends('name', 'type_tax_use')
    def _compute_bd_withholding(self):
        for tax in self:
            if tax.type_tax_use != 'purchase':
                tax.bd_is_withholding = False
                tax.bd_withholding_type = False
                continue
            match = WITHHOLDING_NAME_RE.search(tax.name or '')
            if match:
                tax.bd_is_withholding = True
                tax.bd_withholding_type = 'vds' if match.group(1).upper() == 'VDS' else 'tds'
            else:
                # Keep a manual flag/type on taxes whose name gives no hint.
                tax.bd_is_withholding = tax.bd_is_withholding
                tax.bd_withholding_type = (
                    (tax.bd_withholding_type or 'tds') if tax.bd_is_withholding else False)

    def _bd_wht_kind(self):
        """'vds' / 'tds' for a withholding tax, False otherwise."""
        self.ensure_one()
        if not self.bd_is_withholding:
            return False
        if self.bd_withholding_type:
            return self.bd_withholding_type
        return 'vds' if 'VDS' in (self.name or '').upper() else 'tds'

    def _bd_without_withholding(self):
        """These taxes minus the BD withholding (TDS/VDS/AIT) taxes."""
        return self.filtered(lambda t: not t.bd_is_withholding)

    def _bd_withholding_rates(self):
        """(vds %, tds %) carried by these taxes (group taxes flattened).
        Rates are returned positive whatever the sign configured on the tax
        (TDS is usually set up as -5 %)."""
        vds = tds = 0.0
        for tax in self.flatten_taxes_hierarchy():
            if not tax.bd_is_withholding or tax.amount_type != 'percent':
                continue
            if tax._bd_wht_kind() == 'vds':
                vds += abs(tax.amount)
            else:
                tds += abs(tax.amount)
        return vds, tds

    def _bd_flag_withholding_taxes(self):
        """Flag existing TDS/VDS/AIT purchase taxes (by name) and set their
        type. Idempotent.

        Flagging changes what counts as VAT for the stored worksheet
        columns (bd_wht_*), so bills carrying these taxes get their
        worksheet recomputed.
        """
        Tax = self.sudo().with_context(active_test=False)
        for tax in Tax.search([('type_tax_use', '=', 'purchase')]):
            match = WITHHOLDING_NAME_RE.search(tax.name or '')
            vals = {}
            if match and not tax.bd_is_withholding:
                vals['bd_is_withholding'] = True
            if (match or tax.bd_is_withholding) and not tax.bd_withholding_type:
                kind = match.group(1).upper() if match else ''
                vals['bd_withholding_type'] = 'vds' if kind == 'VDS' else 'tds'
            if vals:
                tax.write(vals)
        withholding = Tax.search(
            [('type_tax_use', '=', 'purchase'), ('bd_is_withholding', '=', True)])
        if withholding:
            moves = self.env['account.move.line'].sudo().search([
                ('tax_ids', 'in', withholding.ids),
            ]).move_id
            moves._compute_bd_wht_amounts()

    def _bd_fix_withholding_repartition(self):
        """Withholding taxes must never book into Inventory Valuation.

        Earlier setups pointed TDS/VDS taxes at the stock account (105000),
        like the absorbed VAT. Re-point such tax repartition lines to the
        VDS / TDS payable account usable by the tax's own company (branch /
        multi-company safe, see res.company._bd_wht_payable_account), so
        credit notes and any standard use of these taxes land on the right
        liability. A tax that cannot be fixed is logged and skipped: this
        never blocks a module install / upgrade. Idempotent.
        """
        Tax = self.sudo().with_context(active_test=False)
        for tax in Tax.search([('type_tax_use', '=', 'purchase'),
                               ('bd_is_withholding', '=', True)]):
            company = tax.company_id
            target = company._bd_wht_payable_account(tax._bd_wht_kind())
            if not target:
                continue
            reps = (tax.invoice_repartition_line_ids | tax.refund_repartition_line_ids).filtered(
                lambda r: r.repartition_type == 'tax' and r.account_id != target and (
                    not r.account_id or not r.account_id.account_type.startswith('liability')))
            if not reps:
                continue
            try:
                with self.env.cr.savepoint():
                    reps.with_company(company).sudo().write({'account_id': target.id})
            except Exception as e:  # noqa: BLE001 - never block an upgrade
                _logger.warning(
                    "secret_vat_tax: could not re-point withholding tax %s (%s, company %s): %s",
                    tax.id, tax.name, company.name, e)
