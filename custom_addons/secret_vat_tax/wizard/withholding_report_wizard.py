from odoo import _, api, fields, models
from odoo.exceptions import UserError

REPORT_TYPES = [
    ('settlement', 'Bill Settlement Register (VAT, VDS & TDS)'),
    ('vds', 'VDS Register'),
    ('tds', 'TDS Register'),
]

ACTIONS = {
    'settlement': 'secret_vat_tax.action_bd_settlement_register',
    'vds': 'secret_vat_tax.action_bd_vds_register',
    'tds': 'secret_vat_tax.action_bd_tds_register',
}


class BdWithholdingReportWizard(models.TransientModel):
    _name = 'bd.wht.report.wizard'
    _description = 'BD VAT / VDS / TDS Register'

    report_type = fields.Selection(
        REPORT_TYPES, string='Report', required=True, default='settlement')
    date_from = fields.Date(
        string='Start Date', required=True,
        default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(
        string='End Date', required=True,
        default=lambda self: fields.Date.context_today(self))
    partner_ids = fields.Many2many(
        'res.partner', 'bd_wht_report_wizard_partner_rel', 'wizard_id', 'partner_id',
        string='Vendors', help="Leave empty for all vendors.")
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from > wizard.date_to:
                raise UserError(_("The start date must be before the end date."))

    def _get_domain(self):
        self.ensure_one()
        domain = [
            ('move_type', 'in', ('in_invoice', 'in_refund')),
            ('state', '=', 'posted'),
            ('company_id', '=', self.company_id.id),
            ('date', '>=', self.date_from),
            ('date', '<=', self.date_to),
        ]
        if self.report_type == 'vds':
            domain.append(('bd_vds_amount', '!=', 0))
        elif self.report_type == 'tds':
            domain.append(('bd_tds_amount', '!=', 0))
        if self.partner_ids:
            domain.append(('commercial_partner_id', 'in',
                           self.partner_ids.commercial_partner_id.ids))
        return domain

    def _get_bills(self):
        return self.env['account.move'].search(self._get_domain(), order='date, name')

    def _get_totals(self, bills):
        keys = ('bd_wht_gross', 'bd_wht_base', 'bd_vds_amount', 'bd_tds_amount',
                'bd_vendor_payable', 'amount_residual')
        # Credit notes net out: they count negative in every total.
        totals = dict.fromkeys(keys, 0.0)
        company_currency = self.company_id.currency_id
        for bill in bills:
            # Convert foreign-currency bills at their own rate so the totals
            # are always in company currency.
            rate = 1.0
            if bill.currency_id != company_currency and bill.invoice_currency_rate:
                rate = bill.invoice_currency_rate
            sign = -1.0 if bill.move_type == 'in_refund' else 1.0
            for key in keys:
                totals[key] += sign * bill[key] / rate
        return {key: company_currency.round(value) for key, value in totals.items()}

    def _get_title(self):
        return dict(REPORT_TYPES)[self.report_type]

    def action_view_screen(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(ACTIONS[self.report_type])
        action['domain'] = self._get_domain()
        action['display_name'] = _("%(title)s: %(start)s to %(end)s",
                                   title=self._get_title(),
                                   start=self.date_from, end=self.date_to)
        action['context'] = {'create': False}
        return action

    def action_print_pdf(self):
        self.ensure_one()
        if not self._get_bills():
            raise UserError(_("No posted vendor bills or credit notes match these filters."))
        return self.env.ref('secret_vat_tax.action_report_bd_wht_register').report_action(self)
