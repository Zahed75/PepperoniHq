import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def _select_income_account(env, company):
    """Return the best active income account for a product category."""
    Account = env["account.account"].with_company(company)
    # Prefer a real revenue/sales account over the clearing account.
    for keyword in ("Revenue", "Sales", "Income"):
        acc = Account.search(
            [
                ("account_type", "=", "income"),
                ("active", "=", True),
                ("name", "ilike", keyword),
            ],
            limit=1,
            order="code",
        )
        if acc:
            return acc
    # Fallback to the company's default income account.
    return company.income_account_id


def _select_expense_account(env, company):
    """Return the best active COGS account for a product category."""
    Account = env["account.account"].with_company(company)
    acc = Account.search(
        [
            ("account_type", "=", "expense_direct_cost"),
            ("active", "=", True),
            ("name", "ilike", "Cost of Goods"),
        ],
        limit=1,
        order="code",
    )
    if acc:
        return acc
    acc = Account.search(
        [
            ("account_type", "=", "expense_direct_cost"),
            ("active", "=", True),
        ],
        limit=1,
        order="code",
    )
    if acc:
        return acc
    # Fallback to the company's default expense account.
    return company.expense_account_id


def _post_init_setup_categories(env):
    """Set FIFO + automated valuation + per-company accounts on MRP categories."""
    categories = env["product.category"].search(
        [("name", "in", ["Raw Materials", "Semi-Finished Goods", "Finished Goods"])]
    )
    if not categories:
        _logger.warning("Manufacturing categories not found; skipping property setup.")
        return

    category_fields = set(env["product.category"]._fields.keys())
    companies = env["res.company"].search([])

    for company in companies:
        income = _select_income_account(env, company)
        expense = _select_expense_account(env, company)
        valuation = company.account_stock_valuation_id

        required = [income, expense, valuation]
        if not all(required):
            # Some companies (e.g. the demo "My Company") may not have a chart
            # of accounts installed.  That is expected on SH dev databases; do
            # not spam the build logs.
            _logger.info(
                "Skipping MRP category setup for company %s: no chart of accounts accounts available.",
                company.name,
            )
            continue

        vals = {
            "property_cost_method": "fifo",
            "property_valuation": "real_time",
        }
        if "property_account_income_categ_id" in category_fields:
            vals["property_account_income_categ_id"] = income.id
        if "property_account_expense_categ_id" in category_fields:
            vals["property_account_expense_categ_id"] = expense.id
        if "property_stock_valuation_account_id" in category_fields:
            vals["property_stock_valuation_account_id"] = valuation.id

        for cat in categories:
            cat.with_company(company).write(vals)

        _logger.info(
            "Configured MRP categories for company %s using income=%s expense=%s.",
            company.name,
            income.code,
            expense.code,
        )
