"""Weekly audit: creates one Timesheet Compliance Audit per employee for a week."""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, getdate, nowdate

from aerele_timesheet_social_contract.compliance import (
	ACCEPTED,
	APPEAL_DOCTYPE,
	AUDIT_DOCTYPE,
	WeekContext,
	get_employees_for_week,
	get_excluded_employees,
	get_latest_auditable_week_end,
	get_settings,
	get_weeks_to_audit,
)


def run_weekly_audit():
	"""Scheduler entry point (every Tuesday): audits the latest week whose deadlines have passed, after
	any earlier week that a missed run left without audits."""
	settings = get_settings()
	if not cint(settings.enabled):
		return

	week_end = get_latest_auditable_week_end(settings)
	if week_end < getdate(settings.effective_from):
		return

	audited_weeks = frappe.get_all(AUDIT_DOCTYPE, pluck="week_start", distinct=True, order_by=None)
	for week_start in get_weeks_to_audit(
		audited_weeks, week_end - timedelta(days=6), settings.effective_from
	):
		create_audits_for_week(week_start)


def get_employees_cleared_by_appeal(week_start) -> set[str]:
	"""Employees whose audit for the week was cancelled by an accepted appeal: the panel has decided
	the week, so it must not be charged again."""
	Appeal = frappe.qb.DocType(APPEAL_DOCTYPE)
	Audit = frappe.qb.DocType(AUDIT_DOCTYPE)
	return set(
		frappe.qb.from_(Appeal)
		.join(Audit)
		.on(Appeal.audit == Audit.name)
		.select(Audit.employee)
		.where(
			(Audit.week_start == week_start)
			& (Audit.docstatus == 2)
			& (Appeal.docstatus == 1)
			& (Appeal.decision == ACCEPTED)
		)
		.run(pluck=True)
	)


def create_audits_for_week(week_start, posting_date=None) -> dict:
	"""Creates (and, if configured, submits) audits for every employee without one for the week,
	except those the panel cleared for the week by accepting their appeal.

	Each employee is handled inside its own savepoint, so one failure (for example a missing
	Salary Structure Assignment) does not stop the others. Failures go to the Error Log.
	"""
	settings = get_settings()
	week_start = getdate(week_start)
	week_end = week_start + timedelta(days=6)
	posting_date = getdate(posting_date or nowdate())

	done = get_employees_cleared_by_appeal(week_start)
	done.update(
		frappe.get_all(
			AUDIT_DOCTYPE,
			filters={"week_start": week_start, "docstatus": ["<", 2]},
			pluck="employee",
		)
	)
	employees = [
		e
		for e in get_employees_for_week(
			settings.company, week_start, week_end, get_excluded_employees(settings)
		)
		if e.name not in done
	]
	if not employees:
		return {"created": 0, "failed": 0}

	context = WeekContext(settings, week_start, employees)
	created = failed = 0
	for employee in employees:
		savepoint = f"tsca_{frappe.scrub(employee.name)}"
		frappe.db.savepoint(savepoint)
		try:
			audit = frappe.new_doc(AUDIT_DOCTYPE)
			audit.update({"employee": employee.name, "week_start": week_start, "posting_date": posting_date})
			audit.flags.week_context = context
			audit.flags.ignore_permissions = True
			audit.insert()
			if cint(settings.auto_submit_audit):
				audit.submit()
			created += 1
		except Exception:
			frappe.db.rollback(save_point=savepoint)
			failed += 1
			frappe.log_error(
				title=_("Timesheet compliance audit failed for {0}").format(employee.name),
				reference_doctype="Employee",
				reference_name=employee.name,
			)

	return {"created": created, "failed": failed}
