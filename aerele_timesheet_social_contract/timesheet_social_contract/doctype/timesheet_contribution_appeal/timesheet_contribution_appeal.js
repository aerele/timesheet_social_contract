// Copyright (c) 2026, Aerele Technologies Private Limited and contributors
// For license information, please see license.txt

const DECISION_COLORS = { Accepted: "green", "Partly Accepted": "orange", Rejected: "red" };

frappe.ui.form.on("Timesheet Contribution Appeal", {
	setup(frm) {
		frm.set_query("audit", () => ({
			filters: { docstatus: 1, contribution: [">", 0] },
		}));
	},

	onload(frm) {
		// An amendment re-decides the same week. The appealed audit may have been cancelled and
		// re-issued since, so point the amendment at the week's current audit.
		if (frm.is_new() && frm.doc.amended_from && frm.doc.audit) {
			// Amend copies every field, including the previous decision and the audit it produced,
			// which is cancelled by now and would block saving.
			frm.doc.decision = "";
			frm.doc.day_decisions = "";
			frm.doc.revised_audit = null;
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
		}
	},

	refresh(frm) {
		if (frm.doc.decision) {
			let html = `<div class="indicator ${DECISION_COLORS[frm.doc.decision] || "gray"}">${__(
				"Panel decision: {0}",
				[__(frm.doc.decision)]
			)}</div>`;
			if (frm.doc.day_decisions) {
				html += `<div class="small">${frappe.utils
					.escape_html(frm.doc.day_decisions)
					.replace(/\n/g, "<br>")}</div>`;
			}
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
