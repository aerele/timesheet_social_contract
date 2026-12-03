# Copyright (c) 2026, Aerele Technologies Private Limited and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, date_diff, getdate, nowdate

from aerele_timesheet_social_contract.compliance import AUDIT_DOCTYPE, get_settings

ACCEPT = "Accept"
REJECT = "Reject"


class TimesheetContributionAppeal(Document):
	def validate(self):
		self.validate_audit()
		if self.is_new():
			self.validate_appeal_window()
		self.validate_votes()
		self.set_decision()

	def before_submit(self):
		if not self.decision:
			frappe.throw(
				_("The panel needs at least {0} matching votes before this appeal can be submitted.").format(
					cint(get_settings().votes_required)
				)
			)

	def on_submit(self):
		if self.decision == "Accepted":
			self._cancel_audit(_("Cancelled after appeal {0} was accepted by the panel.").format(self.name))

	def on_cancel(self):
		# Cancelling an appeal reverses its decision.
		if self.decision == "Accepted":
			self._recharge_audit()
		elif self.decision == "Rejected":
			self._cancel_audit(
				_("Cancelled after rejected appeal {0} was withdrawn by the panel.").format(self.name)
			)

	def _cancel_audit(self, comment: str):
		audit = frappe.get_doc(AUDIT_DOCTYPE, self.audit)
		if audit.docstatus != 1:
			return

		# Cancelling reverses the contribution: the Additional Salary is cancelled, or refunded in
		# the next payroll if it was already deducted. Only the Timesheet Panel and System Managers
		# can submit or cancel an appeal, so the audit is cancelled without the user's audit rights.
		audit.flags.ignore_permissions = True
		audit.add_comment("Info", comment)
		audit.cancel()

	def _recharge_audit(self):
		"""Charges the week again after an accepted appeal is withdrawn.

		The new audit is recalculated from current data, so it can differ from the cancelled one,
		and it is posted today, so it counts toward this month's cap. A refund already made for the
		old audit stays, and the new audit deducts again.
		"""
		old = frappe.db.get_value(
			AUDIT_DOCTYPE, self.audit, ["name", "docstatus", "employee", "week_start"], as_dict=True
		)
		if not old or old.docstatus != 2:
			return

		existing = frappe.db.get_value(
			AUDIT_DOCTYPE,
			{"employee": old.employee, "week_start": old.week_start, "docstatus": ["<", 2]},
			"name",
		)
		if existing:
			frappe.msgprint(
				_("Audit {0} already covers this week, so no new audit was created.").format(
					frappe.get_desk_link(AUDIT_DOCTYPE, existing)
				)
			)
			return

		audit = frappe.new_doc(AUDIT_DOCTYPE)
		audit.update(
			{
				"employee": old.employee,
				"week_start": old.week_start,
				"posting_date": nowdate(),
				"amended_from": old.name,
			}
		)
		# Same authorisation as _cancel_audit: only the panel and System Managers reach this.
		audit.flags.ignore_permissions = True
		audit.insert()
		audit.add_comment(
			"Info", _("Created after accepted appeal {0} was withdrawn by the panel.").format(self.name)
		)
		audit.submit()

		frappe.get_doc(AUDIT_DOCTYPE, old.name).add_comment(
			"Info", _("Re-audited as {0} after appeal {1} was withdrawn.").format(audit.name, self.name)
		)
		self.add_comment("Info", _("Re-audited as {0}.").format(audit.name))
		frappe.msgprint(
			_(
				"The week was audited again as {0}, from current timesheets and leave: contribution {1}."
			).format(
				frappe.get_desk_link(AUDIT_DOCTYPE, audit.name),
				frappe.format_value(audit.contribution, {"fieldtype": "Currency"}),
			)
		)

	def validate_audit(self):
		audit = frappe.db.get_value(
			AUDIT_DOCTYPE, self.audit, ["docstatus", "employee", "posting_date"], as_dict=True
		)
		if not audit or audit.docstatus != 1:
			frappe.throw(_("An appeal can be raised only against a submitted audit."))

		self.employee = audit.employee
		if not frappe.has_permission(AUDIT_DOCTYPE, "read", self.audit):
			frappe.throw(_("You can appeal only your own audits."), frappe.PermissionError)

		existing = frappe.db.exists(
			self.doctype,
			{"audit": self.audit, "docstatus": ["<", 2], "name": ["!=", self.name]},
		)
		if existing:
			frappe.throw(
				_("Appeal {0} already exists for this audit.").format(
					frappe.get_desk_link(self.doctype, existing)
				)
			)

	def validate_appeal_window(self):
		window = cint(get_settings().appeal_window_days)
		if not window:
			return

		posting_date = frappe.db.get_value(AUDIT_DOCTYPE, self.audit, "posting_date")
		if date_diff(getdate(self.raised_on or nowdate()), getdate(posting_date)) > window:
			frappe.throw(_("An appeal must be raised within {0} days of the audit.").format(window))

	def validate_votes(self):
		employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
		seen = set()
		for row in self.votes:
			if row.panel_member in seen:
				frappe.throw(_("Row {0}: {1} has already voted.").format(row.idx, row.panel_member))
			seen.add(row.panel_member)

			if employee_user and row.panel_member == employee_user:
				frappe.throw(
					_(
						"Row {0}: a panel member does not vote on their own timesheets. Name a substitute instead."
					).format(row.idx)
				)

	def set_decision(self):
		required = cint(get_settings().votes_required) or 2
		accepts = sum(1 for row in self.votes if row.vote == ACCEPT)
		rejects = sum(1 for row in self.votes if row.vote == REJECT)

		self.decision = ""
		if accepts >= required:
			self.decision = "Accepted"
		elif rejects >= required:
			self.decision = "Rejected"
