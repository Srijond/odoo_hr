/** @odoo-module **/

import { proxy } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { session } from "@web/session";

export const srijonUiService = {
    start() {
        const config = session.srijon_ui_config || {};
        const state = proxy({
            menuLayout: config.menu_layout || "left_drawer",
            chatterDefaultHidden:
                config.chatter_default_hidden !== undefined
                    ? Boolean(config.chatter_default_hidden)
                    : true,
            get isLeftDrawer() {
                return this.menuLayout === "left_drawer";
            },
        });
        return state;
    },
};

registry.category("services").add("srijon_ui", srijonUiService);
