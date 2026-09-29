def post_init_hook(env):
    """Create the BD tax-report tags, attach them to the VAT taxes, and
    retro-tag posted journal items so the standard Tax Report (BD) shows
    data. The taxes in this database were imported from a spreadsheet, so
    they never received the tax grids the l10n_bd chart template would
    have set up.

    Also flag existing TDS / VDS / AIT purchase taxes as withholding taxes
    so they are excluded from the VAT-inclusive PO value.
    """
    env['account.tax'].sudo()._secret_vat_setup_bd_tax_grids()
    env['account.tax'].sudo()._bd_flag_withholding_taxes()
    env['account.tax'].sudo()._bd_fix_withholding_repartition()


