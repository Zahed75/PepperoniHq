from odoo import api, fields, models


class CustomVatWizard(models.TransientModel):
    """Wizard for the Absorbed VAT Report.

    Extracts base and tax amounts directly from ``account.move.line``,
    bypassing tax grids / tax reports, so taxes booked into the Inventory
    Valuation account are still visible for VAT filing purposes.
    """

    _name = 'l10n_bd.custom.vat.wizard'
    _description = 'Absorbed VAT Report Wizard'

    date_from = fields.Date(
        string='Start Date', required=True,
        default=lambda self: fields.Date.today().replace(day=1))
    date_to = fields.Date(
        string='End Date', required=True,
        default=fields.Date.today)
    tax_ids = fields.Many2many(
        comodel_name='account.tax',
        relation='l10n_bd_vat_wizard_tax_rel',
        column1='wizard_id', column2='tax_id',
        string='Purchase Taxes', required=True,
        domain="[('type_tax_use', '=', 'purchase')]",
        help="Only purchase taxes applied on vendor bills are selectable.")
    line_ids = fields.One2many(
        comodel_name='l10n_bd.custom.vat.line',
        inverse_name='wizard_id', string='Report Lines')
    result_ready = fields.Boolean(
        string='Results Ready', readonly=True,
        help="Technical field used to show the results table in the form view.")

    # ------------------------------------------------------------------
    # Core data extraction
    # ------------------------------------------------------------------
    def _get_report_lines(self):
        """Build grouped report lines from ``account.move.line``.

        :return: list of dicts with keys date, bill, vendor, base, tax, total
        """
        self.ensure_one()
        aml = self.env['account.move.line'].sudo()
        # Match by tax NAME so the report works across multi-company setups:
        # every company has its own copy of "Purchase VAT 15%".
        tax_names = list(set(self.tax_ids.mapped('name')))
        tax_amounts = {t.name: t.amount for t in self.tax_ids}
        common_domain = [
            ('move_id.move_type', '=', 'in_invoice'),
            ('move_id.state', '=', 'posted'),
            ('move_id.date', '>=', self.date_from),
            ('move_id.date', '<=', self.date_to),
            ('company_id', 'in', self.env.companies.ids),
        ]

        # -- Base amount: product lines tagged with the selected taxes ----
        base_lines = aml.search(common_domain + [
            ('display_type', '=', 'product'),
            ('tax_ids.name', 'in', tax_names),
        ])

        # -- Tax amount ----------------------------------------------------
        # Separate tax journal lines normally hold the amount. Absorbed taxes
        # are merged into the product line at posting (secret_vat_tax), so for
        # those the amount is derived from the tax rate and the base.
        tax_lines = aml.search(common_domain + [
            ('tax_line_id.name', 'in', tax_names),
        ])

        # Aggregate per vendor bill
        moves = {}
        for line in base_lines:
            move = line.move_id
            entry = moves.setdefault(move, {'base': 0.0, 'tax': 0.0})
            # price_subtotal is always positive on the product line,
            # regardless of the bill's sign conventions.
            entry['base'] += line.price_subtotal
        existing_tax = {}
        for line in tax_lines:
            # Tax lines sit on the debit side of a vendor bill (balance > 0);
            # abs() keeps the report correct even for reversed entries.
            existing_tax.setdefault(line.move_id, {})
            existing_tax[line.move_id][line.tax_line_id.name] = existing_tax[line.move_id].get(line.tax_line_id.name, 0.0) + abs(line.balance)
        for move, entry in moves.items():
            for name in tax_names:
                if existing_tax.get(move, {}).get(name):
                    entry['tax'] += existing_tax[move][name]
                else:
                    # Absorbed (merged) tax: base x rate
                    base = sum(
                        l.price_subtotal for l in move.invoice_line_ids
                        if name in l.tax_ids.mapped('name'))
                    entry['tax'] += base * tax_amounts[name] / 100

        lines = []
        for move in moves:
            data = moves[move]
            lines.append({
                'date': move.date,
                'bill': move.name or move.ref or '',
                'vendor': move.partner_id.name or '',
                'base': data['base'],
                'tax': data['tax'],
                'total': data['base'] + data['tax'],
            })
        lines.sort(key=lambda l: (l['date'], l['bill']))
        return lines

    def _prepare_result_lines(self):
        """Create transient lines so the result can be shown / printed."""
        self.ensure_one()
        self.line_ids.unlink()
        vals = [dict(wizard_id=self.id, **line) for line in self._get_report_lines()]
        if vals:
            self.env['l10n_bd.custom.vat.line'].create(vals)
        self.result_ready = True

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------
    def action_view_screen(self):
        """Compute the report and redisplay the wizard with its results."""
        self._prepare_result_lines()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'l10n_bd.custom.vat.wizard',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_print_pdf(self):
        """Compute the report and render the QWeb PDF."""
        self._prepare_result_lines()
        return self.env.ref(
            'secret_vat_tax.action_report_absorbed_vat'
        ).report_action(self)


class CustomVatLine(models.TransientModel):
    """One grouped result row: base + tax amounts of a single vendor bill."""

    _name = 'l10n_bd.custom.vat.line'
    _description = 'Absorbed VAT Report Line'

    wizard_id = fields.Many2one(
        comodel_name='l10n_bd.custom.vat.wizard',
        string='Wizard', required=True, ondelete='cascade')
    date = fields.Date(string='Bill Date', readonly=True)
    bill = fields.Char(string='Bill Reference', readonly=True)
    vendor = fields.Char(string='Vendor', readonly=True)
    base = fields.Monetary(string='Base Amount', readonly=True)
    tax = fields.Monetary(string='Tax Amount', readonly=True)
    total = fields.Monetary(string='Total Amount', readonly=True)
    currency_id = fields.Many2one(
        comodel_name='res.currency', string='Currency',
        compute='_compute_currency_id', compute_sudo=True)

    @api.depends('wizard_id')
    def _compute_currency_id(self):
        for line in self:
            line.currency_id = self.env.company.currency_id
