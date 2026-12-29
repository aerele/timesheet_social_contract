"""Emails about audits and appeals: who gets one, when, and what it says.

Documents are built in memory and the queue and mail functions are patched, so nothing is sent. The
catch-up tests write a few rows for made-up employees, which are rolled back.
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils import add_days, nowdate

from aerele_timesheet_social_contract import notifications
from aerele_timesheet_social_contract.compliance import (
	ACCEPTED,
	APPEAL_DOCTYPE,
	AUDIT_DOCTYPE,
	PARTLY_ACCEPTED,
	REJECTED,
)
from aerele_timesheet_social_contract.patches import notify_open_audits_and_appeals as catch_up

APP = "aerele_timesheet_social_contract"
DOCTYPES = f"{APP}.timesheet_social_contract.doctype"
AUDIT_MODULE = f"{DOCTYPES}.timesheet_compliance_audit.timesheet_compliance_audit"
APPEAL_MODULE = f"{DOCTYPES}.timesheet_contribution_appeal.timesheet_contribution_appeal"


def make_audit(contribution=750):
	audit = frappe.new_doc(AUDIT_DOCTYPE)
	audit.update(
		{
			"name": "TSCA-TEST",
			"employee": "EMP-1",
			"employee_name": "Asha",
			"week_start": "2026-11-02",
			"posting_date": nowdate(),
			"contribution": contribution,
		}
	)
	audit.append(
		"days",
		{
			"date": "2026-11-04",
			"weekday": "Wednesday",
			"is_working_day": 1,
			"compliant": 0,
			"contribution": contribution,
			"remarks": "No submitted timesheet.",
			"deadline": "2026-11-05 23:59:59",
		},
	)
	audit.append("days", {"date": "2026-11-05", "weekday": "Thursday", "is_working_day": 1, "compliant": 1})
	return audit


def make_appeal(**values):
	appeal = frappe.new_doc(APPEAL_DOCTYPE)
	appeal.update(
		{
			"name": "TSCAP-TEST",
			"audit": "TSCA-TEST",
			"employee": "EMP-1",
			"employee_name": "Asha",
			"week_start": "2026-11-02",
			"contribution": 1500,
			"reason": "<p>The ERP was down</p>",
			**values,
		}
	)
	for date, weekday, decision in (
		("2026-11-04", "Wednesday", ACCEPTED),
		("2026-11-05", "Thursday", REJECTED),
	):
		appeal.append(
			"missed_days",
			{
				"date": date,
				"weekday": weekday,
				"decision": decision,
				"system_reason": "Submitted after the deadline.",
				"explanation": "Power cut <b>all day</b>",
			},
		)
	return appeal


class TestWhenEmailsAreQueued(UnitTestCase):
	def submit_audit(self, contribution=750, **flags):
		audit = make_audit(contribution)
		audit.flags.update(flags)
		with (
			patch.object(type(audit), "make_contribution_salary"),
			patch(f"{AUDIT_MODULE}.queue_audit_charged") as queue,
		):
			audit.on_submit()
		return queue

	def test_charged_audit(self):
		self.submit_audit().assert_called_once_with("TSCA-TEST")

	def test_audit_with_nothing_to_pay(self):
		self.submit_audit(contribution=0).assert_not_called()

	def test_audit_reissued_by_a_partly_accepted_appeal(self):
		self.submit_audit(reissued_by_appeal=True, keep_amounts=False).assert_not_called()

	def test_original_charge_restored(self):
		self.submit_audit(reissued_by_appeal=True, keep_amounts=True).assert_called_once()

	def test_appeal_raised(self):
		with patch(f"{APPEAL_MODULE}.queue_appeal_raised") as queue:
			make_appeal().run_method("after_insert")
		queue.assert_called_once_with("TSCAP-TEST")

	def test_appeal_decided(self):
		for decision in (ACCEPTED, PARTLY_ACCEPTED, REJECTED):
			appeal = make_appeal(decision=decision)
			with (
				self.subTest(decision=decision),
				patch.object(type(appeal), "_cancel_audit"),
				patch.object(type(appeal), "_waive_accepted_days"),
				patch(f"{APPEAL_MODULE}.queue_appeal_decided") as queue,
			):
				appeal.on_submit()
				queue.assert_called_once_with("TSCAP-TEST")

	def test_queue_failure_does_not_block(self):
		with (
			patch("frappe.enqueue", side_effect=ConnectionError),
			patch("frappe.log_error") as log_error,
		):
			notifications.queue_audit_charged("TSCA-TEST")
		log_error.assert_called_once()


class TestDecisionReason(UnitTestCase):
	def test_reason_is_required_to_submit(self):
		for remarks in (None, "", "  \n"):
			with self.subTest(remarks=remarks), self.assertRaises(frappe.MandatoryError):
				make_appeal(decision=REJECTED, decision_remarks=remarks).before_submit()

	def test_submits_with_a_reason(self):
		make_appeal(decision=REJECTED, decision_remarks="No evidence").before_submit()


class TestEmails(UnitTestCase):
	def send(self, send, doc, docstatus, stored=None, users=()):
		"""Runs a job against `doc`; returns the sendmail arguments with the rendered message."""

		def get_value(doctype, name, fieldname=None, *args, **kwargs):
			if doctype == doc.doctype:
				return docstatus
			return (stored or {}).get((doctype, name, fieldname))

		with (
			patch.object(notifications.frappe, "get_doc", return_value=doc),
			patch.object(frappe.db, "get_value", side_effect=get_value),
			patch.object(
				notifications.frappe, "get_all", side_effect=lambda *a, **k: k["filters"]["name"][1]
			),
			patch.object(notifications, "get_employee_emails", return_value=list(users)),
			patch.object(notifications, "get_settings", return_value=frappe._dict(appeal_window_days=7)),
			patch.object(notifications, "get_url_to_form", return_value="https://example.com/doc"),
			patch.object(notifications.frappe, "log_error") as self.log_error,
			patch.object(notifications.frappe, "sendmail") as sendmail,
		):
			send(doc.name)
		if not sendmail.called:
			return None
		sendmail.assert_called_once()
		mail = frappe._dict(sendmail.call_args.kwargs)
		mail.html = frappe.get_template(f"templates/emails/{mail.template}.html").render(mail.args)
		return mail

	def test_audit_charged(self):
		mail = self.send(notifications.send_audit_charged, make_audit(), 1, users=["asha@example.com"])
		self.assertEqual(mail.recipients, ["asha@example.com"])
		self.assertIn("750", mail.subject)
		self.assertIn("No submitted timesheet.", mail.html)
		self.assertIn(frappe.utils.formatdate("2026-11-04"), mail.html)
		self.assertIn(frappe.utils.formatdate(add_days(nowdate(), 7)), mail.html)
		self.assertIn("https://example.com/doc", mail.html)
		self.assertEqual(len(mail.args["days"]), 1, "only the charged day is listed")

	def test_no_appeal_line_once_the_window_has_closed(self):
		audit = make_audit()
		audit.posting_date = add_days(nowdate(), -8)
		mail = self.send(notifications.send_audit_charged, audit, 1, users=["asha@example.com"])
		self.assertNotIn("raise an appeal", mail.html)

	def test_audit_cancelled_or_rolled_back_before_the_job(self):
		for docstatus in (2, None):
			with self.subTest(docstatus=docstatus):
				self.assertIsNone(
					self.send(
						notifications.send_audit_charged, make_audit(), docstatus, users=["asha@example.com"]
					)
				)

	def test_employee_without_an_address_is_logged(self):
		self.assertIsNone(self.send(notifications.send_audit_charged, make_audit(), 1))
		self.log_error.assert_called_once()

	def test_appeal_raised_goes_to_the_panel_but_not_to_the_employee(self):
		panel = ["asha@example.com", "panel1@example.com", "panel2@example.com"]
		with patch(f"{APPEAL_MODULE}.get_panel_members", return_value=panel):
			mail = self.send(
				notifications.send_appeal_raised,
				make_appeal(),
				0,
				stored={("Employee", "EMP-1", "user_id"): "asha@example.com"},
			)
		self.assertEqual(mail.recipients, panel[1:])
		self.assertIn("The ERP was down", mail.html)
		self.assertIn("Power cut &lt;b&gt;all day&lt;/b&gt;", mail.html)

	def test_appeal_already_decided_is_not_sent_to_the_panel(self):
		self.assertIsNone(self.send(notifications.send_appeal_raised, make_appeal(), 1))

	def test_script_in_the_reason_is_removed(self):
		with patch(f"{APPEAL_MODULE}.get_panel_members", return_value=["panel1@example.com"]):
			mail = self.send(
				notifications.send_appeal_raised, make_appeal(reason="<script>alert(1)</script>Hello"), 0
			)
		self.assertNotIn("<script", mail.html)
		self.assertIn("Hello", mail.html)

	def test_appeal_decided(self):
		stored = {
			(AUDIT_DOCTYPE, "TSCA-TEST", "contribution"): 1500,
			(AUDIT_DOCTYPE, "TSCA-TEST-1", "contribution"): 750,
		}
		for decision, charged, reduced in (
			(ACCEPTED, 0, True),
			(PARTLY_ACCEPTED, 750, True),
			(REJECTED, 1500, False),
		):
			with self.subTest(decision=decision):
				appeal = make_appeal(
					decision=decision,
					decision_remarks="First line\n<i>second</i>",
					revised_audit="TSCA-TEST-1",
				)
				mail = self.send(
					notifications.send_appeal_decided, appeal, 1, stored=stored, users=["asha@example.com"]
				)
				self.assertEqual(mail.recipients, ["asha@example.com"])
				self.assertIn(decision, mail.subject)
				self.assertIn("First line<br>&lt;i&gt;second&lt;/i&gt;", mail.html)
				self.assertIn(f" {charged:,.2f}", mail.args["charged"])
				self.assertEqual("refunded" in mail.html, reduced)
				self.assertIn("Thursday", mail.html)


class TestCatchUp(IntegrationTestCase):
	"""Only last week's charges without an appeal, and last week's undecided appeals."""

	def insert(self, doctype, name, **values):
		doc = frappe.new_doc(doctype)
		doc.update({"name": name, "employee": "TSC-TEST-EMP", "week_start": "2026-11-02", **values})
		doc.db_insert()

	def audit(self, name, days_ago=2, **values):
		self.insert(
			AUDIT_DOCTYPE,
			name,
			**{"docstatus": 1, "contribution": 750, "posting_date": add_days(nowdate(), -days_ago), **values},
		)

	def appeal(self, name, audit, days_ago=2, **values):
		self.insert(
			APPEAL_DOCTYPE,
			name,
			audit=audit,
			**{"docstatus": 0, "raised_on": add_days(nowdate(), -days_ago), **values},
		)

	def test_open_records_of_the_last_week(self):
		self.audit("TSC-T-OPEN")
		self.audit("TSC-T-DAY7", days_ago=7)
		self.audit("TSC-T-OLD", days_ago=8)
		self.audit("TSC-T-ZERO", contribution=0)
		self.audit("TSC-T-DRAFT", docstatus=0)
		self.audit("TSC-T-CANCELLED", docstatus=2)
		self.audit("TSC-T-APPEALED")
		self.audit("TSC-T-REJECTED")
		self.audit("TSC-T-REVISED")
		self.audit("TSC-T-WITHDRAWN")
		self.appeal("TSC-P-OPEN", "TSC-T-APPEALED")
		self.appeal("TSC-P-OLD", "TSC-T-OLD", days_ago=8)
		self.appeal("TSC-P-DECIDED", "TSC-T-REJECTED", docstatus=1, decision=REJECTED)
		self.appeal(
			"TSC-P-PARTLY",
			"TSC-T-CANCELLED",
			docstatus=1,
			decision=PARTLY_ACCEPTED,
			revised_audit="TSC-T-REVISED",
		)
		self.appeal("TSC-P-CANCELLED", "TSC-T-WITHDRAWN", docstatus=2)
		self.appeal("TSC-P-STALE", "TSC-T-CANCELLED")

		since = add_days(nowdate(), -7)
		audits = [name for name in catch_up.get_open_audits(since) if name.startswith("TSC-T-")]
		appeals = [name for name in catch_up.get_open_appeals(since) if name.startswith("TSC-P-")]
		self.assertEqual(audits, ["TSC-T-DAY7", "TSC-T-OPEN", "TSC-T-WITHDRAWN"])
		self.assertEqual(appeals, ["TSC-P-OPEN"])

	def test_does_nothing_when_the_contract_is_off(self):
		with (
			patch.object(catch_up, "get_settings", return_value=frappe._dict(enabled=0)),
			patch.object(catch_up, "get_open_audits") as get_open_audits,
		):
			catch_up.execute()
		get_open_audits.assert_not_called()
