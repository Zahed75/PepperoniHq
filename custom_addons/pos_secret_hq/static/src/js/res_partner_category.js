/** @odoo-module **/

import { Base } from "@point_of_sale/app/models/related_models";
import { registry } from "@web/core/registry";

export class ResPartnerCategory extends Base {
    static pythonModel = "res.partner.category";
    static enableLazyGetters = false;
}

registry.category("pos_available_models").add(ResPartnerCategory.pythonModel, ResPartnerCategory);
