"""One-time emails for audits and appeals of the last week that were raised before the app sent emails.

Employees hear about a charge they have not appealed, and the panel about appeals it has not decided.
"""

import frappe
from frappe.utils import add_days, cint, nowdate

from aerele_timesheet_social_contract.compliance import APPEAL_DOCTYPE, AUDIT_DOCTYPE, get_settings
from aerele_timesheet_social_contract.notifications import queue_appeal_raised, queue_audit_charged

LOOKBACK_DAYS = 7


def execute():
	if not cint(get_settings().enabled):
		return

	since = add_days(nowdate(), -LOOKBACK_DAYS)
	for audit in get_open_audits(since):
		queue_audit_charged(audit)
	for appeal in get_open_appeals(since):
		queue_appeal_raised(appeal)


def get_open_audits(since) -> list[str]:
	"""Charged audits nobody has appealed. An audit re-issued by an appeal is already decided."""
	audits = frappe.get_all(
		AUDIT_DOCTYPE,
		filters={"docstatus": 1, "contribution": [">", 0], "posting_date": [">=", since]},
		pluck="name",
		order_by="name",
	)
	if not audits:
		return []

	appeals = frappe.get_all(
		APPEAL_DOCTYPE,
		filters={"docstatus": ["<", 2]},
		or_filters={"audit": ["in", audits], "revised_audit": ["in", audits]},
		fields=["audit", "revised_audit"],
	)
	appealed = {name for row in appeals for name in (row.audit, row.revised_audit)}
	return [audit for audit in audits if audit not in appealed]


def get_open_appeals(since) -> list[str]:
	"""Appeals still waiting for the panel, against an audit that still stands."""
	appeals = frappe.get_all(
		APPEAL_DOCTYPE,
		filters={"docstatus": 0, "raised_on": [">=", since]},
		fields=["name", "audit"],
		order_by="name",
	)
	if not appeals:
		return []

	standing = set(
		frappe.get_all(
			AUDIT_DOCTYPE,
			filters={"name": ["in", [row.audit for row in appeals]], "docstatus": 1},
			pluck="name",
		)
	)
	return [row.name for row in appeals if row.audit in standing]
