"""Record each charged day's share of the contribution on audits posted before contributions were
dated per day, so the monthly cap, now counted by the month of each day, includes them.

Only the day rows are updated. The Additional Salary already posted for the week is left as it is.
"""

import frappe
from frappe.utils import flt, getdate

from aerele_timesheet_social_contract.compliance import (
	AUDIT_DAY_DOCTYPE,
	AUDIT_DOCTYPE,
	allocate,
	split_contribution,
)


def execute():
	audits = frappe.get_all(
		AUDIT_DOCTYPE,
		filters={"docstatus": ["in", [1, 2]], "contribution": [">", 0]},
		fields=["name", "contribution", "calculated_contribution"],
	)
	for audit in audits:
		days = frappe.get_all(
			AUDIT_DAY_DOCTYPE,
			filters={"parent": audit.name, "parenttype": AUDIT_DOCTYPE, "parentfield": "days"},
			fields=["name", "date", "is_working_day", "compliant", "waived", "contribution"],
		)
		if any(flt(day.contribution) for day in days):
			continue

		charged = [day for day in days if day.is_working_day and not day.compliant and not day.waived]
		amounts = allocate(
			split_contribution(
				[day.date for day in charged], audit.calculated_contribution or audit.contribution
			),
			audit.contribution,
		)
		for day in charged:
			frappe.db.set_value(
				AUDIT_DAY_DOCTYPE,
				day.name,
				"contribution",
				amounts.get(getdate(day.date), 0),
				update_modified=False,
			)
