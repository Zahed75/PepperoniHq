{
    "name": "Secret HQ POS Customizations",
    "version": "1.0.6",
    "author": "Syscomatic",
    "category": "Point of Sale",
    "summary": "Payment reference popup, editable payment method/reference after validation, order reference column, 80mm receipt sizing, and whole-number receipt rounding for Secret Recipe outlets.",
    "depends": ["point_of_sale"],
    "data": [
        "views/pos_payment_views.xml",
        "views/pos_payment_method_views.xml",
        "views/pos_order_views.xml",
    ],
    "assets": {
        "point_of_sale._assets_pos": [
            "pos_secret_hq/static/src/js/payment_screen.js",
            "pos_secret_hq/static/src/js/ticket_screen.js",
            "pos_secret_hq/static/src/js/receipt.js",
            "pos_secret_hq/static/src/xml/payment_screen.xml",
            "pos_secret_hq/static/src/xml/ticket_screen.xml",
            "pos_secret_hq/static/src/xml/receipt.xml",
            "pos_secret_hq/static/src/scss/receipt.scss",
        ],
    },
    "installable": True,
    "auto_install": True,
    "application": False,
    "license": "LGPL-3",
    "post_init_hook": "_post_init_reference_required",
}
