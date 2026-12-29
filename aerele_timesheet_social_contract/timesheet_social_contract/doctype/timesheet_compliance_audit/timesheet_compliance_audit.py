# Copyright (c) 2026, Aerele Technologies Private Limited and contributors
# For license information, please see license.txt

from datetime import timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, flt, getdate, now_datetime, nowdate

from aerele_timesheet_social_contract.compliance import (
	APPEAL_DOCTYPE,
	AUDIT_DOCTYPE,
	WeekContext,
	allocate,
	apply_monthly_cap_by_day,
	get_charged_by_month,
	get_deadline,
	get_excluded_employees,
	get_settings,
	split_contribution,
	summarise_days,
)
from aerele_timesheet_social_contract.notifications import queue_audit_charged


class TimesheetComplianceAudit(Document):
	"""An appeal re-issues an audit with flags set on the in-memory document it inserts and submits:

	- keep_days: keep the copied day rows instead of auditing the week again from live data.
	- keep_amounts: also keep the copied contribution exactly (restoring the original charge).
	- max_contribution: never charge more than the audit it replaces.
	- reissued_by_appeal: the week was already audited, so exclusions and the effective date
	  added since then do not block it.
	"""

	def validate(self):
		self.validate_week()
		self.validate_duplicate()
		if self.docstatus == 0:
			if self.flags.keep_days:
				self.set_totals_from_days()
			else:
				self.run_audit()

	def before_submit(self):
		# The cap depends on other audits submitted since this one was calculated.
		if self.flags.keep_days:
			self.set_totals_from_days()
		else:
			self.set_contribution()

	def before_cancel(self):
		if self.flags.cancelled_by_appeal:
			return

		appeal = frappe.db.get_value(APPEAL_DOCTYPE, {"revised_audit": self.name, "docstatus": 1}, "name")
		if appeal:
			frappe.throw(
				_("This audit was created by appeal {0}. Cancel the appeal instead.").format(
					frappe.get_desk_link(APPEAL_DOCTYPE, appeal)
				)
			)

	def on_submit(self):
		if flt(self.contribution) > 0:
			self.make_contribution_salary()
			# After a partly accepted appeal the employee gets the panel's decision instead. An audit
			# that restores the original charge (keep_amounts) is a new charge to them.
			if not self.flags.reissued_by_appeal or self.flags.keep_amounts:
				queue_audit_charged(self.name)

	def on_cancel(self):
		# Additional Salary and appeals point back at the audit; cancelling the audit handles them itself.
		# Frappe reads this list from the document instance, so a class attribute would be ignored.
		self.ignore_linked_doctypes = ("Additional Salary", "Timesheet Contribution Appeal")
		self.reverse_contribution_salary()

	def validate_week(self):
		week_start = getdate(self.week_start)
		if week_start.weekday() != 0:
			frappe.throw(_("Week Start must be a Monday."))

		self.week_end = week_start + timedelta(days=6)
		settings = get_settings()

		reissued = self.flags.reissued_by_appeal
		if not reissued and getdate(self.week_end) < getdate(settings.effective_from):
			frappe.throw(_("This week ends before the social contract's effective date."))

		last_deadline = get_deadline(getdate(self.week_end), None, settings)
		if now_datetime() <= last_deadline:
			frappe.throw(
				_(
					"This week can be audited only after {0}, when its last submission deadline has passed."
				).format(frappe.format_value(last_deadline, {"fieldtype": "Datetime"}))
			)

		if not reissued and self.employee in get_excluded_employees(settings):
			frappe.throw(_("Employee {0} is excluded from the social contract.").format(self.employee))

	def validate_duplicate(self):
		existing = frappe.db.exists(
			AUDIT_DOCTYPE,
			{
				"employee": self.employee,
				"week_start": self.week_start,
				"docstatus": ["<", 2],
				"name": ["!=", self.name],
			},
		)
		if existing:
			frappe.throw(
				_("Audit {0} already exists for this employee and week.").format(
					frappe.get_desk_link(AUDIT_DOCTYPE, existing)
				),
				frappe.DuplicateEntryError,
			)

	def run_audit(self, context: WeekContext | None = None):
		context = context or self.flags.week_context
		if not context:
			employee = frappe.db.get_value(
				"Employee",
				self.employee,
				["name", "company", "date_of_joining", "relieving_date"],
				as_dict=True,
			)
			context = WeekContext(get_settings(), self.week_start, [employee])

		result = context.evaluate(self.employee)
		self.working_days = result["working_days"]
		self.compliant_days = result["compliant_days"]
		self.non_compliant_days = result["non_compliant_days"]
		self.calculated_contribution = result["calculated_contribution"]

		self.set("days", [])
		for day in result["days"]:
			self.append("days", day)

		self.set_contribution()

	def set_totals_from_days(self):
		"""Totals from the day rows as they are, for an audit re-issued by an appeal. With keep_amounts
		the copied day amounts are restored as they were, still within the monthly cap."""
		if not self.flags.keep_amounts:
			self.update(summarise_days(self.days, get_settings()))
		self.set_contribution()

	def charged_days(self) -> list:
		return [d for d in self.days if d.is_working_day and not d.compliant and not d.waived]

	def set_contribution(self):
		"""Share the week's contribution over its charged days and cap each day by its own month."""
		charged = self.charged_days()
		if self.flags.keep_amounts:
			# The copied amounts are what is restored; validate and submit both cap them afresh.
			if self.flags.restored_amounts is None:
				self.flags.restored_amounts = {getdate(d.date): flt(d.contribution) for d in charged}
				if not any(self.flags.restored_amounts.values()):
					# Audits posted before contributions were held per day: share the week's total.
					self.flags.restored_amounts = allocate(
						split_contribution(
							[d.date for d in charged], self.calculated_contribution or self.contribution
						),
						self.contribution,
					)
			amounts = dict(self.flags.restored_amounts)
		else:
			amounts = split_contribution([d.date for d in charged], self.calculated_contribution)

		already = get_charged_by_month(self.employee, list(amounts), exclude=self.name)
		amounts, self.cap_note = apply_monthly_cap_by_day(amounts, already, flt(get_settings().monthly_cap))

		ceiling = self.flags.max_contribution
		if ceiling is not None and sum(amounts.values()) > flt(ceiling):
			# The monthly cap may have more room now than when the replaced audit was charged; an
			# appeal must never raise the charge.
			amounts = allocate(amounts, ceiling)
			self.cap_note = _("Kept at {0}, the contribution of the audit this one replaces.").format(
				frappe.format_value(ceiling, {"fieldtype": "Currency"})
			)

		for day in self.days:
			day.contribution = amounts.get(getdate(day.date), 0)
		self.contribution = flt(sum(amounts.values()), 2)

	def get_payroll_date(self, work_date):
		"""The work date the contribution is for, or the first day after the last processed payroll
		when that date's payroll has already been run, so the deduction is never missed. Never before
		the employee's first salary structure, which HRMS needs for an Additional Salary."""
		payroll_date = getdate(work_date)
		first_structure = frappe.get_all(
			"Salary Structure Assignment",
			filters={"employee": self.employee, "docstatus": 1},
			pluck="from_date",
			order_by="from_date asc",
			limit=1,
		)
		if first_structure and payroll_date < getdate(first_structure[0]):
			payroll_date = getdate(first_structure[0])

		processed_until = frappe.get_all(
			"Salary Slip",
			filters={"employee": self.employee, "docstatus": 1, "end_date": [">=", payroll_date]},
			pluck="end_date",
			order_by="end_date desc",
			limit=1,
		)
		if processed_until:
			payroll_date = getdate(add_days(processed_until[0], 1))

		relieving_date = frappe.db.get_value("Employee", self.employee, "relieving_date")
		if relieving_date and payroll_date > getdate(relieving_date):
			payroll_date = getdate(relieving_date)
		return payroll_date

	def make_contribution_salary(self):
		"""One Additional Salary per charged day, dated on that day."""
		settings = get_settings()
		for day in self.days:
			if flt(day.contribution) <= 0:
				continue
			additional_salary = make_additional_salary(
				self,
				component=settings.deduction_component,
				amount=day.contribution,
				payroll_date=self.get_payroll_date(day.date),
				submit=settings.submit_additional_salary,
			)
			day.db_set("additional_salary", additional_salary.name)

	def reverse_contribution_salary(self):
		for day in self.days:
			if day.additional_salary:
				removed, refund = reverse_additional_salary(self, day.additional_salary)
				if removed:
					day.db_set("additional_salary", None)
				if refund:
					day.db_set("refund_additional_salary", refund)

		# Audits posted before contributions were dated per day hold one Additional Salary for the week.
		if self.additional_salary:
			removed, refund = reverse_additional_salary(self, self.additional_salary)
			if removed:
				self.db_set("additional_salary", None)
			if refund:
				self.db_set("refund_additional_salary", refund)


def reverse_additional_salary(audit, name: str) -> tuple[bool, str | None]:
	"""Undo one contribution: delete it while a draft, cancel it while unpaid, refund it in the next
	payroll once a salary slip has deducted it. Returns (deleted, refund name)."""
	additional_salary = frappe.get_doc("Additional Salary", name)
	if additional_salary.docstatus == 0:
		additional_salary.flags.ignore_permissions = True
		additional_salary.delete()
		return True, None

	if additional_salary.docstatus == 2:
		return False, None

	if is_paid_in_salary_slip(additional_salary.name):
		settings = get_settings()
		refund = make_additional_salary(
			audit,
			component=settings.refund_component,
			amount=additional_salary.amount,
			payroll_date=audit.get_payroll_date(
				max(getdate(nowdate()), getdate(additional_salary.payroll_date))
			),
			submit=settings.submit_additional_salary,
			refund=True,
		)
		return False, refund.name

	additional_salary.flags.ignore_permissions = True
	additional_salary.flags.ignore_links = True
	additional_salary.cancel()
	return False, None


def is_paid_in_salary_slip(additional_salary: str) -> bool:
	return bool(
		frappe.db.exists(
			"Salary Detail",
			{"additional_salary": additional_salary, "parenttype": "Salary Slip", "docstatus": 1},
		)
	)


def get_employee_currency(employee: str, company: str) -> str:
	return frappe.db.get_value(
		"Salary Structure Assignment",
		{"employee": employee, "docstatus": 1},
		"currency",
		order_by="from_date desc",
	) or frappe.get_cached_value("Company", company, "default_currency")


def make_additional_salary(
	audit, component: str, amount: float, payroll_date, submit: bool = True, refund: bool = False
):
	"""Additional Salary for an audit. Only users who can submit or cancel the audit reach this,
	so the Additional Salary itself is created without the user's payroll permissions.

	A refund is made while the audit is being cancelled, so its reference to the audit would fail
	Frappe's cancelled-link check; its other links come from the audit and the settings. Link checks
	also fill fetched fields, so they are set here: HRMS pays an Additional Salary only when its
	type matches the component's."""
	employee = frappe.db.get_value("Employee", audit.employee, ["employee_name", "department"], as_dict=True)
	doc = frappe.new_doc("Additional Salary")
	doc.update(
		{
			"employee": audit.employee,
			"company": audit.company,
			"salary_component": component,
			"type": frappe.get_cached_value("Salary Component", component, "type"),
			"employee_name": employee.employee_name,
			"department": employee.department,
			"amount": flt(amount, 2),
			"payroll_date": payroll_date,
			"currency": get_employee_currency(audit.employee, audit.company),
			"overwrite_salary_structure_amount": 0,
			"ref_doctype": AUDIT_DOCTYPE,
			"ref_docname": audit.name,
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_links = refund
	doc.insert()
	if submit:
		doc.submit()
	return doc
