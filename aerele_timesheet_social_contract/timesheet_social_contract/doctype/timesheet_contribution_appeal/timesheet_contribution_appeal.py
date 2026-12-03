# Copyright (c) 2026, Aerele Technologies Private Limited and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, date_diff, formatdate, getdate, nowdate

from aerele_timesheet_social_contract.compliance import (
	ACCEPTED,
	AUDIT_DAY_DOCTYPE,
	AUDIT_DOCTYPE,
	PARTLY_ACCEPTED,
	REJECTED,
	appeal_decision,
	decide_days,
	get_settings,
)


class TimesheetContributionAppeal(Document):
	def validate(self):
		self.validate_audit()
		if self.is_new() and not self.is_panel_amendment():
			self.validate_appeal_window()
		self.validate_votes()
		self.set_decision()

	def before_submit(self):
		if not self.decision:
			pending = [
				formatdate(day) for day, result in self.get_day_results().items() if day and not result
			]
			message = _(
				"The panel needs at least {0} matching votes before this appeal can be submitted."
			).format(cint(get_settings().votes_required))
			if pending:
				message += " " + _("Still undecided: {0}.").format(", ".join(pending))
			frappe.throw(message)

	def on_submit(self):
		if self.decision == ACCEPTED:
			self._cancel_audit(
				self.audit, _("Cancelled after appeal {0} was accepted by the panel.").format(self.name)
			)
		elif self.decision == PARTLY_ACCEPTED:
			self._waive_accepted_days()

	def on_cancel(self):
		# Cancelling an appeal reverses its decision and charges the week exactly as the audit did.
		if self.decision == ACCEPTED:
			self._restore_original_charge(source=self.audit)
		elif self.decision == PARTLY_ACCEPTED:
			self._restore_original_charge(source=self.revised_audit)
		elif self.decision == REJECTED:
			self._cancel_audit(
				self.audit,
				_("Cancelled after rejected appeal {0} was withdrawn by the panel.").format(self.name),
			)

	# --- Decisions per day

	def get_appealed_dates(self) -> list:
		"""The audit's late working days that have not been waived."""
		return [
			getdate(day)
			for day in frappe.get_all(
				AUDIT_DAY_DOCTYPE,
				filters={
					"parent": self.audit,
					"parenttype": AUDIT_DOCTYPE,
					"parentfield": "days",
					"is_working_day": 1,
					"compliant": 0,
					"waived": 0,
				},
				pluck="date",
				order_by="date",
			)
		]

	def get_day_results(self) -> dict:
		votes = [(row.panel_member, getdate(row.date) if row.date else None, row.vote) for row in self.votes]
		return decide_days(self.get_appealed_dates(), votes, get_settings().votes_required)

	def set_decision(self):
		results = self.get_day_results()
		self.decision = appeal_decision(results)
		self.day_decisions = "\n".join(
			"{0} ({1}): {2}".format(
				formatdate(day), _(day.strftime("%A")), _(result) if result else _("Undecided")
			)
			for day, result in results.items()
			if day
		)

	# --- Validation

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

		decided_by = frappe.db.exists(
			self.doctype, {"revised_audit": self.audit, "docstatus": 1, "name": ["!=", self.name]}
		)
		if decided_by:
			frappe.throw(
				_(
					"Audit {0} is the result of appeal {1}. Ask the panel to cancel and amend that appeal instead."
				).format(self.audit, frappe.get_desk_link(self.doctype, decided_by))
			)

	def is_panel_amendment(self) -> bool:
		"""An amendment by the panel corrects its own decision, so the employee's window does not apply.

		amended_from can be sent through the API, so it counts only from a user who may amend appeals
		and only when it is a cancelled appeal on the same employee and week.
		"""
		if not self.amended_from or not frappe.has_permission(self.doctype, "amend"):
			return False

		previous = frappe.db.get_value(
			self.doctype, self.amended_from, ["docstatus", "employee", "audit"], as_dict=True
		)
		if not previous or previous.docstatus != 2 or previous.employee != self.employee:
			return False

		weeks = frappe.get_all(
			AUDIT_DOCTYPE, filters={"name": ["in", [previous.audit, self.audit]]}, pluck="week_start"
		)
		return len(set(weeks)) == 1

	def validate_appeal_window(self):
		window = cint(get_settings().appeal_window_days)
		if not window:
			return

		posting_date = frappe.db.get_value(AUDIT_DOCTYPE, self.audit, "posting_date")
		if date_diff(getdate(self.raised_on or nowdate()), getdate(posting_date)) > window:
			frappe.throw(_("An appeal must be raised within {0} days of the audit.").format(window))

	def validate_votes(self):
		employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
		appealed = set(self.get_appealed_dates())
		seen = set()
		for row in self.votes:
			day = getdate(row.date) if row.date else None
			key = (row.panel_member, day)
			if key in seen:
				frappe.throw(
					_("Row {0}: {1} has already voted on {2}.").format(
						row.idx, row.panel_member, formatdate(day) if day else _("every day")
					)
				)
			seen.add(key)

			if day and day not in appealed:
				frappe.throw(
					_("Row {0}: {1} is not a late day in audit {2}.").format(
						row.idx, formatdate(day), self.audit
					)
				)

			if employee_user and row.panel_member == employee_user:
				frappe.throw(
					_(
						"Row {0}: a panel member does not vote on their own timesheets. Name a substitute instead."
					).format(row.idx)
				)

	# --- Effect on the audit

	def _waive_accepted_days(self):
		accepted = {day for day, result in self.get_day_results().items() if day and result == ACCEPTED}
		days = ", ".join(formatdate(day) for day in sorted(accepted))
		audit = self._reissue_audit(
			source=self.audit,
			template=self.audit,
			waived=accepted,
			cancel_comment=_("Cancelled after appeal {0} was partly accepted by the panel.").format(
				self.name
			),
			created_comment=_("Created after appeal {0} waived {1}.").format(self.name, days),
		)
		self.db_set("revised_audit", audit.name)
		self.add_comment(
			"Info", _("Waived {0}. The week is now charged through {1}.").format(days, audit.name)
		)
		frappe.msgprint(
			_("Waived {0}. The week is now charged through {1}: contribution {2}.").format(
				days,
				frappe.get_desk_link(AUDIT_DOCTYPE, audit.name),
				frappe.format_value(audit.contribution, {"fieldtype": "Currency"}),
			)
		)

	def _restore_original_charge(self, source: str | None):
		"""Re-issue the week exactly as the appealed audit charged it: its days, amount and month.

		`source` is the audit the decision left in place: the cancelled audit after an accepted
		appeal, or the audit with waived days after a partly accepted one.
		"""
		state = frappe.db.get_value(
			AUDIT_DOCTYPE, source, ["docstatus", "employee", "week_start"], as_dict=True
		)
		live = state and frappe.db.get_value(
			AUDIT_DOCTYPE,
			{
				"employee": state.employee,
				"week_start": state.week_start,
				"docstatus": ["<", 2],
				"name": ["!=", source],
			},
			"name",
		)
		amended = state and frappe.db.exists(AUDIT_DOCTYPE, {"amended_from": source})
		expected = 2 if self.decision == ACCEPTED else 1
		if not state or state.docstatus != expected or live or amended:
			frappe.msgprint(
				_(
					"The audit for this week has changed since the decision, so the original charge was not restored."
				)
				+ (
					" " + _("It is now {0}.").format(frappe.get_desk_link(AUDIT_DOCTYPE, live))
					if live
					else ""
				)
			)
			return

		audit = self._reissue_audit(
			source=source,
			template=self.audit,
			keep_amounts=True,
			cancel_comment=_("Cancelled after appeal {0} was withdrawn by the panel.").format(self.name),
			created_comment=_("Original charge restored after appeal {0} was withdrawn by the panel.").format(
				self.name
			),
		)
		self.add_comment("Info", _("Original charge restored as {0}.").format(audit.name))
		frappe.msgprint(
			_("The original charge was restored as {0}: contribution {1}.").format(
				frappe.get_desk_link(AUDIT_DOCTYPE, audit.name),
				frappe.format_value(audit.contribution, {"fieldtype": "Currency"}),
			)
		)

	def _reissue_audit(
		self,
		source: str,
		template: str,
		cancel_comment: str,
		created_comment: str,
		waived: set | None = None,
		keep_amounts: bool = False,
	):
		"""Cancel `source` if still submitted and submit its amendment, a copy of `template`'s days.

		The new Additional Salary is dated where the old one was reversed (the refund's date if the
		old one was already deducted, otherwise the old one's own date), but never before today.
		"""
		old = frappe.get_doc(AUDIT_DOCTYPE, source)
		old_payroll_date = (
			frappe.db.get_value("Additional Salary", old.additional_salary, "payroll_date")
			if old.additional_salary
			else None
		)
		if old.docstatus == 1:
			self._cancel_audit(source, cancel_comment)

		refund = frappe.db.get_value(AUDIT_DOCTYPE, source, "refund_additional_salary")
		copied = frappe.get_doc(AUDIT_DOCTYPE, template)
		payroll_date = (
			(refund and frappe.db.get_value("Additional Salary", refund, "payroll_date"))
			or old_payroll_date
			or copied.posting_date
		)
		# Those dates were set when the decision was made; a payroll processed since then would never
		# pick the new deduction up, so it is dated today at the earliest, as refunds are.
		payroll_date = max(getdate(nowdate()), getdate(payroll_date))

		audit = frappe.copy_doc(copied, ignore_no_copy=False)
		audit.docstatus = 0
		audit.amended_from = source
		audit.posting_date = copied.posting_date
		for row in audit.days:
			row.docstatus = 0
			row.waived = 1 if waived and getdate(row.date) in waived else 0

		audit.flags.keep_days = True
		audit.flags.keep_amounts = keep_amounts
		audit.flags.max_contribution = None if keep_amounts else old.contribution
		audit.flags.payroll_date = payroll_date
		audit.flags.reissued_by_appeal = True
		# Only the Timesheet Panel and System Managers can submit or cancel an appeal, so the audit
		# is re-issued without the user's audit permissions.
		audit.flags.ignore_permissions = True
		audit.insert()
		audit.add_comment("Info", created_comment)
		audit.submit()

		old.add_comment("Info", _("Re-issued as {0} by appeal {1}.").format(audit.name, self.name))
		return audit

	def _cancel_audit(self, name: str, comment: str):
		audit = frappe.get_doc(AUDIT_DOCTYPE, name)
		if audit.docstatus != 1:
			return

		# Cancelling reverses the contribution: the Additional Salary is cancelled, or refunded in
		# the next payroll if it was already deducted. Only the Timesheet Panel and System Managers
		# can submit or cancel an appeal, so the audit is cancelled without the user's audit rights.
		audit.flags.ignore_permissions = True
		audit.flags.cancelled_by_appeal = True
		audit.add_comment("Info", comment)
		audit.cancel()
