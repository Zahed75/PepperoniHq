import re

from odoo import models


class AccountTax(models.Model):
    _inherit = 'account.tax'

    # Bangladesh NBR tax-report tag codes, keyed by the rate suffix used in
    # the tax name ('Purchase VAT 15%' -> P_15, 'Sales VAT 7.5%' -> S_75).
    _BD_VAT_RATES = {
        '0': '0', '2': '2', '4.5': '45', '5': '5', '7.5': '75', '10': '10', '15': '15',
    }

    def _secret_vat_bd_report_code(self):
        """'P_15' / 'S_75' style NBR code for this tax, or False."""
        self.ensure_one()
        name = (self.name or '').strip()
        for suffix, code in self._BD_VAT_RATES.items():
            if self.type_tax_use == 'purchase' and name == f'Purchase VAT {suffix}%':
                return f'P_{code}'
            if self.type_tax_use == 'sale' and name == f'Sales VAT {suffix}%':
                return f'S_{code}'
        return False

    def _secret_vat_setup_bd_tax_grids(self):
        """Attach BD tax-report tags to the VAT taxes and retro-tag journal
        items, so the standard Tax Report (BD) shows the purchases even
        though no tags existed before (taxes were imported from a
        spreadsheet, not from the l10n_bd chart template).

        Odoo 19 tag model: tag records carry NO sign in their name ('P_15
        Base'); the +/- sign lives in the report expression formula
        (balance_negate) and refunds net automatically through their
        negative balances on the SAME tag. The report engine matches tags
        by (name, country) — anything else stays invisible to it.

        Purchase VAT is RECOVERABLE input VAT: the tax repartition points at
        the company's VAT Input / Rebate account (103006), never at the
        inventory valuation account, so stock is always valued at the net
        purchase price.  This function also migrates the legacy signed tags
        ('+P_15 Base' / '-P_15 Base') created by earlier versions of this
        module into the sign-less model. Idempotent — safe to re-run.
        """
        bd = self.env.ref('base.bd', raise_if_not_found=False)
        self._secret_vat_merge_legacy_signed_tags(bd)
        Account = self.env['account.account'].sudo()

        def vat_input_account_for(company):
            """The company's VAT Input / Rebate account: by code (103006)
            where the chart stores one, else by name, walking the company
            chain so branch companies use the parent's account."""
            chain_ids = (company.parent_ids | company).ids
            acc = False
            for cid in chain_ids:
                acc = Account.with_company(cid).search([
                    ('code', '=', '103006'),
                    ('company_ids', 'in', chain_ids),
                ], limit=1, order='id')
                if acc:
                    break
            if not acc:
                acc = Account.search([
                    ('name', 'ilike', 'VAT Input'),
                    ('company_ids', 'in', chain_ids),
                ], limit=1, order='id')
            return acc
        Tag = self.env['account.account.tag'].sudo()
        tag_cache = {}

        def get_tag(name):
            if name not in tag_cache:
                existing = Tag.search([
                    ('name', '=', name), ('applicability', '=', 'taxes'),
                    ('country_id', '=', bd.id if bd else False),
                ], limit=1)
                tag_cache[name] = existing or Tag.create({
                    'name': name,
                    'applicability': 'taxes',
                    'country_id': bd.id if bd else False,
                })
            return tag_cache[name]

        AML = self.env['account.move.line']
        legacy_re = re.compile(r'^[+-][PS]_')
        for tax in self.search([('type_tax_use', 'in', ('purchase', 'sale'))]):
            code = tax._secret_vat_bd_report_code()
            if not code:
                continue
            base_tag = get_tag(f'{code} Base')
            tax_tag = get_tag(f'{code} Tax')
            # Purchase VAT is recoverable input VAT: book the tax on the
            # company's VAT Input / Rebate account at every rate, never on
            # the inventory valuation account, so stock is valued at the net
            # purchase price. Sales taxes and withholding taxes keep their
            # own accounts.
            if code.startswith('P_'):
                vat_account = vat_input_account_for(tax.company_id)
                if vat_account:
                    for repartition in tax.invoice_repartition_line_ids | tax.refund_repartition_line_ids:
                        if (repartition.repartition_type == 'tax'
                                and repartition.account_id != vat_account):
                            # check_company: write from the tax's own company
                            rep = repartition.with_company(tax.company_id).sudo()
                            try:
                                with self.env.cr.savepoint():
                                    rep.account_id = vat_account
                            except Exception:  # noqa: BLE001 - never block install
                                pass
            # Both invoice and refund repartition lines carry the SAME
            # sign-less tag; credit-note balances net automatically.
            for repartition in tax.invoice_repartition_line_ids | tax.refund_repartition_line_ids:
                label = 'Tax' if repartition.repartition_type == 'tax' else 'Base'
                wanted = tax_tag if label == 'Tax' else base_tag
                legacy = repartition.tag_ids.filtered(lambda t: legacy_re.match(t.name or ''))
                if legacy:
                    repartition.tag_ids = [(3, t.id) for t in legacy]
                if wanted not in repartition.tag_ids:
                    repartition.tag_ids = [(4, wanted.id)]
            # Retro-tag journal items: tax tags are normally stamped on the
            # move lines when the tax lines are generated, so items created
            # before this setup (draft or already posted) would otherwise
            # stay invisible to the report.
            for line in AML.search([
                ('parent_state', 'in', ('posted', 'draft')),
                ('tax_ids', 'in', [tax.id]),
            ]):
                legacy = line.tax_tag_ids.filtered(lambda t: legacy_re.match(t.name or ''))
                if legacy:
                    line.tax_tag_ids = [(3, t.id) for t in legacy]
                if base_tag not in line.tax_tag_ids:
                    line.tax_tag_ids = [(4, base_tag.id)]
            for line in AML.search([
                ('parent_state', 'in', ('posted', 'draft')),
                ('tax_line_id', '=', tax.id),
            ]):
                legacy = line.tax_tag_ids.filtered(lambda t: legacy_re.match(t.name or ''))
                if legacy:
                    line.tax_tag_ids = [(3, t.id) for t in legacy]
                if tax_tag not in line.tax_tag_ids:
                    line.tax_tag_ids = [(4, tax_tag.id)]

    def _secret_vat_merge_legacy_signed_tags(self, bd):
        """Merge legacy '+P_15 Base' / '-P_15 Base' tag pairs (early versions
        of this module) into the sign-less Odoo 19 model: one tag named
        'P_15 Base' per country, shared by invoice and refund repartition
        lines. Relations on journal items and repartition lines are
        re-pointed, then the signed tags are removed. Idempotent.
        """
        Tag = self.env['account.account.tag'].sudo()
        signed = re.compile(r'^[+-][PS]_')
        legacy = Tag.search([('applicability', '=', 'taxes')]).filtered(
            lambda t: signed.match(t.name or ''))
        if not legacy:
            return
        country = bd.id if bd else False
        rel_specs = (
            ('account_account_tag_account_move_line_rel', 'account_move_line_id'),
            ('account_account_tag_account_tax_repartition_line_rel', 'account_tax_repartition_line_id'),
        )
        for tag in legacy:
            plain = (tag.name or '')[1:]
            target = Tag.search([
                ('name', '=', plain), ('applicability', '=', 'taxes'),
                ('country_id', '=', country),
            ], limit=1)
            if target and target != tag:
                # Re-point every relation to the sign-less tag, then drop
                # the legacy one.
                for rel, id_col in rel_specs:
                    self.env.cr.execute(f"""
                        INSERT INTO {rel} (account_account_tag_id, {id_col})
                        SELECT %s, {id_col}
                        FROM {rel} WHERE account_account_tag_id = %s
                        ON CONFLICT DO NOTHING
                    """, (target.id, tag.id))
                    self.env.cr.execute(f"""
                        DELETE FROM {rel} WHERE account_account_tag_id = %s
                    """, (tag.id,))
                tag.unlink()
            else:
                # No sign-less counterpart yet: rename in place.
                tag.name = plain
                tag.country_id = country
