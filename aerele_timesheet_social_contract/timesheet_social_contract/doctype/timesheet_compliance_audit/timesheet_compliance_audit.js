// Copyright (c) 2026, Aerele Technologies Private Limited and contributors
// For license information, please see license.txt

frappe.ui.form.on("Timesheet Compliance Audit", {
	setup(frm) {
		// Cancelling an audit must never cancel its appeal as well: cancelling an appeal reverses
		// the panel's decision and charges the week again.
		frm.ignore_doctypes_on_cancel_all = ["Timesheet Contribution Appeal"];
	},

	week_start(frm) {
		if (frm.doc.week_start) {
			frm.set_value("week_end", frappe.datetime.add_days(frm.doc.week_start, 6));
		}
	},

	refresh(frm) {
		const waived = (frm.doc.days || []).filter((d) => d.waived);
		if (waived.length) {
			frm.dashboard.set_headline(
				__("Waived by appeal: {0}.", [
					waived.map((d) => frappe.datetime.str_to_user(d.date)).join(", "),
				])
			);
		}

		if (frm.doc.docstatus === 1 && flt(frm.doc.contribution) > 0 && !waived.length) {
			frm.add_custom_button(__("Raise Appeal"), () => {
				frappe.new_doc("Timesheet Contribution Appeal", { audit: frm.doc.name });
			});
		}

		const refunds = [
			frm.doc.refund_additional_salary,
			...(frm.doc.days || []).map((d) => d.refund_additional_salary),
		].filter(Boolean);
		if (frm.doc.docstatus === 1 && refunds.length) {
			frm.dashboard.set_headline(
				__("Contribution refunded through {0}.", [refunds.map((r) => r.bold()).join(", ")])
			);
		}
	},
});
