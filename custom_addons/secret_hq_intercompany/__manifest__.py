{
    "name": "Secret HQ Inter-Company Cost Transfer",
    "version": "1.0.3",
    "author": "Syscomatic",
    "category": "Inventory/Purchase",
    "summary": "Transfer stock between group companies at cost price. Locks PO and SO unit prices to the seller's product cost for inter-company transactions.",
    "depends": ["purchase", "purchase_stock", "sale", "sale_stock", "stock"],
    "data": [
        "views/purchase_order_views.xml",
        "views/sale_order_views.xml",
    ],
    "installable": True,
    "application": False,
    "license": "LGPL-3",
}
