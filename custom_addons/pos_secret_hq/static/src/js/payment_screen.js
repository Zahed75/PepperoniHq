/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { TextInputPopup } from "@point_of_sale/app/components/popups/text_input_popup/text_input_popup";
import { makeAwaitable } from "@point_of_sale/app/utils/make_awaitable_dialog";
import { _t } from "@web/core/l10n/translation";

patch(PaymentScreen.prototype, {
    async addNewPaymentLine(paymentMethod) {
        const result = await super.addNewPaymentLine(...arguments);
        if (!result) {
            return result;
        }

        if (paymentMethod.is_reference_required) {
            const newPaymentLine = this.paymentLines.at(-1);
            if (!newPaymentLine) {
                return result;
            }
            const reference = await makeAwaitable(this.dialog, TextInputPopup, {
                title: _t("Reference Number"),
                placeholder: _t("Enter %s reference/transaction number", paymentMethod.name),
                startingValue: newPaymentLine.reference_number || "",
            });

            if (reference !== null && reference !== undefined) {
                newPaymentLine.reference_number = reference.trim();
            }
        }

        return result;
    },
});
