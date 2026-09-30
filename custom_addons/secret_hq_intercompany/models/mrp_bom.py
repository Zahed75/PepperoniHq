import logging

from odoo import api, models
from odoo.fields import Domain

_logger = logging.getLogger(__name__)


def _uom_root(uom):
    return uom.parent_path.split("/")[0] if uom and uom.parent_path else ""


class MrpBom(models.Model):
    _inherit = "mrp.bom"

    def _bom_find_domain(self, products, picking_type=None, company_id=False, bom_type=False):
        """Allow branch outlets to use their parent company's BoMs.

        Standard Odoo matches BoMs with company_id in [False, company].  The
        outlet companies are branches of 'Master - Pepperoni Ltd', where the
        kit/production BoMs live, so a POS sale or manufacturing order in an
        outlet found NO BoM and kit ingredients were never consumed.  Branches
        may legitimately use parent-company records (check_company semantics),
        so the company clause becomes parent_of.
        """
        company_id = company_id or self.env.context.get("company_id")
        company = self.env["res.company"].sudo().browse(company_id) if company_id else None
        if not company or not company.exists() or not company.parent_id:
            return super()._bom_find_domain(
                products, picking_type=picking_type, company_id=company_id, bom_type=bom_type)
        domain = (
            Domain("product_id", "in", products.ids)
            | (Domain("product_id", "=", False)
               & Domain("product_tmpl_id", "in", products.product_tmpl_id.ids))
        ) & Domain("active", "=", True)
        domain &= Domain("company_id", "=", False) | Domain("company_id", "parent_of", company.id)
        if picking_type:
            domain &= Domain("picking_type_id", "in", [picking_type.id, False])
        if bom_type:
            domain &= Domain("type", "=", bom_type)
        return domain

    @api.model_create_multi
    def create(self, vals_list):
        boms = super().create(vals_list)
        if not self.env.context.get("secret_uom_fix"):
            boms._secret_fix_bom_uom()
        return boms

    def write(self, vals):
        res = super().write(vals)
        if ({"product_tmpl_id", "product_id", "product_uom_id"} & set(vals)
                and not self.env.context.get("secret_uom_fix")):
            self._secret_fix_bom_uom()
        return res

    def _secret_fix_bom_uom(self):
        """Align the BoM UoM with the product's UoM when they are incompatible.

        A BoM whose UoM belongs to another UoM family than the product (e.g.
        'ml' on a product in Units) breaks stock consumption and shows 'Not
        Available' in manufacturing orders.  The quantity number is considered
        correct; only the unit is wrong.
        """
        for bom in self:
            product_uom = bom.product_tmpl_id.uom_id
            if product_uom and bom.product_uom_id and _uom_root(product_uom) != _uom_root(bom.product_uom_id):
                _logger.warning(
                    "BoM %s (product %s): BoM UoM %s incompatible with product UoM %s; fixed.",
                    bom.id, bom.product_tmpl_id.display_name,
                    bom.product_uom_id.name, product_uom.name)
                bom.with_context(secret_uom_fix=True).product_uom_id = product_uom.id


class MrpBomLine(models.Model):
    _inherit = "mrp.bom.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get("secret_uom_fix"):
            lines._secret_fix_line_uom()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if ({"product_id", "product_uom_id"} & set(vals)
                and not self.env.context.get("secret_uom_fix")):
            self._secret_fix_line_uom()
        return res

    def _secret_fix_line_uom(self):
        """Align the BoM line UoM with the component product's UoM when they
        are incompatible (e.g. FRESH MILK in kg but the line says 'ml').
        Component quantities in a foreign UoM family cannot be converted and
        break forecast/availability on manufacturing orders."""
        for line in self:
            product_uom = line.product_id.uom_id
            if product_uom and line.product_uom_id and _uom_root(product_uom) != _uom_root(line.product_uom_id):
                _logger.warning(
                    "BoM line %s (BoM %s, component %s): line UoM %s incompatible with "
                    "product UoM %s; fixed.",
                    line.id, line.bom_id.id, line.product_id.display_name,
                    line.product_uom_id.name, product_uom.name)
                line.with_context(secret_uom_fix=True).product_uom_id = product_uom.id
