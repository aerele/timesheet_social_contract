"""Add the reason type and the system check to appeals raised before they existed, open and decided.

The type is read from the wording, as for a new appeal. Rows are written directly: no hooks or emails
run, and decisions, votes, amounts and modified dates stay as they are.
"""

import frappe

from aerele_timesheet_social_contract.appeal_check import APPEAL_DAY_DOCTYPE
from aerele_timesheet_social_contract.compliance import APPEAL_DOCTYPE
from aerele_timesheet_social_contract.setup.install import setup

FIELDS = ("reason_type", "type_identified", "system_check", "system_analysis")


def execute():
	setup()
	for name in frappe.get_all(APPEAL_DOCTYPE, pluck="name", order_by="creation"):
		appeal = frappe.get_doc(APPEAL_DOCTYPE, name)
		appeal.set_system_check([row for row in appeal.missed_days if not row.reason_type])
		for row in appeal.missed_days:
			values = {field: row.get(field) for field in FIELDS}
			frappe.db.set_value(APPEAL_DAY_DOCTYPE, row.name, values, update_modified=False)
		frappe.db.set_value(
			APPEAL_DOCTYPE, name, "system_findings", appeal.system_findings, update_modified=False
		)
