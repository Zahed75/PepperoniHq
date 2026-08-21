/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { PartnerList } from "@point_of_sale/app/screens/partner_list/partner_list";
import { _t } from "@web/core/l10n/translation";

patch(PartnerList.prototype, {
    setup() {
        super.setup(...arguments);
        this.state.creditFilterActive = false;
    },

    /**
     * Return the database id of the partner category named "credit_customer",
     * if it has been loaded into the POS.
     */
    get creditCustomerCategoryId() {
        const category = this.pos.models["res.partner.category"]?.find(
            (c) => c.name && c.name.toLowerCase() === "credit_customer"
        );
        return category?.id;
    },

    /**
     * Return true when a partner belongs to the credit_customer category.
     */
    _isCreditCustomer(partner) {
        const catId = this.creditCustomerCategoryId;
        if (!catId || !partner.category_id) {
            return false;
        }
        return partner.category_id.some((c) => c.id === catId);
    },

    /**
     * Toggle the credit-customer filter and refresh the visible list.
     * When turning the filter on, reset the search offset and fetch
     * credit customers from the server so the list is never empty.
     */
    async toggleCreditCustomerFilter() {
        const wasActive = this.state.creditFilterActive;
        this.state.creditFilterActive = !wasActive;
        if (!wasActive) {
            // Reset offset for the current query so the next server call
            // starts from the beginning and only returns credit customers.
            this.globalState.offsetBySearch[this.state.query] = 0;
            await this.getNewPartners();
        }
    },

    getPartners(partners) {
        let result = super.getPartners(...arguments);
        if (this.state.creditFilterActive) {
            result = result.filter((p) => this._isCreditCustomer(p));
        }
        return result;
    },

    async getNewPartners() {
        let domain = [];
        const offset = this.globalState.offsetBySearch[this.state.query] || 0;
        if (offset > this.loadedPartnerIds.size) {
            return [];
        }
        if (this.state.query) {
            const search_fields = this._getSearchFields(this.state.query);
            domain = [
                ...Array(search_fields.length - 1).fill("|"),
                ...search_fields.map((field) => [field, "ilike", this.state.query]),
            ];
        }

        // Restrict to credit-customer partners when the filter is active.
        if (this.state.creditFilterActive && this.creditCustomerCategoryId) {
            const creditDomain = ["category_id", "in", [this.creditCustomerCategoryId]];
            if (domain.length) {
                domain = ["&", ...domain, creditDomain];
            } else {
                domain = [creditDomain];
            }
        }

        try {
            this.state.loading = true;
            const result = await this.pos.data.callRelated("res.partner", "get_new_partner", [
                this.pos.config.id,
                domain,
                offset,
            ]);

            this.globalState.offsetBySearch[this.state.query] =
                offset + (result["res.partner"].length || 100);

            for (const partner of result["res.partner"]) {
                if (!this.loadedPartnerIds.has(partner.id)) {
                    this.loadedPartnerIds.add(partner.id);
                    this.state.loadedPartners.push(partner);
                }
            }

            return result["res.partner"];
        } catch {
            return [];
        } finally {
            this.state.loading = false;
        }
    },
});
