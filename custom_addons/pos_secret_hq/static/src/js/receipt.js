/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { OrderReceipt } from "@point_of_sale/app/screens/receipt_screen/receipt/order_receipt";
import { Orderline } from "@point_of_sale/app/components/orderline/orderline";
import { formatCurrency } from "@web/core/currency";

/**
 * Round an amount to the nearest whole currency unit (no decimals).
 * Used to make POS receipt figures clean for markets where sub-units are not used.
 */
function roundToWholeCurrency(amount) {
    return Math.round(amount || 0);
}

patch(OrderReceipt.prototype, {
    /**
     * Override the receipt formatter so every amount printed on the receipt
     * (subtotal, taxes, total, payments, change, discounts) is shown as a
     * whole number.
     */
    formatCurrency(amount) {
        return formatCurrency(roundToWholeCurrency(amount), this.order.currency.id);
    },
});

patch(Orderline.prototype, {
    /**
     * Override the orderline values shown on the receipt so product line prices
     * and unit prices are also displayed as whole numbers.
     */
    get lineScreenValues() {
        const vals = super.lineScreenValues;
        if (this.props.mode !== "receipt" || !this.line?.order_id) {
            return vals;
        }
        const line = this.line;
        const currency = line.currency;
        if (!currency) {
            return vals;
        }

        if (!line.combo_parent_id) {
            vals.price = formatCurrency(roundToWholeCurrency(line.displayPrice), currency.id);
        }

        if (vals.displayPriceUnit) {
            const uomName = line.product_id?.uom_id?.name || "";
            vals.displayPriceUnit = `${formatCurrency(
                roundToWholeCurrency(line.displayPriceUnit),
                currency.id
            )} / ${uomName}`;
        }

        return vals;
    },
});
