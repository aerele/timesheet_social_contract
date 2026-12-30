// Copyright (c) 2026, Aerele Technologies Private Limited and contributors
// For license information, please see license.txt

const DECISION_COLORS = { Accepted: "green", "Partly Accepted": "orange", Rejected: "red" };
const CHECK_COLORS = {
	Correct: "green",
	"Partly Correct": "orange",
	"Not Correct": "red",
	"Cannot Verify": "gray",
};
const PANEL_ROLE = "Timesheet Panel";
const APPEAL_METHODS =
	"aerele_timesheet_social_contract.timesheet_social_contract.doctype.timesheet_contribution_appeal.timesheet_contribution_appeal";

frappe.ui.form.on("Timesheet Contribution Appeal", {
	setup(frm) {
		frm.set_query("audit", () => ({
			filters: { docstatus: 1, contribution: [">", 0] },
		}));
		// A substitute may not hold the panel role, so only regular votes are limited to the panel.
		frm.set_query("panel_member", "votes", (doc, cdt, cdn) =>
			locals[cdt][cdn].is_substitute
				? { query: "frappe.core.doctype.user.user.user_query" }
				: { query: `${APPEAL_METHODS}.panel_member_query` }
		);
	},

	onload(frm) {
		// An amendment re-decides the same week. The appealed audit may have been cancelled and
		// re-issued since, so point the amendment at the week's current audit.
		if (frm.is_new() && frm.doc.amended_from && frm.doc.audit) {
			// Amend copies every field, including the previous decision and the audit it produced,
			// which is cancelled by now and would block saving.
			frm.doc.decision = "";
			frm.doc.revised_audit = null;
			(frm.doc.missed_days || []).forEach((row) => (row.decision = ""));
			frappe.db
				.get_value("Timesheet Compliance Audit", frm.doc.audit, ["employee", "week_start"])
				.then(({ message: audit }) =>
					frappe.db.get_value(
						"Timesheet Compliance Audit",
						{ employee: audit.employee, week_start: audit.week_start, docstatus: 1 },
						"name"
					)
				)
				.then(({ message }) => {
					if (message && message.name && message.name !== frm.doc.audit) {
						frm.set_value("audit", message.name);
					}
				});
		} else if (
			frm.doc.docstatus === 0 &&
			frm.doc.audit &&
			!(frm.doc.missed_days || []).length
		) {
			frm.trigger("fill_missed_days");
		}
	},

	audit(frm) {
		frm.trigger("fill_missed_days");
	},

	fill_missed_days(frm) {
		if (!frm.doc.audit) {
			frm.clear_table("missed_days");
			frm.refresh_field("missed_days");
			return;
		}
		frappe.call({
			method: `${APPEAL_METHODS}.get_missed_days`,
			type: "GET",
			args: { audit: frm.doc.audit },
			callback({ message: days }) {
				// Keep what the employee already wrote for the same day.
				const entered = {};
				(frm.doc.missed_days || []).forEach((row) => (entered[row.date] = row));
				frm.clear_table("missed_days");
				(days || []).forEach((day) => {
					const previous = entered[day.date] || {};
					frm.add_child("missed_days", {
						...day,
						reason_type: previous.reason_type,
						explanation: previous.explanation,
						evidence: previous.evidence,
					});
				});
				frm.refresh_field("missed_days");
			},
		});
	},

	show_analysis(frm) {
		const text = (value) => frappe.utils.escape_html(value || "").replace(/\n/g, "<br>");
		const rows = (frm.doc.missed_days || []).filter((row) => row.system_check);
		if (!rows.length) {
			frm.get_field("analysis_html").html("");
			return;
		}
		const body = rows
			.map(
				(row) => `<tr>
					<td style="white-space: nowrap">${frappe.datetime.str_to_user(row.date)}<br>${__(row.weekday)}</td>
					<td>${text(row.reason_type) || "-"}${
					row.type_identified
						? `<div class="text-muted small">${__("Identified by the system")}</div>`
						: ""
				}</td>
					<td style="white-space: nowrap"><span class="indicator-pill ${
						CHECK_COLORS[row.system_check] || "gray"
					}">${__(row.system_check)}</span></td>
					<td>${text(row.system_analysis)}</td>
				</tr>`
			)
			.join("");
		frm.get_field("analysis_html").html(`
			<p class="text-muted small">${__(
				"The system checks if the reason matches ERP records. The panel decides if it excuses the delay."
			)}</p>
			<div class="table-responsive"><table class="table table-bordered">
				<thead><tr>
					<th>${__("Day")}</th><th>${__("Reason Type")}</th>
					<th>${__("System Check")}</th><th>${__("Analysis")}</th>
				</tr></thead>
				<tbody>${body}</tbody>
			</table></div>`);
	},

	refresh(frm) {
		frm.trigger("show_analysis");
		if (frm.doc.decision) {
			let html = `<div class="indicator ${DECISION_COLORS[frm.doc.decision] || "gray"}">${__(
				"Panel decision: {0}",
				[__(frm.doc.decision)]
			)}</div>`;
			if (frm.doc.revised_audit && frm.doc.docstatus === 1) {
				html += `<div class="small">${__("The week is now charged through {0}.", [
					frappe.utils.get_form_link(
						"Timesheet Compliance Audit",
						frm.doc.revised_audit,
						true
					),
				])}</div>`;
			}
			frm.dashboard.set_headline_alert(html);
		}
	},
});

frappe.ui.form.on("Timesheet Appeal Vote", {
	votes_add(frm, cdt, cdn) {
		if (frappe.session.user !== "Administrator" && frappe.user.has_role(PANEL_ROLE)) {
			frappe.model.set_value(cdt, cdn, "panel_member", frappe.session.user);
		}
	},
});
