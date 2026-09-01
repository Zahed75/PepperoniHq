from odoo import models
from odoo.tools import SQL


class AccountReport(models.Model):
    _inherit = "account.report"

    def _compute_formula_batch_with_engine_tax_tags(
        self, options, date_scope, formulas_dict, current_groupby, next_groupby,
        offset=0, limit=None, warnings=None,
    ):
        """Override to avoid a psycopg2 syntax error when no tax tags are found.

        The standard implementation builds a SQL query with
        `aml_tag.account_account_tag_id IN %(tag_ids)s`. When tag_ids is an
        empty tuple, the query becomes `IN ()` which is invalid SQL and crashes
        the Tax Report.

        This happens on databases where tax grid expressions reference tax tags
        that do not exist. Instead of crashing, we return zero balances so the
        report renders normally.
        """
        all_expressions = self.env["account.report.expression"]
        for expressions in formulas_dict.values():
            all_expressions |= expressions
        tags = all_expressions._get_matching_tags()

        if not tags:
            return {
                (formula_str.lstrip("-"), formula_expr): [] if current_groupby else {"result": 0, "has_sublines": False}
                for formula_str, formula_expr in formulas_dict.items()
            }

        return super()._compute_formula_batch_with_engine_tax_tags(
            options, date_scope, formulas_dict, current_groupby, next_groupby,
            offset=offset, limit=limit, warnings=warnings,
        )
