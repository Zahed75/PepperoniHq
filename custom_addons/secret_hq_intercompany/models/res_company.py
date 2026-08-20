from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    intercompany_vendor_partner_id = fields.Many2one(
        "res.partner",
        string="Intercompany Vendor Contact",
        default=lambda self: self.partner_id,
        help=(
            "The contact that other companies select as the vendor when they purchase from this company. "
            "Odoo's intercompany rules will treat this contact as the company itself, so a sales order is "
            "generated automatically. If left empty, the company partner is used."
        ),
    )

    # Force the sync flag on by default so that validating a parent-company
    # delivery automatically fills the matching outlet receipt with the same
    # quantity (and lots). Without this, the outlet receipt is created with a
    # zero done quantity and the user cannot validate it.
    intercompany_sync_delivery_receipt = fields.Boolean(default=True)

    @api.model
    def _find_company_from_partner(self, partner_id):
        """Return the company represented by the given partner.

        Standard Odoo only recognises a partner as a company when the company
        partner is an ancestor of the partner (parent_of).  We also recognise an
        explicit vendor contact configured on the company, so that a standalone
        partner such as "Master - Pepperoni Ltd" can still trigger the
        intercompany sales order creation.

        As a last resort we match by name so vendor contacts like
        "Master - Pepperoni Ltd" are linked to the "Pepperoni Ltd." company.
        """
        if not partner_id:
            return False
        partner = self.env["res.partner"].sudo().browse(partner_id)
        if not partner.exists():
            return False

        # 1) Standard parent_of relationship.
        company = self.sudo().search([("partner_id", "parent_of", partner_id)], limit=1)
        if company:
            return company

        # 2) Explicit vendor contact configured on the company.
        company = self.sudo().search([("intercompany_vendor_partner_id", "=", partner_id)], limit=1)
        if company:
            return company

        # 3) Fallback: match by name.  This covers setups where the vendor partner
        #    record (e.g. "Master - Pepperoni Ltd") is not a child of the company
        #    partner ("Pepperoni Ltd.") but clearly represents the same company.
        #    We normalise punctuation/spacing so "Ltd" and "Ltd." match.
        import re

        def _normalise(name):
            name = (name or "").lower()
            name = re.sub(r"[^a-z0-9]", "", name)
            for suffix in ("ltd", "limited", "llc", "plc", "inc", "co", "company"):
                if name.endswith(suffix):
                    name = name[: -len(suffix)]
            return name

        partner_norm = _normalise(partner.name)
        if partner_norm:
            # Prefer exact normalised match, then containment.
            companies = self.sudo().search([])
            exact = companies.filtered(lambda c: _normalise(c.name) == partner_norm)
            if exact:
                return exact[0]
            for rec in companies:
                company_norm = _normalise(rec.name)
                if not company_norm:
                    continue
                if company_norm in partner_norm or partner_norm in company_norm:
                    return rec
        return False

    @api.model
    def _ensure_company_defaults(self):
        """Create missing journals/payment methods and core configuration values.

        This is a safety net.  When a company chart of accounts is reinstalled,
        a database is restored from another environment, or journals are deleted,
        Odoo's Settings form will refuse to save because several required fields
        become empty.  This method recreates/links the bare minimum.
        """
        import re

        # 0. Ensure UoM decimal precision is high enough for gram/kilogram
        # conversions.  A precision of 2 rounds 1 g -> 0.00 kg and breaks
        # recipes, stock moves, and POS/kitchen operations.
        precision_names = ("Product Unit", "Stock Weight", "Volume")
        for precision in self.env["decimal.precision"].sudo().search([("name", "in", precision_names)]):
            if precision.digits < 4:
                precision.digits = 4

        for company in self.search([]):
            # 1. Tax return journal (required when has_chart_of_accounts is True)
            if company.chart_template:
                tax_journal = self.env["account.journal"].with_company(company).search([
                    ("company_id", "=", company.id),
                    ("type", "=", "general"),
                    "|", "|", "|",
                    ("name", "ilike", "tax return"),
                    ("name", "ilike", "tax_return"),
                    ("code", "ilike", "tax"),
                    ("code", "=", "TAXRET"),
                ], limit=1, order="id desc")
                if not tax_journal:
                    tax_journal = self.env["account.journal"].with_company(company).create({
                        "name": "Tax Return",
                        "code": "TAXRET",
                        "type": "general",
                        "company_id": company.id,
                    })
                company.account_tax_return_journal_id = tax_journal

            # 2. Intercompany purchase journal (required when intercompany bills enabled)
            if company.intercompany_generate_bills_refund and not company.intercompany_purchase_journal_id:
                purchase_journal = self.env["account.journal"].with_company(company).search([
                    ("company_id", "=", company.id),
                    ("type", "=", "purchase"),
                ], limit=1, order="id desc")
                if not purchase_journal:
                    purchase_journal = self.env["account.journal"].with_company(company).create({
                        "name": "Purchase Journal",
                        "code": "PO",
                        "type": "purchase",
                        "company_id": company.id,
                    })
                company.intercompany_purchase_journal_id = purchase_journal

        # 3. POS payment methods (required when pos_company_has_template is True)
        name_map = {
            "bKash": "Bkash",
            "Nagad": "Nagad",
            "SSL Online": "SSL Online",
            "foodpanda": "Foodpanda",
            "PathaoPay": "PathaoPay",
            "TAP": "TAP",
            "UCB": "POS - UCB",
            "PBL": "POS - PBL",
            "EBL": "POS - EBL",
            "City": "POS - City Bank",
            "City Bank": "POS - City Bank",
        }
        configs = self.env["pos.config"].search([("payment_method_ids", "=", False)])
        for config in configs:
            company = config.company_id
            if not company:
                continue
            methods_to_add = []
            for journal in self.env["account.journal"].with_company(company).search([
                ("company_id", "=", company.id),
                ("type", "=", "bank"),
                ("name", "ilike", "POS"),
            ]):
                name = journal.name
                name = re.sub(r"_(?:[A-Z0-9-]+)_Journal$", "", name)
                name = re.sub(r"^POS_", "", name)
                name = name.replace("_", " ").strip()
                method_name = None
                for key, val in name_map.items():
                    if key.lower() in name.lower():
                        method_name = val
                        break
                method_name = method_name or name or journal.name
                existing = self.env["pos.payment.method"].with_company(company).search([
                    ("company_id", "=", company.id),
                    ("name", "=", method_name),
                ], limit=1)
                method = existing or self.env["pos.payment.method"].with_company(company).create({
                    "name": method_name,
                    "journal_id": journal.id,
                    "company_id": company.id,
                })
                methods_to_add.append(method.id)
            cash_journal = self.env["account.journal"].with_company(company).search([
                ("company_id", "=", company.id),
                ("type", "=", "cash"),
                ("name", "ilike", "POS"),
            ], limit=1) or self.env["account.journal"].with_company(company).search([
                ("company_id", "=", company.id),
                ("type", "=", "cash"),
            ], limit=1)
            if cash_journal:
                existing_cash = self.env["pos.payment.method"].with_company(company).search([
                    ("company_id", "=", company.id),
                    ("name", "=", "POS Cash"),
                    ("journal_id", "=", cash_journal.id),
                ], limit=1)
                cash_method = existing_cash or self.env["pos.payment.method"].with_company(company).create({
                    "name": "POS Cash",
                    "journal_id": cash_journal.id,
                    "company_id": company.id,
                })
                methods_to_add.append(cash_method.id)
            if methods_to_add:
                config.payment_method_ids = [(4, m) for m in methods_to_add]

        return True
