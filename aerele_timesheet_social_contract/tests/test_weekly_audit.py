"""The scheduled audit: which weeks it runs for and who it leaves out."""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from aerele_timesheet_social_contract import audit, hooks
from aerele_timesheet_social_contract.compliance import (
	ACCEPTED,
	APPEAL_DOCTYPE,
	AUDIT_DOCTYPE,
	REJECTED,
	get_latest_auditable_week_end,
	get_weeks_to_audit,
)

EFFECTIVE = date(2026, 11, 1)
W1, W2, W3, W4 = (date(2026, 11, day) for day in (2, 9, 16, 23))


class TestWeeksToAudit(UnitTestCase):
	def test_runs_on_tuesday(self):
		self.assertEqual(list(hooks.scheduler_events["cron"]), ["30 0 * * 2"])

	def test_tuesday_audits_the_week_that_just_ended(self):
		settings = frappe._dict(grace_days=1)
		self.assertEqual(get_latest_auditable_week_end(settings, date(2027, 1, 5)), date(2027, 1, 3))
		# On Monday, Sunday's timesheets can still be submitted.
		self.assertEqual(get_latest_auditable_week_end(settings, date(2027, 1, 4)), date(2026, 12, 27))

	def test_no_missed_run(self):
		self.assertEqual(get_weeks_to_audit([W1, W2, W3], W4, EFFECTIVE), [W4])

	def test_missed_runs_come_first_oldest_first(self):
		self.assertEqual(get_weeks_to_audit([W1, W2], W4, EFFECTIVE), [W3, W4])
		self.assertEqual(get_weeks_to_audit([W1], W4, EFFECTIVE), [W2, W3, W4])

	def test_gap_before_a_week_audited_by_hand(self):
		self.assertEqual(get_weeks_to_audit([W1, W3], W4, EFFECTIVE), [W2, W4])

	def test_latest_week_is_always_run(self):
		# Employees who failed or were added after a run by hand still get their audit.
		self.assertEqual(get_weeks_to_audit([W1, W2, W3, W4], W4, EFFECTIVE), [W4])

	def test_nothing_before_the_first_audited_week(self):
		self.assertEqual(get_weeks_to_audit([W3], W4, EFFECTIVE), [W4])
		self.assertEqual(get_weeks_to_audit([], W4, EFFECTIVE), [W4])

	def test_nothing_before_the_effective_date(self):
		self.assertEqual(get_weeks_to_audit([W1], W4, date(2026, 11, 16)), [W3, W4])


class TestAcceptedAppeal(IntegrationTestCase):
	"""Rows are for made-up employees in a week long before the contract, and are rolled back."""

	WEEK = "2020-01-06"

	def add(self, employee, audit_docstatus, decision=None, appeal_docstatus=1):
		doc = frappe.new_doc(AUDIT_DOCTYPE)
		doc.update(
			{
				"name": f"TSC-T-{employee}",
				"employee": employee,
				"week_start": self.WEEK,
				"docstatus": audit_docstatus,
			}
		)
		doc.db_insert()
		if decision:
			appeal = frappe.new_doc(APPEAL_DOCTYPE)
			appeal.update(
				{
					"name": f"TSC-P-{employee}",
					"audit": doc.name,
					"employee": employee,
					"decision": decision,
					"docstatus": appeal_docstatus,
				}
			)
			appeal.db_insert()

	def test_only_employees_without_a_decision_are_audited(self):
		self.add("CLEARED", 2, ACCEPTED)
		self.add("HAND-CANCELLED", 2)
		self.add("REJECTED", 1, REJECTED)
		self.add("WITHDRAWN", 2, ACCEPTED, appeal_docstatus=2)
		employees = [
			frappe._dict(name=name) for name in ("CLEARED", "HAND-CANCELLED", "REJECTED", "WITHDRAWN", "NEW")
		]

		with (
			patch.object(audit, "get_employees_for_week", return_value=employees),
			patch.object(audit, "get_settings", return_value=frappe._dict(excluded_employees=[])),
			patch.object(audit, "WeekContext", side_effect=StopIteration) as context,
			self.assertRaises(StopIteration),
		):
			audit.create_audits_for_week(self.WEEK)

		audited = [employee.name for employee in context.call_args.args[2]]
		self.assertEqual(audited, ["HAND-CANCELLED", "WITHDRAWN", "NEW"])

	def test_scheduled_run_covers_the_missed_week(self):
		settings = frappe._dict(enabled=1, effective_from=EFFECTIVE, grace_days=1)
		with (
			patch.object(audit, "get_settings", return_value=settings),
			patch.object(audit, "get_latest_auditable_week_end", return_value=date(2026, 11, 29)),
			patch.object(audit.frappe, "get_all", return_value=[W1, W2]),
			patch.object(audit, "create_audits_for_week") as create,
		):
			audit.run_weekly_audit()
		self.assertEqual([call.args[0] for call in create.call_args_list], [W3, W4])
