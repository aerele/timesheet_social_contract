"""Cancelling an audit must not be blocked by its own appeal or Additional Salary.

An accepted appeal cancels its audit while the appeal itself is being submitted, so the appeal
is already a submitted document linked to the audit. Frappe's back-link check reads
`ignore_linked_doctypes` with `doc.get()`, which sees only instance attributes.
"""

from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from aerele_timesheet_social_contract.compliance import AUDIT_DOCTYPE


class TestAuditCancel(UnitTestCase):
	def test_cancel_ignores_appeal_and_additional_salary_links(self):
		audit = frappe.new_doc(AUDIT_DOCTYPE)
		with patch.object(type(audit), "reverse_contribution_salary"):
			audit.on_cancel()

		ignored = audit.get("ignore_linked_doctypes") or ()
		self.assertIn("Timesheet Contribution Appeal", ignored)
		self.assertIn("Additional Salary", ignored)


MODULE = "aerele_timesheet_social_contract.timesheet_social_contract.doctype.timesheet_compliance_audit.timesheet_compliance_audit"


class TestReissuedAudit(UnitTestCase):
	"""An audit re-issued by an appeal keeps its days and never charges more than the one it replaces.

	Amounts are held per charged day (dated per day since 4 Dec 2026); the totals asserted are the
	same as before, and each test also checks how they are shared over the days.
	"""

	def make_audit(self, waived=("2026-11-15",), **flags):
		audit = frappe.new_doc(AUDIT_DOCTYPE)
		audit.employee = "EMP-1"
		audit.posting_date = "2026-11-21"
		for on in ("2026-11-13", "2026-11-15"):
			audit.append(
				"days", {"date": on, "is_working_day": 1, "compliant": 0, "waived": int(on in waived)}
			)
		audit.flags.update(flags)
		return audit

	def settings(self):
		return frappe._dict(base_amount=5000, per_day_factor=0.15, full_week_factor=1, monthly_cap=20000)

	def totals(self, audit, charged_by_month=None):
		with (
			patch(f"{MODULE}.get_settings", return_value=self.settings()),
			patch(f"{MODULE}.get_charged_by_month", return_value=charged_by_month or {}),
		):
			audit.set_totals_from_days()
			audit.before_submit()
		return [d.contribution for d in audit.days]

	def test_totals_come_from_the_days(self):
		audit = self.make_audit(keep_days=True)
		self.assertEqual(self.totals(audit), [750, 0])
		self.assertEqual(audit.non_compliant_days, 1)
		self.assertEqual(audit.contribution, 750)

	def test_never_charges_more_than_the_replaced_audit(self):
		# The replaced audit was cut to 500 by the monthly cap; the cap has more room now.
		audit = self.make_audit(keep_days=True, max_contribution=500)
		self.assertEqual(self.totals(audit), [500, 0])
		self.assertEqual(audit.contribution, 500)
		self.assertTrue(audit.cap_note)

	def restore(self, charged_by_month=None):
		audit = self.make_audit(waived=(), keep_days=True, keep_amounts=True)
		audit.calculated_contribution = audit.contribution = 1500
		for day in audit.days:
			day.contribution = 750
		return audit, self.totals(audit, charged_by_month)

	def test_restore_keeps_the_copied_amounts(self):
		audit, days = self.restore()
		self.assertEqual(days, [750, 750])
		self.assertEqual(audit.contribution, 1500)
		self.assertFalse(audit.cap_note)

	def test_restore_of_an_audit_posted_before_day_amounts(self):
		# Older audits hold only the week's total; it is shared over the charged days.
		audit = self.make_audit(waived=(), keep_days=True, keep_amounts=True)
		audit.calculated_contribution = audit.contribution = 1500
		self.assertEqual(self.totals(audit), [750, 750])
		self.assertEqual(audit.contribution, 1500)

	def test_restore_stays_within_the_monthly_cap(self):
		# Other audits charged 19,000 in November after the original was cancelled.
		audit, days = self.restore({(2026, 11): 19000})
		self.assertEqual(days, [750, 250])
		self.assertEqual(audit.contribution, 1000)
		self.assertTrue(audit.cap_note)


class TestPayrollDate(UnitTestCase):
	"""Each charged day is deducted in the payroll of its own date, or the next one still open."""

	def payroll_date(self, processed_until=None, relieving_date=None, first_structure="2025-01-01"):
		audit = frappe.new_doc(AUDIT_DOCTYPE)
		audit.employee = "EMP-1"
		found = {"Salary Slip": processed_until, "Salary Structure Assignment": first_structure}

		def get_all(doctype, *args, **kwargs):
			return [found[doctype]] if found.get(doctype) else []

		with (
			patch("frappe.get_all", side_effect=get_all),
			patch("frappe.db.get_value", return_value=relieving_date),
		):
			return str(audit.get_payroll_date("2026-11-25"))

	def test_the_timesheet_date(self):
		self.assertEqual(self.payroll_date(), "2026-11-25")

	def test_after_the_last_processed_payroll(self):
		self.assertEqual(self.payroll_date(processed_until="2026-11-30"), "2026-12-01")

	def test_not_before_the_first_salary_structure(self):
		# HRMS refuses an Additional Salary dated before the employee's first salary structure.
		self.assertEqual(self.payroll_date(first_structure="2026-12-01"), "2026-12-01")

	def test_not_after_relieving(self):
		self.assertEqual(
			self.payroll_date(processed_until="2026-11-30", relieving_date="2026-11-28"), "2026-11-28"
		)


class TestCancelledByPanel(UnitTestCase):
	"""The report's Cancelled by Panel nets each chain of appeal amendments as a whole."""

	def cancelled(self, cancelled, amendments):
		from aerele_timesheet_social_contract.timesheet_social_contract.report.social_contract_contributions.social_contract_contributions import (
			get_cancelled_by_chain,
		)

		rows = [
			frappe._dict(name=n, employee="EMP-1", amended_from=f, posting_date=d, contribution=c)
			for n, f, d, c in cancelled
		]
		live = [frappe._dict(amended_from=f, posting_date=d, contribution=c) for f, d, c in amendments]
		with patch("frappe.get_all", return_value=live):
			return get_cancelled_by_chain(rows).get("EMP-1", 0.0)

	def test_partly_accepted(self):
		# 1,500 with one day waived: A-1 charges 750.
		self.assertEqual(self.cancelled([("A", None, "2026-11-21", 1500)], [("A", "2026-11-21", 750)]), 750)

	def test_partly_accepted_then_restored(self):
		cancelled = [("A", None, "2026-11-21", 1500), ("A-1", "A", "2026-11-21", 750)]
		amendments = [("A", "2026-11-21", 750), ("A-1", "2026-11-21", 1500)]
		self.assertEqual(self.cancelled(cancelled, amendments), 0)

	def test_restored_then_accepted_in_full(self):
		cancelled = [
			("A", None, "2026-11-21", 1500),
			("A-1", "A", "2026-11-21", 750),
			("A-2", "A-1", "2026-11-21", 1500),
		]
		amendments = [("A", "2026-11-21", 750), ("A-1", "2026-11-21", 1500)]
		self.assertEqual(self.cancelled(cancelled, amendments), 1500)

	def test_a_higher_re_audit_does_not_hide_another_week(self):
		# Week 1 re-audited by hand from 500 to 1,000 on another date; week 2 cancelled by an appeal.
		cancelled = [("A", None, "2026-11-07", 500), ("B", None, "2026-11-14", 1000)]
		amendments = [("A", "2026-11-20", 1000)]
		self.assertEqual(self.cancelled(cancelled, amendments), 1500)
