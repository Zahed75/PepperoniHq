/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { TicketScreen } from "@point_of_sale/app/screens/ticket_screen/ticket_screen";

patch(TicketScreen.prototype, {
    getReferenceNumbers(order) {
        if (!order || !order.payment_ids || !order.payment_ids.length) {
            return "";
        }
        const refs = order.payment_ids
            .filter((payment) => payment.reference_number)
            .map((payment) => `${payment.payment_method_id?.name || ""}: ${payment.reference_number}`);
        return refs.join(", ");
    },
});
