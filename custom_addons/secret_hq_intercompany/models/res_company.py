import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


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
    def _ensure_pos_product_accounts(self):
        """Assign default income and expense accounts to products missing them.

        After a COA re-import or database restore, many shared product templates
        end up with empty property_account_income_id / property_account_expense_id.
        POS orders then fail with "Please define income account for this product"
        and sessions cannot be closed because stock moves have no expense account.

        This method:
          1. Sets category default income/expense accounts so new products inherit
             correct accounts.
          2. Fills income/expense accounts on POS-enabled products.
          3. Fills expense accounts on storable real-time products (raw materials,
             ingredients, packaging) that are sold through POS combos/BOMs.
        Classification is based on the POS category, product category, or product
        name, falling back to food accounts.
        """
        Account = self.env["account.account"]
        Template = self.env["product.template"]
        Category = self.env["product.category"]

        # These fields only exist when point_of_sale is installed.  Without that
        # module there are no POS-enabled products to fix.
        template_fields = set(Template._fields.keys())
        if "available_in_pos" not in template_fields:
            _logger.info("point_of_sale not installed; skipping POS product account setup.")
            return
        has_pos_categ = "pos_categ_ids" in template_fields

        beverage_income = "401002"
        food_income = "401003"
        retail_income = "401004"
        beverage_expense = "501002"
        food_expense = "501001"
        retail_expense = "501004"
        all_codes = {beverage_income, food_income, retail_income, beverage_expense, food_expense, retail_expense}

        beverage_keywords = (
            "beverage", "ice-cream", "coffee", "soft drinks", "hot chocolate",
            "frappuccino", "iced drinks", "iced tea", "tea", "mojito", "lemonade",
            "milkshake", "smoothie", "water",
        )
        retail_keywords = (
            "add-ons", "add-ons & charges", "packaged retail", "new year",
            "free items", "corporate packages", "vouchers", "general",
            "gift card", "merchandise", "napkin", "tissue", "cup", "lid",
            "banner", "spray", "toper", "foil", "packaging", "supplies", "accessories",
        )

        companies = self.search([("chart_template", "!=", False)])

        def _account_for_code(company, code):
            account_type = "income" if code.startswith("4") else "expense_direct_cost"
            return Account.with_company(company).search([
                ("code", "=", code),
                ("account_type", "=", account_type),
            ], limit=1)

        # Cache accounts per company.
        account_cache = {}
        for company in companies:
            account_cache[company.id] = {
                beverage_income: _account_for_code(company, beverage_income),
                food_income: _account_for_code(company, food_income),
                retail_income: _account_for_code(company, retail_income),
                beverage_expense: _account_for_code(company, beverage_expense),
                food_expense: _account_for_code(company, food_expense),
                retail_expense: _account_for_code(company, retail_expense),
            }

        def _codes_for_name(name):
            name = (name or "").lower()
            if any(kw in name for kw in beverage_keywords):
                return beverage_income, beverage_expense
            if any(kw in name for kw in retail_keywords):
                return retail_income, retail_expense
            return food_income, food_expense

        def _codes_for_template(tmpl):
            # Prefer POS category, then product category, then product name.
            if has_pos_categ and tmpl.pos_categ_ids:
                return _codes_for_name(tmpl.pos_categ_ids[0].name)
            if tmpl.categ_id:
                return _codes_for_name(tmpl.categ_id.name)
            return _codes_for_name(tmpl.name)

        # Learn category->account mapping from products that already have accounts.
        existing_income = {}
        existing_expense = {}
        for prop_field, mapping in (
            ("property_account_income_id", existing_income),
            ("property_account_expense_id", existing_expense),
        ):
            existing_templates = Template.search([
                ("available_in_pos", "=", True),
                (prop_field, "!=", False),
            ])
            for tmpl in existing_templates:
                for categ in tmpl.pos_categ_ids:
                    for company in companies:
                        acc = tmpl.with_company(company)[prop_field]
                        if acc:
                            mapping[(company.id, categ.id)] = acc

        # 1. Category defaults.
        for categ in Category.search([]):
            income_code, expense_code = _codes_for_name(categ.name)
            for company in companies:
                cache = account_cache[company.id]
                categ_with_company = categ.with_company(company)
                if not categ_with_company.property_account_income_categ_id:
                    acc = cache.get(income_code)
                    if acc:
                        categ_with_company.property_account_income_categ_id = acc
                if not categ_with_company.property_account_expense_categ_id:
                    acc = cache.get(expense_code)
                    if acc:
                        categ_with_company.property_account_expense_categ_id = acc

        # 2. POS-enabled products.
        missing_templates = Template.search([
            ("available_in_pos", "=", True),
            "|",
            ("property_account_income_id", "=", False),
            ("property_account_expense_id", "=", False),
        ])
        for tmpl in missing_templates:
            income_code, expense_code = _codes_for_template(tmpl)
            for company in companies:
                cache = account_cache[company.id]
                # Income
                if not tmpl.with_company(company).property_account_income_id:
                    existing = existing_income.get((company.id, tmpl.pos_categ_ids[:1].id))
                    acc = existing or cache.get(income_code)
                    if acc:
                        tmpl.with_company(company).property_account_income_id = acc
                # Expense (COGS)
                if not tmpl.with_company(company).property_account_expense_id:
                    existing = existing_expense.get((company.id, tmpl.pos_categ_ids[:1].id))
                    acc = existing or cache.get(expense_code)
                    if acc:
                        tmpl.with_company(company).property_account_expense_id = acc

        # 3. Storable real-time products missing expense accounts.  These are
        # often raw materials / ingredients / packaging used in POS combos or BOMs
        # and are not themselves available_in_pos, but their stock moves generate
        # COGS entries during session closing.
        storable_templates = Template.search([
            ("is_storable", "=", True),
            ("valuation", "=", "real_time"),
            ("property_account_expense_id", "=", False),
        ])
        for tmpl in storable_templates:
            income_code, expense_code = _codes_for_template(tmpl)
            for company in companies:
                cache = account_cache[company.id]
                if not tmpl.with_company(company).property_account_expense_id:
                    acc = cache.get(expense_code)
                    if acc:
                        tmpl.with_company(company).property_account_expense_id = acc
                # Income too, in case the product is ever sold directly.
                if not tmpl.with_company(company).property_account_income_id:
                    acc = cache.get(income_code)
                    if acc:
                        tmpl.with_company(company).property_account_income_id = acc

    @api.model
    def _get_chain_account(self, company, code, acc_type):
        """Find an account usable by `company`, walking up the company chain.

        Outlet companies are branches of the master company and usually have
        no own chart of accounts; their receivable/payable accounts live on
        the parent.  `code` is matched first (codes are company-dependent in
        Odoo 19, so the lookup runs in each chain company's context), then any
        account of the right type is used as fallback.
        """
        Account = self.env["account.account"].sudo()
        chain_ids = (company.parent_ids | company).ids
        acc = False
        for cid in chain_ids:
            acc = Account.with_company(cid).search([
                ("code", "=", code),
                ("account_type", "=", acc_type),
                ("company_ids", "in", chain_ids),
            ], limit=1, order="id")
            if acc:
                break
        if not acc:
            acc = Account.search([
                ("account_type", "=", acc_type),
                ("company_ids", "in", chain_ids),
            ], limit=1, order="id")
        return acc

    @api.model
    def _ensure_partner_receivable_payable(self):
        """Assign default AR/AP accounts to commercial partners missing them.

        Missing receivable/payable accounts cause "Missing required fields"
        errors whenever a contact is created or used on invoices, payments or
        POS orders.  Every company (including the 14 outlet branches) gets:

          1. an ir.default fallback for res.partner's receivable/payable
             properties (102001 Account Receivable / 201001 Account Payable,
             or the closest account of that type in the company chain), so
             NEW customers work with just a name and phone number, and
          2. the company-level default POS receivable account, so POS orders
             and session closing never miss a receivable account, and
          3. explicit per-company values on existing partners that have none.
        """
        IrDefault = self.env["ir.default"].sudo()
        Partner = self.env["res.partner"].sudo()

        companies = self.search([])
        account_cache = {}
        for company in companies:
            ar_acc = self._get_chain_account(company, "102001", "asset_receivable")
            ap_acc = self._get_chain_account(company, "201001", "liability_payable")
            if not ar_acc or not ap_acc:
                # Info level: this helper also runs from a recurring cron, and
                # companies without a chart of accounts (test/demo) are a
                # legitimate, persistent state — not a build warning.
                _logger.info(
                    "No AR/AP account found for company %s; partner defaults skipped.",
                    company.name,
                )
                continue
            account_cache[company.id] = {"ar": ar_acc, "ap": ap_acc}
            IrDefault.set(
                "res.partner", "property_account_receivable_id", ar_acc.id,
                company_id=company.id)
            IrDefault.set(
                "res.partner", "property_account_payable_id", ap_acc.id,
                company_id=company.id)
            if ("account_default_pos_receivable_account_id" in company._fields
                    and not company.account_default_pos_receivable_account_id):
                company.account_default_pos_receivable_account_id = ar_acc

        partners = Partner.search([
            "|",
            ("is_company", "=", True),
            ("parent_id", "=", False),
            "|",
            ("property_account_receivable_id", "=", False),
            ("property_account_payable_id", "=", False),
        ])
        for partner in partners:
            for company in companies:
                cache = account_cache.get(company.id)
                if not cache:
                    continue
                partner_c = partner.with_company(company)
                if not partner_c.property_account_receivable_id:
                    partner_c.property_account_receivable_id = cache["ar"]
                if not partner_c.property_account_payable_id:
                    partner_c.property_account_payable_id = cache["ap"]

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

        # 1. Fix missing income accounts on POS products and AR/AP on partners.
        # These properties are required for POS orders and session closing, and
        # they are frequently lost after COA re-imports or database restores.
        self._ensure_pos_product_accounts()
        self._ensure_partner_receivable_payable()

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

            # 2. Default POS receivable account (required to close POS sessions)
            if company.chart_template and not company.account_default_pos_receivable_account_id:
                ar_account = self.env["account.account"].with_company(company).search([
                    ("code", "=", "102001"),
                    ("account_type", "=", "asset_receivable"),
                ], limit=1)
                if ar_account:
                    company.account_default_pos_receivable_account_id = ar_account

            # 3. Intercompany purchase journal (required when intercompany bills enabled)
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

        # 3. POS payment methods (only when point_of_sale is installed).
        if "pos.config" not in self.env:
            return True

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
