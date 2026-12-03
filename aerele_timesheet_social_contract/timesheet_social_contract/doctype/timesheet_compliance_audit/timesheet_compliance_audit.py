# Copyright (c) 2026, Aerele Technologies Private Limited and contributors
# For license information, please see license.txt

from datetime import timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, now_datetime, nowdate

from aerele_timesheet_social_contract.compliance import (
	APPEAL_DOCTYPE,
	AUDIT_DOCTYPE,
	WeekContext,
	apply_monthly_cap,
	get_contribution_already_charged,
	get_deadline,
	get_excluded_employees,
	get_settings,
	summarise_days,
)


class TimesheetComplianceAudit(Document):
	"""An appeal re-issues an audit with flags set on the in-memory document it inserts and submits:

	- keep_days: keep the copied day rows instead of auditing the week again from live data.
	- keep_amounts: also keep the copied contribution exactly (restoring the original charge).
	- max_contribution: never charge more than the audit it replaces.
	- payroll_date: date of the new Additional Salary, so it lands in a payroll that is still open.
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
		"""Totals from the day rows as they are, for an audit re-issued by an appeal."""
		if self.flags.keep_amounts:
			# The original charge comes back as it was, but other audits may have used the month's cap
			# since it was cancelled, so the cap still limits it.
			already = get_contribution_already_charged(self.employee, self.posting_date, exclude=self.name)
			capped, note = apply_monthly_cap(flt(self.contribution), already, flt(get_settings().monthly_cap))
			if capped < flt(self.contribution):
				self.contribution, self.cap_note = capped, note
			return

		self.update(summarise_days(self.days, get_settings()))
		self.set_contribution()

		ceiling = self.flags.max_contribution
		if ceiling is not None and flt(self.contribution) > flt(ceiling):
			# The monthly cap may have more room now than when the replaced audit was charged; an
			# appeal must never raise the charge.
			self.contribution = flt(ceiling, 2)
			self.cap_note = _("Kept at {0}, the contribution of the audit this one replaces.").format(
				frappe.format_value(ceiling, {"fieldtype": "Currency"})
			)

	def set_contribution(self):
		settings = get_settings()
		already = get_contribution_already_charged(self.employee, self.posting_date, exclude=self.name)
		self.contribution, self.cap_note = apply_monthly_cap(
			flt(self.calculated_contribution), already, flt(settings.monthly_cap)
		)

	def get_payroll_date(self):
		payroll_date = getdate(self.flags.payroll_date or self.posting_date)
		relieving_date = frappe.db.get_value("Employee", self.employee, "relieving_date")
		if relieving_date and payroll_date > getdate(relieving_date):
			payroll_date = getdate(relieving_date)
		return payroll_date

	def make_contribution_salary(self):
		settings = get_settings()
		additional_salary = make_additional_salary(
			self,
			component=settings.deduction_component,
			amount=self.contribution,
			payroll_date=self.get_payroll_date(),
			submit=settings.submit_additional_salary,
		)
		self.db_set("additional_salary", additional_salary.name)

	def reverse_contribution_salary(self):
		if not self.additional_salary:
			return

		additional_salary = frappe.get_doc("Additional Salary", self.additional_salary)
		if additional_salary.docstatus == 0:
			additional_salary.flags.ignore_permissions = True
			additional_salary.delete()
			self.db_set("additional_salary", None)
			return

		if additional_salary.docstatus == 2:
			return

		if is_paid_in_salary_slip(additional_salary.name):
			# Already deducted: refund it in the next payroll.
			settings = get_settings()
			refund = make_additional_salary(
				self,
				component=settings.refund_component,
				amount=additional_salary.amount,
				payroll_date=max(getdate(nowdate()), getdate(additional_salary.payroll_date)),
				submit=settings.submit_additional_salary,
			)
			self.db_set("refund_additional_salary", refund.name)
		else:
			additional_salary.flags.ignore_permissions = True
			additional_salary.flags.ignore_links = True
			additional_salary.cancel()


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


def make_additional_salary(audit, component: str, amount: float, payroll_date, submit: bool = True):
	"""Additional Salary for an audit. Only users who can submit or cancel the audit reach this,
	so the Additional Salary itself is created without the user's payroll permissions."""
	doc = frappe.new_doc("Additional Salary")
	doc.update(
		{
			"employee": audit.employee,
			"company": audit.company,
			"salary_component": component,
			"amount": flt(amount, 2),
			"payroll_date": payroll_date,
			"currency": get_employee_currency(audit.employee, audit.company),
			"overwrite_salary_structure_amount": 0,
			"ref_doctype": AUDIT_DOCTYPE,
			"ref_docname": audit.name,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	if submit:
		doc.submit()
	return doc
