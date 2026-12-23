/** @odoo-module **/

import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const STATUS_LABELS = {
    ok: _t("Match"),
    warn: _t("Within tolerance / check"),
    error: _t("Discrepancy"),
    missing: _t("Missing on document"),
    na: _t("Not applicable"),
};

function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
            const result = String(reader.result || "");
            resolve(result.includes(",") ? result.split(",")[1] : result);
        };
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
    });
}

export class LcDocCheck extends Component {
    static template = "lc_flow.DocCheck";
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.statusLabels = STATUS_LABELS;

        const params = this.props.action?.params || {};
        const context = this.props.action?.context || {};
        const saved = this.props.state || {};
        this.state = proxy({
            // params on first open; after a browser reload Odoo restores context.active_id from the URL
            lcId: params.lc_id || saved.lcId || context.active_id || false,
            shipmentId: params.shipment_id || saved.shipmentId || false,
            loading: false,
            data: null,
            lcOptions: [],
            lcSearch: "",
            rowFilter: "issues_first",
            aspect: "all",
            search: "",
            selected: null,
            showHeaderChecks: false,
            showIssues: true,
            showAllChecks: false,
            showUpload: false,
            uploadType: "auto",
            uploadShipmentId: "",
            uploading: false,
            uploadLog: [],
            dragOver: false,
            previewDocId: null,
        });

        onWillStart(async () => {
            if (this.state.lcId) {
                await this.load();
            } else {
                await this.searchLcs();
            }
        });
    }

    // ------------------------------------------------------------- loading
    async load() {
        if (!this.state.lcId) {
            return;
        }
        this.state.loading = true;
        try {
            const data = await this.orm.call("lc.application", "get_doc_check_data", [
                this.state.lcId,
                this.state.shipmentId || false,
            ]);
            this.state.data = data;
            if (!data.docs.length) {
                this.state.showUpload = true;
            }
            if (this.state.selected) {
                this.state.selected = this.findCell(this.state.selected.rowKey, this.state.selected.docId);
            }
            this.props.updateActionState?.({ active_id: this.state.lcId });
        } finally {
            this.state.loading = false;
        }
    }

    async searchLcs() {
        const domain = [["state", "!=", "cancelled"]];
        if (this.state.lcSearch) {
            domain.push("|", ["name", "ilike", this.state.lcSearch], ["lc_number", "ilike", this.state.lcSearch]);
        }
        this.state.lcOptions = await this.orm.searchRead(
            "lc.application",
            domain,
            ["name", "lc_number", "partner_id", "lc_amount", "state", "doc_import_count"],
            { limit: 40, order: "application_date desc, id desc" }
        );
    }

    async pickLc(lcId) {
        this.state.lcId = lcId;
        this.state.shipmentId = false;
        this.state.selected = null;
        await this.load();
    }

    async changeShipment(value) {
        this.state.shipmentId = value ? parseInt(value) : false;
        this.state.selected = null;
        await this.load();
    }

    // ---------------------------------------------------------------- upload
    toggleUpload() {
        this.state.showUpload = !this.state.showUpload;
        if (this.state.showUpload && !this.state.uploadShipmentId && this.state.shipmentId) {
            this.state.uploadShipmentId = String(this.state.shipmentId);
        }
    }

    onDrop(ev) {
        ev.preventDefault();
        this.state.dragOver = false;
        this.uploadFiles(ev.dataTransfer?.files);
    }

    async uploadFiles(fileList) {
        const files = Array.from(fileList || []);
        if (!files.length || !this.state.lcId) {
            return;
        }
        this.state.uploading = true;
        this.state.uploadLog = [];
        try {
            for (const file of files) {
                const entry = proxy({ name: file.name, status: "reading", message: "" });
                this.state.uploadLog.push(entry);
                try {
                    const b64 = await readFileAsBase64(file);
                    entry.status = "extracting";
                    const res = await this.orm.call("lc.doc.import", "create_and_extract", [
                        this.state.lcId,
                        this.state.uploadShipmentId ? parseInt(this.state.uploadShipmentId) : false,
                        this.state.uploadType,
                        file.name,
                        b64,
                    ]);
                    if (res.state === "error") {
                        entry.status = "error";
                        entry.message = res.error;
                    } else {
                        entry.status = "done";
                        entry.message = _t("%(count)s line(s) read as %(type)s", {
                            count: res.line_count,
                            type: (res.document_type || "").toUpperCase(),
                        });
                    }
                } catch (error) {
                    entry.status = "error";
                    entry.message = error?.data?.message || error?.message || String(error);
                }
            }
        } finally {
            this.state.uploading = false;
            // next upload starts from auto-detect again, so a type chosen for one file is not reused by mistake
            this.state.uploadType = "auto";
            await this.load();
        }
    }

    onFileInput(ev) {
        const files = ev.target.files;
        this.uploadFiles(files).then(() => {
            ev.target.value = "";
        });
    }

    // -------------------------------------------------------------- actions
    openDocument(docId) {
        this.action.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "lc.doc.import",
                res_id: docId,
                views: [[false, "form"]],
                target: "current",
            }
        );
    }

    openLc() {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "lc.application",
            res_id: this.state.lcId,
            views: [[false, "form"]],
        });
    }

    editLine(lineId) {
        if (!lineId) {
            return;
        }
        this.action.doAction(
            {
                type: "ir.actions.act_window",
                name: _t("Extracted Line / Match"),
                res_model: "lc.doc.import.line",
                res_id: lineId,
                views: [[false, "form"]],
                target: "new",
            },
            { onClose: () => this.load() }
        );
    }

    async reExtract(docId) {
        await this.orm.call("lc.doc.import", "action_extract", [[docId]]);
        await this.load();
    }

    async applyToShipment(doc) {
        const result = await this.orm.call("lc.doc.import", "action_apply_to_shipment", [[doc.id]]);
        if (result?.params?.message) {
            this.notification.add(result.params.message, { type: result.params.type || "success" });
        }
        await this.load();
    }

    deleteDocument(doc) {
        this.dialog.add(ConfirmationDialog, {
            title: _t("Remove document"),
            body: _t("Remove %s from the document check? The trade-document checklist entry is kept.", doc.file_name || doc.name),
            confirmLabel: _t("Remove"),
            confirm: async () => {
                await this.orm.unlink("lc.doc.import", [doc.id]);
                if (this.state.selected?.docId === doc.id) {
                    this.state.selected = null;
                }
                await this.load();
            },
            cancel: () => {},
        });
    }

    // ------------------------------------------------------------ selection
    findCell(rowKey, docId) {
        const data = this.state.data;
        if (!data) {
            return null;
        }
        const doc = data.docs.find((d) => d.id === docId);
        if (rowKey.startsWith("x-")) {
            const extra = data.extra_rows.find((r) => r.key === rowKey);
            return extra ? { rowKey, docId, doc, row: null, cell: extra, extra: true } : null;
        }
        const row = data.rows.find((r) => r.key === rowKey);
        if (!row) {
            return null;
        }
        return { rowKey, docId, doc, row, cell: row.cells[String(docId)] || { status: "na", notes: [] }, extra: false };
    }

    selectCell(rowKey, docId) {
        const sel = this.findCell(rowKey, docId);
        this.state.selected = sel;
        this.state.previewDocId = sel?.doc?.id || null;
    }

    closeDetail() {
        this.state.selected = null;
    }

    isSelected(rowKey, docId) {
        const sel = this.state.selected;
        return sel && sel.rowKey === rowKey && sel.docId === docId;
    }

    previewUrl(doc, page) {
        if (!doc) {
            return "";
        }
        return doc.is_pdf && page ? `${doc.url}#page=${page}` : doc.url;
    }

    // -------------------------------------------------------------- filters
    get visibleRows() {
        const data = this.state.data;
        if (!data) {
            return [];
        }
        const term = (this.state.search || "").trim().toLowerCase();
        const aspect = this.state.aspect;
        const rank = { error: 4, warn: 3, missing: 2, ok: 1, na: 0 };
        let rows = data.rows.filter((row) => {
            if (term) {
                const hay = `${row.product} ${row.description} ${row.spec} ${row.hs}`.toLowerCase();
                if (!hay.includes(term)) {
                    return false;
                }
            }
            if (this.state.rowFilter === "issues" && !["error", "warn", "missing"].includes(this.rowStatus(row))) {
                return false;
            }
            return true;
        });
        if (aspect !== "all" || this.state.rowFilter === "issues_first") {
            rows = [...rows].sort((a, b) => (rank[this.rowStatus(b)] || 0) - (rank[this.rowStatus(a)] || 0) || a.index - b.index);
        }
        return rows;
    }

    rowStatus(row) {
        if (this.state.aspect === "all") {
            return row.status;
        }
        let worst = "ok";
        const rank = { error: 4, warn: 3, missing: 2, ok: 1, na: 0 };
        for (const cell of Object.values(row.cells)) {
            const status = this.state.aspect === "missing" ? (cell.status === "missing" ? "missing" : "ok") : cell.statuses?.[this.state.aspect];
            if (status && (rank[status] || 0) > (rank[worst] || 0)) {
                worst = status;
            }
        }
        if (this.state.aspect === "qty" && row.cum_status === "error") {
            worst = "error";
        }
        return worst;
    }

    get visibleExtraRows() {
        const data = this.state.data;
        if (!data) {
            return [];
        }
        const term = (this.state.search || "").trim().toLowerCase();
        return data.extra_rows.filter((row) => !term || `${row.description} ${row.spec} ${row.hs}`.toLowerCase().includes(term));
    }

    get matrixDocs() {
        return (this.state.data?.docs || []).filter((doc) => doc.in_matrix);
    }

    openFields(docId) {
        this.action.doAction(
            {
                type: "ir.actions.act_window",
                name: _t("Values to Confirm"),
                res_model: "lc.doc.import",
                res_id: docId,
                views: [[false, "form"]],
                view_id: false,
                target: "new",
                context: { form_view_ref: "lc_flow.view_lc_doc_import_fields_form", dialog_size: "extra-large" },
            },
            { onClose: () => this.load() }
        );
    }

    get issuesByDoc() {
        const data = this.state.data;
        if (!data) {
            return [];
        }
        const groups = [];
        const term = (this.state.search || "").trim().toLowerCase();
        const issues = (data.issues || []).filter(
            (i) => !term || `${i.item} ${i.text} ${i.aspect}`.toLowerCase().includes(term)
        );
        for (const doc of data.docs) {
            const list = issues.filter((i) => i.doc_id === doc.id);
            if (list.length) {
                groups.push({ key: `d${doc.id}`, doc, issues: list, against: this.comparedWith(doc) });
            }
        }
        const lcWide = issues.filter((i) => !i.doc_id);
        if (lcWide.length) {
            groups.push({ key: "lc", doc: null, issues: lcWide, against: _t("all Commercial Invoices together vs PI quantity") });
        }
        return groups;
    }

    get issueCount() {
        return (this.state.data?.issues || []).length;
    }

    comparedWith(doc) {
        if (doc.uses_fields) {
            return _t("compared with the LC / PI records in the system");
        }
        if (doc.shipment) {
            return doc.has_price
                ? _t("qty vs shipment %s · price & HS vs PI", doc.shipment)
                : _t("qty vs shipment %s · HS vs PI", doc.shipment);
        }
        return doc.has_price ? _t("qty, price & HS vs PI") : _t("qty & HS vs PI");
    }

    gotoIssue(issue) {
        let target = ".o_dc_selected";
        if (issue.row_key && issue.doc_id) {
            this.selectCell(issue.row_key, issue.doc_id);
        } else if (issue.doc_id) {
            this.state.showHeaderChecks = true;
            this.state.showAllChecks = true;
            target = ".o_dc_checks";
        } else if (issue.row_key) {
            this.state.search = "";
            target = `[data-row-key="${issue.row_key}"]`;
        }
        setTimeout(() => {
            document.querySelector(`.o_lc_doc_check ${target}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
        }, 80);
    }

    fmtDelta(value, isPrice = false) {
        if (value === null || value === undefined || value === false) {
            return "";
        }
        const abs = Math.abs(value);
        const text = isPrice
            ? abs.toLocaleString(undefined, { maximumFractionDigits: 6 })
            : abs.toLocaleString(undefined, { maximumFractionDigits: 2 });
        return `${value > 0 ? "+" : "−"}${text}`;
    }

    get checksByDoc() {
        const data = this.state.data;
        if (!data) {
            return [];
        }
        return data.docs.map((doc) => ({
            doc,
            checks: data.header_checks.filter((c) => c.doc_id === doc.id),
        }));
    }

    get headerIssueCount() {
        return (this.state.data?.header_checks || []).filter((c) => c.status === "error" || c.status === "warn").length;
    }

    get uploadTypes() {
        return [{ code: "auto", label: _t("Auto-detect") }, ...(this.state.data?.doc_types || [])];
    }

    // ------------------------------------------------------------ formatting
    fmtQty(value) {
        if (value === null || value === undefined || value === false) {
            return "–";
        }
        return Number(value).toLocaleString(undefined, { maximumFractionDigits: 3 });
    }

    fmtPrice(value) {
        if (value === null || value === undefined || value === false) {
            return "–";
        }
        return Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 6 });
    }

    fmtSpec(spec) {
        return (spec || "").split("|").map((part) => part.replace(/^gsm/, "GSM ").replace("x", " × ")).join(" · ");
    }

    fmtMoney(value) {
        return Number(value || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    cellClass(cell, aspect) {
        const status = aspect ? cell?.statuses?.[aspect] || (cell?.status === "missing" || cell?.status === "na" ? cell.status : "ok") : cell?.status;
        return `o_dc_cell o_dc_${status || "na"}`;
    }

    statusIcon(status) {
        return {
            ok: "check_circle",
            warn: "warning",
            error: "cancel",
            missing: "help",
            na: "remove",
        }[status || "na"];
    }

    stateBadge(state) {
        return { done: "text-bg-success", error: "text-bg-danger", draft: "text-bg-secondary" }[state] || "text-bg-secondary";
    }
}

registry.category("actions").add("lc_flow.doc_check", LcDocCheck);
