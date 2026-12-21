/** @odoo-module **/

import { Component, onWillStart, proxy } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class SrijonHrDashboard extends Component {
    static template = "srijon_hr_dashboard.Dashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const now = new Date();
        const defaultMonth = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;

        this.state = proxy({
            loading: true,
            month: defaultMonth,
            departmentId: "",
            data: {
                meta: {},
                departments: [],
                kpis: {},
                dept_distribution: [],
                trend: [],
                age_groups: [],
                service_lengths: [],
                eligibility: [],
            },
        });

        onWillStart(async () => {
            await this.loadData();
        });
    }

    async loadData() {
        this.state.loading = true;
        try {
            const data = await this.orm.call(
                "srijon.hr.dashboard",
                "get_dashboard_data",
                [this.state.month || false, this.state.departmentId ? Number(this.state.departmentId) : false]
            );
            this.state.data = data;
        } finally {
            this.state.loading = false;
        }
    }

    async onMonthChange(ev) {
        this.state.month = ev.target.value;
        await this.loadData();
    }

    async onDepartmentChange(ev) {
        this.state.departmentId = ev.target.value;
        await this.loadData();
    }

    formatMoney(val) {
        const num = Number(val || 0);
        return num.toLocaleString("en-US", { maximumFractionDigits: 0 });
    }

    openAction(resModel, name, domain = [], viewMode = "list,form") {
        this.action.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: resModel,
            view_mode: viewMode,
            views: viewMode.split(",").map((v) => [false, v.trim()]),
            domain,
        });
    }

    openEmployees() {
        this.openAction("hr.employee", "Employees", [], "kanban,list,form");
    }

    openHeldUp() {
        this.openAction("hr.employee", "Salary Held Up", [["salary_held_up", "=", true]]);
    }

    openJobCards() {
        this.openAction("srijon.attendance.day", "Daily Job Card");
    }

    openBulkAttendance() {
        this.openAction("srijon.attendance.manual.bulk", "Bulk Manual Attendance", [], "form");
    }

    openAdjustments() {
        this.openAction("srijon.attendance.adjustment", "Pending Adjustments", [["state", "=", "submitted"]]);
    }

    openPayrollRuns() {
        this.openAction("srijon.payslip.run", "Payslip Runs");
    }

    openBonusRuns() {
        this.openAction("srijon.bonus.run", "Bonus Runs");
    }
}

registry.category("actions").add("srijon_hr_dashboard.action", SrijonHrDashboard);
