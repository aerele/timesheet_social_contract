"""Emails about audits and appeals.

Each email is a background job queued after commit, so a problem with an email never blocks an audit
or an appeal. The job reads the document again and stops if its status has changed since, or if it was
rolled back. A failed job is written to the Error Log.
"""

import frappe
from erpnext.setup.doctype.employee.employee import get_employee_emails
from frappe import _
from frappe.utils import add_days, cint, flt, formatdate, get_url_to_form, getdate, nowdate, sanitize_html

from aerele_timesheet_social_contract.compliance import (
	ACCEPTED,
	APPEAL_DOCTYPE,
	AUDIT_DOCTYPE,
	PARTLY_ACCEPTED,
	describe_missed_day,
	get_settings,
)

# --- Queue


def queue_audit_charged(audit: str):
	_queue(send_audit_charged, AUDIT_DOCTYPE, audit)


def queue_appeal_raised(appeal: str):
	_queue(send_appeal_raised, APPEAL_DOCTYPE, appeal)


def queue_appeal_decided(appeal: str):
	_queue(send_appeal_decided, APPEAL_DOCTYPE, appeal)


def _queue(send, doctype: str, name: str):
	try:
		frappe.enqueue(send, queue="short", enqueue_after_commit=True, name=name)
	except Exception:
		# The audit or appeal matters more than its email.
		frappe.log_error(
			title=_("Timesheet social contract email not queued"),
			reference_doctype=doctype,
			reference_name=name,
		)


# --- Send


def send_audit_charged(name: str):
	"""To the employee: the week's contribution and the days it is for."""
	audit = _get_doc(AUDIT_DOCTYPE, name, docstatus=1)
	if not audit or flt(audit.contribution) <= 0:
		return

	window = cint(get_settings().appeal_window_days)
	appeal_by = getdate(add_days(audit.posting_date, window)) if window else None
	_send(
		audit,
		recipients=_employee_recipients(audit),
		subject=_("Timesheet audit {0}: contribution of {1}").format(
			_week(audit.week_start), _money(audit.contribution)
		),
		template="timesheet_audit_charged",
		args={
			"employee_name": audit.employee_name,
			"week": _week(audit.week_start),
			"contribution": _money(audit.contribution),
			"days": [
				{
					"date": formatdate(day.date),
					"weekday": _(day.weekday),
					"amount": _money(day.contribution),
					"reason": describe_missed_day(day),
				}
				for day in audit.charged_days()
			],
			"cap_note": audit.cap_note,
			"can_appeal": not appeal_by or appeal_by >= getdate(nowdate()),
			"appeal_by": formatdate(appeal_by) if appeal_by else None,
		},
	)


def send_appeal_raised(name: str):
	"""To each panel member, except the employee who appeals: an appeal is waiting for their vote."""
	# The appeal controller imports this module.
	from aerele_timesheet_social_contract.timesheet_social_contract.doctype.timesheet_contribution_appeal.timesheet_contribution_appeal import (
		get_panel_members,
	)

	appeal = _get_doc(APPEAL_DOCTYPE, name, docstatus=0)
	if not appeal:
		return

	employee_user = frappe.db.get_value("Employee", appeal.employee, "user_id")
	members = [member for member in get_panel_members() if member != employee_user]
	_send(
		appeal,
		recipients=frappe.get_all("User", filters={"name": ["in", members]}, pluck="email"),
		subject=_("Appeal to review: {0}, {1}").format(appeal.employee_name, _week(appeal.week_start)),
		template="timesheet_appeal_raised",
		args={
			"employee_name": appeal.employee_name,
			"week": _week(appeal.week_start),
			"contribution": _money(appeal.contribution),
			"reason": sanitize_html(appeal.reason or "", always_sanitize=True),
			"days": [
				{
					"date": formatdate(day.date),
					"weekday": _(day.weekday),
					"system_reason": day.system_reason,
					"reason_type": day.reason_type,
					"type_identified": day.type_identified,
					"explanation": day.explanation,
					"system_check": _(day.system_check) if day.system_check else "",
					"system_analysis": (day.system_analysis or "").split("\n"),
				}
				for day in appeal.missed_days
			],
			"findings": (appeal.system_findings or "").splitlines(),
		},
	)


def send_appeal_decided(name: str):
	"""To the employee: the panel's decision, its reason and what is charged now."""
	appeal = _get_doc(APPEAL_DOCTYPE, name, docstatus=1)
	if not appeal:
		return

	charged = 0
	if appeal.decision != ACCEPTED:
		audit = appeal.revised_audit if appeal.decision == PARTLY_ACCEPTED else appeal.audit
		charged = flt(frappe.db.get_value(AUDIT_DOCTYPE, audit, "contribution"))

	_send(
		appeal,
		recipients=_employee_recipients(appeal),
		subject=_("Your timesheet appeal for {0}: {1}").format(_week(appeal.week_start), _(appeal.decision)),
		template="timesheet_appeal_decided",
		args={
			"employee_name": appeal.employee_name,
			"week": _week(appeal.week_start),
			"decision": _(appeal.decision),
			"reason": appeal.decision_remarks,
			"days": [
				{"date": formatdate(day.date), "weekday": _(day.weekday), "decision": _(day.decision)}
				for day in appeal.missed_days
			],
			"original": _money(appeal.contribution),
			"charged": _money(charged),
			"reduced": charged < flt(appeal.contribution),
		},
	)


# --- Helpers


def _get_doc(doctype: str, name: str, docstatus: int):
	if frappe.db.get_value(doctype, name, "docstatus") != docstatus:
		return None
	return frappe.get_doc(doctype, name)


def _employee_recipients(doc) -> list[str]:
	return get_employee_emails([doc.employee])


def _send(doc, recipients: list[str], subject: str, template: str, args: dict):
	if not recipients:
		frappe.log_error(
			title=_("Timesheet social contract email has no recipient"),
			message=_("No email address found for {0} {1}.").format(_(doc.doctype), doc.name),
			reference_doctype=doc.doctype,
			reference_name=doc.name,
		)
		return

	frappe.sendmail(
		recipients=recipients,
		subject=subject,
		template=template,
		args={**args, "link": get_url_to_form(doc.doctype, doc.name)},
		reference_doctype=doc.doctype,
		reference_name=doc.name,
		add_unsubscribe_link=0,
	)


def _week(week_start) -> str:
	return _("{0} to {1}").format(formatdate(week_start), formatdate(add_days(week_start, 6)))


def _money(amount) -> str:
	return frappe.format_value(flt(amount), {"fieldtype": "Currency"})
