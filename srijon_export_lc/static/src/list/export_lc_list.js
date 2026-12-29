/** @odoo-module **/

import { registry } from "@web/core/registry";
import { ListRenderer } from "@web/views/list/list_renderer";
import { listView } from "@web/views/list/list_view";

const REFERENCE_FIELD_NAME = "name";

export class ExportLcListRenderer extends ListRenderer {
    /**
     * Style the Reference ("name") cell as a clickable link and mark other data
     * cells so CSS can show a default cursor.
     */
    getCellClass(column, record) {
        const classNames = super.getCellClass(column, record);
        if (column.name === REFERENCE_FIELD_NAME) {
            return `${classNames} o_export_lc_ref_link`;
        }
        return `${classNames} o_export_lc_non_link_cell`;
    }

    /**
     * In the Export LC list, only clicking the Reference ("name") column opens
     * the LC detail/form view. Bulk checkbox selection behavior is preserved.
     */
    async onCellClicked(record, column, ev, newWindow) {
        if (ev.target.special_click) {
            return;
        }
        const multiEdit = this.props.list.model.multiEdit;
        const hasSelection = !!this.props.list.selection.length;
        if (hasSelection && this.canSelectRecord && (!multiEdit || !record.selected)) {
            this.toggleRecordSelection(record);
            return;
        }
        if (column.name === REFERENCE_FIELD_NAME && !this.props.archInfo.noOpen) {
            this.props.openRecord(record, { newWindow });
        }
    }

    /**
     * Pressing Enter only opens the LC form view when the Reference cell is focused.
     */
    onCellKeydownReadOnlyMode(hotkey, cell, group, record) {
        if (
            hotkey === "enter" &&
            record &&
            !(group && !record) &&
            !cell.classList.contains("o_list_record_remove") &&
            cell.getAttribute("name") !== REFERENCE_FIELD_NAME
        ) {
            return false;
        }
        return super.onCellKeydownReadOnlyMode(hotkey, cell, group, record);
    }
}

export const exportLcListView = {
    ...listView,
    Renderer: ExportLcListRenderer,
};

registry.category("views").add("export_lc_list", exportLcListView);
