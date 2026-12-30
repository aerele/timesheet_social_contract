# Copyright (c) 2026, Aerele Technologies Private Limited and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, date_diff, formatdate, getdate, nowdate

from aerele_timesheet_social_contract.appeal_check import CANNOT_VERIFY, check_appeal, load_records
from aerele_timesheet_social_contract.compliance import (
	ACCEPTED,
	AUDIT_DAY_DOCTYPE,
	AUDIT_DOCTYPE,
	PANEL_ROLE,
	PARTLY_ACCEPTED,
	REJECTED,
	appeal_decision,
	decide_days,
	describe_missed_day,
	get_settings,
	missing_vote_rows,
)
from aerele_timesheet_social_contract.notifications import queue_appeal_decided, queue_appeal_raised
from aerele_timesheet_social_contract.reason_types import identify_reason_types, read_appeal


class TimesheetContributionAppeal(Document):
	def onload(self):
		# Show the panel's empty vote rows and a fresh system check (leave may have been approved since)
		# as soon as a draft is opened; saving keeps them.
		if self.docstatus == 0 and self.audit:
			self.set_vote_rows()
			self.set_system_check()

	def validate(self):
		self.validate_audit()
		is_raised = self.is_new() and not self.is_panel_amendment()
		if is_raised:
			self.validate_appeal_window()
		self.set_missed_days()
		unread = self.get_unread_days()
		is_checked = self.set_system_check(unread)
		if is_raised and is_checked:
			self.validate_reason_type()
		self.show_identified_types(unread)
		if self.docstatus == 0:
			self.set_vote_rows()
		self.validate_votes()
		self.set_decision()

	def after_insert(self):
		queue_appeal_raised(self.name)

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

		if not (self.decision_remarks or "").strip():
			frappe.throw(
				_("Enter the panel's reason in Decision Remarks. It is emailed to the employee."),
				frappe.MandatoryError,
			)

		for row in self.votes:
			if not row.vote and (row.remarks or row.is_substitute):
				frappe.throw(
					_("Row {0}: pick a vote for {1} or remove the row.").format(row.idx, row.panel_member)
				)

		# The rows pre-filled for panel members who did not vote are not part of the decision.
		self.votes = [row for row in self.votes if row.vote]
		for idx, row in enumerate(self.votes, start=1):
			row.idx = idx

	def on_submit(self):
		if self.decision == ACCEPTED:
			self._cancel_audit(
				self.audit, _("Cancelled after appeal {0} was accepted by the panel.").format(self.name)
			)
		elif self.decision == PARTLY_ACCEPTED:
			self._waive_accepted_days()
		queue_appeal_decided(self.name)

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

	def get_votes(self) -> list[tuple]:
		return [(row.panel_member, getdate(row.date) if row.date else None, row.vote) for row in self.votes]

	def get_day_results(self) -> dict:
		return decide_days(self.get_appealed_dates(), self.get_votes(), get_settings().votes_required)

	def set_decision(self):
		results = self.get_day_results()
		self.decision = appeal_decision(results)
		for row in self.missed_days:
			row.decision = results.get(getdate(row.date)) or ""

	def set_missed_days(self):
		"""The audit's late days with the system's evidence. The employee's reason type, explanation and
		evidence are kept for the same date; the system's columns are always filled again."""
		entered = {getdate(row.date): row for row in self.missed_days}
		self.missed_days = []
		for day in get_missed_day_rows(self.audit):
			previous = entered.get(getdate(day["date"]))
			if previous:
				day.update(
					reason_type=previous.reason_type,
					explanation=previous.explanation,
					evidence=previous.evidence,
				)
			self.append("missed_days", day)

	def get_unread_days(self) -> list:
		"""The days whose reason type is still to be read from the employee's text. A type the employee
		picked or cleared stays as it is, unless the day has no type and its text has changed."""
		before = self.get_doc_before_save()
		saved = {getdate(row.date): row for row in before.missed_days} if before else {}
		is_reworded = not before or before.reason != self.reason
		days = []
		for row in self.missed_days:
			old = saved.get(getdate(row.date))
			is_same = row.reason_type and old and old.reason_type == row.reason_type
			row.type_identified = cint(is_same and old.type_identified)
			is_new_text = is_reworded or not old or (old.explanation or "") != (row.explanation or "")
			if not row.reason_type and is_new_text:
				days.append(row)

		return days

	def show_identified_types(self, days: list):
		added = self.flags.added_reason_types or []
		identified = [
			"{0}: {1}{2}".format(
				formatdate(row.date), row.reason_type, _(" (new)") if row.reason_type in added else ""
			)
			for row in days
			if row.reason_type
		]
		if identified:
			frappe.msgprint(
				_("Reason type set from your text: {0}. You can change it in Missed Days.").format(
					", ".join(identified)
				),
				alert=True,
			)

	def set_system_check(self, unread=()) -> bool:
		"""Reads the reason type of the `unread` days and checks each day's reason against ERP records.
		Returns False if that failed, which never blocks the appeal."""
		if not self.missed_days:
			self.system_findings = ""
			return True

		try:
			records, readings = load_records(self), read_appeal(self)
			self.flags.added_reason_types = identify_reason_types(records, readings, unread)
			check_appeal(self, records, readings)
			return True
		except Exception:
			self.log_error(_("Timesheet appeal reason not checked"))
			for row in self.missed_days:
				row.system_check = CANNOT_VERIFY
				row.system_analysis = _("The check could not be completed. The error has been logged.")
			self.system_findings = ""
			return False

	def set_vote_rows(self):
		"""An empty row for each panel member and appealed day, so a member only picks a vote."""
		appealed = set(self.get_appealed_dates())
		voted = {
			(row.panel_member, getdate(row.date) if row.date else None) for row in self.votes if row.vote
		}
		whole_week = {member for member, day in voted if day is None}
		employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
		members = [member for member in get_panel_members() if member != employee_user]
		# Empty rows the system added are refreshed; a row someone wrote in (remarks, substitute) stays.
		self.votes = [
			row
			for row in self.votes
			if row.vote
			or row.remarks
			or row.is_substitute
			or (
				row.date
				and getdate(row.date) in appealed
				and row.panel_member in members
				and row.panel_member not in whole_week
				and (row.panel_member, getdate(row.date)) not in voted
			)
		]

		for member, day in missing_vote_rows(members, sorted(appealed), self.get_votes()):
			self.append("votes", {"panel_member": member, "date": day})
		for idx, row in enumerate(self.votes, start=1):
			row.idx = idx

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

	def validate_reason_type(self):
		if self.missed_days and not any(row.reason_type for row in self.missed_days):
			frappe.throw(
				_(
					"Your text does not say why the timesheet was late. Add your explanation or pick a Reason Type in Missed Days."
				),
				frappe.MandatoryError,
			)

	def validate_votes(self):
		employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
		appealed = set(self.get_appealed_dates())
		seen = set()
		for row in self.votes:
			day = getdate(row.date) if row.date else None
			key = (row.panel_member, day)
			if row.vote and key in seen:
				frappe.throw(
					_("Row {0}: {1} has already voted on {2}.").format(
						row.idx, row.panel_member, formatdate(day) if day else _("every day")
					)
				)
			if row.vote:
				seen.add(key)

			if day and day not in appealed:
				frappe.throw(
					_("Row {0}: {1} is not a late day in audit {2}.").format(
						row.idx, formatdate(day), self.audit
					)
				)

			if row.vote and employee_user and row.panel_member == employee_user:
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

		Like any audit, the new one dates each charged day's Additional Salary on that day, or in the
		next open payroll when that day's payroll has already been run.
		"""
		old = frappe.get_doc(AUDIT_DOCTYPE, source)
		if old.docstatus == 1:
			self._cancel_audit(source, cancel_comment)

		copied = frappe.get_doc(AUDIT_DOCTYPE, template)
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


def get_missed_day_rows(audit: str) -> list[dict]:
	"""The audit's late working days that have not been waived, with the system's evidence."""
	days = frappe.get_all(
		AUDIT_DAY_DOCTYPE,
		filters={
			"parent": audit,
			"parenttype": AUDIT_DOCTYPE,
			"parentfield": "days",
			"is_working_day": 1,
			"compliant": 0,
			"waived": 0,
		},
		fields=[
			"date",
			"weekday",
			"day_type",
			"deadline",
			"first_submission",
			"submitted_hours",
			"on_time_hours",
			"remarks",
		],
		order_by="date",
	)
	return [
		{
			"date": day.date,
			"weekday": day.weekday,
			"day_type": day.day_type,
			"deadline": day.deadline,
			"first_submission": day.first_submission,
			"submitted_hours": day.submitted_hours,
			"on_time_hours": day.on_time_hours,
			"system_reason": describe_missed_day(day),
		}
		for day in days
	]


def panel_users():
	"""Query for enabled users with the Timesheet Panel role."""
	User = frappe.qb.DocType("User")
	HasRole = frappe.qb.DocType("Has Role")
	return (
		frappe.qb.from_(User)
		.join(HasRole)
		.on(HasRole.parent == User.name)
		.distinct()
		.where((HasRole.role == PANEL_ROLE) & (HasRole.parenttype == "User") & (User.enabled == 1))
		.where(User.name.notin(["Administrator", "Guest"]))
		.orderby(User.name)
	), User


def get_panel_members() -> list[str]:
	query, User = panel_users()
	return query.select(User.name).run(pluck=True)


@frappe.whitelist(methods=["GET"])
def get_missed_days(audit: str) -> list[dict]:
	"""Missed days of an audit, shown on a new appeal as soon as the audit is chosen."""
	if not frappe.has_permission(AUDIT_DOCTYPE, "read", audit):
		frappe.throw(_("You can appeal only your own audits."), frappe.PermissionError)
	return get_missed_day_rows(audit)


@frappe.whitelist(methods=["GET"])
@frappe.validate_and_sanitize_search_inputs
def panel_member_query(doctype, txt, searchfield, start, page_len, filters):
	"""Users who can vote: the Timesheet Panel."""
	frappe.only_for([PANEL_ROLE, "System Manager"])
	query, User = panel_users()
	return (
		query.select(User.name, User.full_name)
		.where(User.name.like(f"%{txt}%") | User.full_name.like(f"%{txt}%"))
		.limit(cint(page_len))
		.offset(cint(start))
		.run()
	)
