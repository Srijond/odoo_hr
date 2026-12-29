import { Component, onWillDestroy, onWillStart, proxy, signal } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { getDataURLFromFile } from "@web/core/utils/urls";

const MODEL = "srijon.employee.upload";
const FILE_TYPES = [".xlsx", ".xls", ".csv"];

/**
 * Upload employees from Excel, on one page:
 *   start   choose a file
 *   running a progress bar, while the server reads, checks or saves
 *   review  what is ready, what is wrong, and how to fix it
 */
export class EmployeeUpload extends Component {
    static template = "srijon_hr_employee_upload.EmployeeUpload";

    fileInput = signal.ref();

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = proxy({
            step: "start",
            unfinished: [],
            result: null,
            isDragging: false,
            showColumns: false,
            error: "",
            progress: { title: "", done: 0, total: 0, canStop: false, startedAt: 0 },
        });
        this.stopAsked = false;
        this.isDestroyed = false;
        onWillStart(() => this.loadUnfinished());
        onWillDestroy(() => (this.isDestroyed = true));
    }

    async loadUnfinished() {
        this.state.unfinished = await this.orm.call(MODEL, "get_unfinished", []);
    }

    // Start

    onDrop(ev) {
        this.state.isDragging = false;
        this.uploadFile(ev.dataTransfer.files[0]);
    }

    onFileChosen(ev) {
        this.uploadFile(ev.target.files[0]);
        ev.target.value = ""; // the same file can be chosen again after it was corrected
    }

    async uploadFile(file) {
        if (!file) {
            return;
        }
        this.state.error = "";
        if (!FILE_TYPES.some((type) => file.name.toLowerCase().endsWith(type))) {
            this.state.error = _t("“%s” is not an Excel file. Choose a .xlsx or .csv file.", file.name);
            return;
        }
        this.showProgress(_t("Reading %s", file.name));
        try {
            const content = (await getDataURLFromFile(file)).split(",")[1];
            const uploadId = await this.orm.silent.call(MODEL, "upload_file", [file.name, content]);
            await this.check(uploadId);
        } catch (error) {
            this.state.step = "start";
            this.state.error = this.getMessage(error);
        }
    }

    async goToStart() {
        this.state.result = null;
        this.state.error = "";
        await this.loadUnfinished();
        this.state.step = "start";
    }

    // Progress

    showProgress(title, { total = 0, canStop = false } = {}) {
        this.stopAsked = false;
        this.state.progress = { title, done: 0, total, canStop, startedAt: Date.now() };
        this.state.step = "running";
    }

    /** Call a server method until no row is left in ``stateToEmpty``. Every call handles some rows. */
    async runUntilEmpty(uploadId, method, stateToEmpty) {
        let left = Infinity;
        while (left && !this.stopAsked && !this.isDestroyed) {
            const counts = await this.orm.silent.call(MODEL, method, [[uploadId]]);
            left = counts[stateToEmpty];
            const progress = this.state.progress;
            progress.total = progress.total || counts.total;
            progress.done = Math.max(progress.total - left, 0);
        }
    }

    get percent() {
        const { done, total } = this.state.progress;
        return total ? Math.floor((100 * done) / total) : 0;
    }

    get timeLeft() {
        const { done, total, startedAt } = this.state.progress;
        const seconds = (Date.now() - startedAt) / 1000;
        if (!done || seconds < 3 || done === total) {
            return "";
        }
        const left = Math.round((seconds / done) * (total - done));
        return left < 60
            ? _t("less than a minute left")
            : _t("about %s min left", Math.ceil(left / 60));
    }

    async check(uploadId) {
        this.showProgress(_t("Checking every row"));
        await this.runUntilEmpty(uploadId, "check_next_rows", "waiting");
        await this.loadResult(uploadId);
    }

    async save() {
        const { id, counts } = this.state.result;
        this.state.error = "";
        this.showProgress(_t("Saving employees"), { total: counts.ready, canStop: true });
        try {
            await this.runUntilEmpty(id, "save_next_rows", "ready");
        } catch (error) {
            this.state.error = _t("Saving stopped: %s Nothing is lost. Press Save to continue.", this.getMessage(error));
        }
        await this.loadResult(id);
    }

    stop() {
        this.stopAsked = true;
        this.state.progress.canStop = false;
    }

    async loadResult(uploadId) {
        this.state.result = await this.orm.call(MODEL, "get_result", [[uploadId]]);
        this.state.step = "review";
    }

    // Review

    /** Change something on the server, then check the rows it touched. */
    async change(method, ...args) {
        const uploadId = this.state.result.id;
        this.state.error = "";
        const scroller = document.querySelector(".o_employee_upload");
        const scrollTop = scroller?.scrollTop || 0;
        try {
            await this.orm.call(MODEL, method, [[uploadId], ...args]);
            let counts;
            do {
                counts = await this.orm.call(MODEL, "check_next_rows", [[uploadId]]);
            } while (counts.waiting && !this.isDestroyed);
        } catch (error) {
            this.state.error = this.getMessage(error);
        }
        await this.loadResult(uploadId);
        if (scroller) {
            scroller.scrollTop = scrollTop;
        }
    }

    fix(group, ev) {
        const value = new FormData(ev.target).get("value").trim();
        if (!value && group.required) {
            this.notification.add(_t("Write a value first."), { type: "warning" });
            return;
        }
        return this.setValue(group, value);
    }

    setValue(group, value) {
        return this.change("set_cells", group.line_ids, group.column, value);
    }

    createChoice(group) {
        return this.change("create_choice", group.line_ids, group.column, group.value);
    }

    leaveOut(group) {
        return this.change("leave_out", group.line_ids);
    }

    tryAgain(group) {
        return this.change("check_again", group.line_ids);
    }

    setColumn(column, ev) {
        return this.change("set_column", column.position, ev.target.value);
    }

    setUpdateExisting(ev) {
        return this.change("set_update_existing", ev.target.checked);
    }

    get errors() {
        return this.state.result.groups.filter((group) => group.level === "error");
    }

    get warnings() {
        return this.state.result.groups.filter((group) => group.level === "warning");
    }

    get unusedColumns() {
        return this.state.result.columns.filter((column) => !column.key && column.header);
    }

    /** A name column that was not recognized cannot be typed row by row: the user must choose the column. */
    needsColumn(group) {
        return group.kind === "name" && !group.value && !this.state.result.columns.some((c) => c.key === group.column);
    }

    rowsLabel(group) {
        const rows = group.rows.map((row) => (row.name ? `${row.row_no} (${row.name})` : row.row_no)).join(", ");
        const more = group.line_ids.length - group.rows.length;
        const label = group.line_ids.length === 1 ? _t("Row %s", rows) : _t("Rows %s", rows);
        return more > 0 ? _t("%(rows)s and %(more)s more", { rows: label, more }) : label;
    }

    get problemFileUrl() {
        return `/srijon_hr/employee_upload/${this.state.result.id}/problems`;
    }

    openEmployees() {
        this.action.doAction("hr.open_view_employee_list_my", { clearBreadcrumbs: true });
    }

    getMessage(error) {
        return error?.data?.message || _t("The server could not be reached. Check the internet and try again.");
    }
}

registry.category("actions").add("srijon_employee_upload", EmployeeUpload);
