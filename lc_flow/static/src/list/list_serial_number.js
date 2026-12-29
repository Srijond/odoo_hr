/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { useMagicColumnWidths } from "@web/views/list/column_width_hook";
import { ListRenderer } from "@web/views/list/list_renderer";

// Describes the "#" header to the column width computation (width without the cell padding).
const SERIAL_COLUMN = { id: "lc_serial_number", type: "serial_number", attrs: { width: "28px" } };

patch(ListRenderer.prototype, {
    /**
     * The core hook matches headers and columns by position. It does not know the "#" header, so
     * every width would go to the next column: call it here with the "#" column included.
     */
    setup() {
        const canUseMagicColumnWidths = this.useMagicColumnWidths;
        this.useMagicColumnWidths = false;
        super.setup();
        this.useMagicColumnWidths = canUseMagicColumnWidths;
        this.columnWidths = useMagicColumnWidths(this.tableRef, canUseMagicColumnWidths, () => ({
            columns: this.hasSerialColumn ? [SERIAL_COLUMN, ...this.columns] : this.columns,
            isEmpty: !this.props.list.records.length || this.props.list.model.useSampleModel,
            hasSelectors: this.hasSelectors,
            hasOpenFormViewColumn: this.hasOpenFormViewColumn,
            hasActionsColumn: this.hasActionsColumn,
        }));
    },

    /**
     * Centrally show a 1-based serial number (#) as the first data column
     * on all list views and inline x2many grids.
     */
    get hasSerialColumn() {
        return (
            !this.props.list?.context?.no_serial_number &&
            this.constructor.recordRowTemplate === "web.ListRenderer.RecordRow"
        );
    },

    get nbCols() {
        return super.nbCols + (this.hasSerialColumn ? 1 : 0);
    },

    getGroupNameCellColSpan(group) {
        return super.getGroupNameCellColSpan(group) + (this.hasSerialColumn ? 1 : 0);
    },

    /**
     * Compute 1-based row serial number respecting list pagination offset.
     */
    getRowSerialNumber(recordIndex, list) {
        const offset = list?.offset || 0;
        return offset + (recordIndex || 0) + 1;
    },
});
