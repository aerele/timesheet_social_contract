"""Fill the Missed Days table of appeals raised before it existed.

Each appeal gets its audit's late days with the system's evidence. Decided appeals also get the
decision for each day from their stored votes. Nothing is posted and no hooks run.
"""

import frappe
from frappe.utils import getdate

from aerele_timesheet_social_contract.compliance import (
	APPEAL_DOCTYPE,
	appeal_decision,
	decide_days,
	get_settings,
)
from aerele_timesheet_social_contract.timesheet_social_contract.doctype.timesheet_contribution_appeal.timesheet_contribution_appeal import (
	get_missed_day_rows,
)


def execute():
	filled = set(
		frappe.get_all("Timesheet Appeal Day", filters={"parenttype": APPEAL_DOCTYPE}, pluck="parent")
	)
	required = get_settings().votes_required
	for appeal in frappe.get_all(APPEAL_DOCTYPE, fields=["name", "audit", "docstatus", "decision"]):
		if appeal.name in filled or not appeal.audit:
			continue

		rows = get_missed_day_rows(appeal.audit)
		results = {}
		if appeal.docstatus > 0:
			votes = frappe.get_all(
				"Timesheet Appeal Vote",
				filters={"parent": appeal.name, "parenttype": APPEAL_DOCTYPE},
				fields=["panel_member", "date", "vote"],
			)
			results = decide_days(
				[getdate(row["date"]) for row in rows],
				[(v.panel_member, getdate(v.date) if v.date else None, v.vote) for v in votes],
				required,
			)
			if appeal_decision(results) != appeal.decision:
				# Votes required has changed since the decision; leave the days undecided.
				results = {}

		for idx, row in enumerate(rows, start=1):
			day = frappe.get_doc(
				{
					"doctype": "Timesheet Appeal Day",
					"parent": appeal.name,
					"parenttype": APPEAL_DOCTYPE,
					"parentfield": "missed_days",
					"idx": idx,
					"docstatus": appeal.docstatus,
					"decision": results.get(getdate(row["date"])) or "",
					**row,
				}
			)
			day.db_insert()
