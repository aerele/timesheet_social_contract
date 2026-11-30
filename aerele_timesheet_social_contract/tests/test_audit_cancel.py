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
