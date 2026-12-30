"""System check of the reason given in an appeal: one test for every result of every check.

The records are built in memory. The loading and permission tests write a few rows for made-up
employees, which are rolled back.
"""

import types
from datetime import date, datetime
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from aerele_timesheet_social_contract import appeal_check
from aerele_timesheet_social_contract.appeal_check import (
	CANNOT_VERIFY,
	CORRECT,
	NOT_CORRECT,
	OTHER_REASON,
	PARTLY_CORRECT,
	REASON_DOCTYPE,
	AppealRecords,
	DayCase,
	DayEntry,
	check_day,
	compare_rows,
	find_warnings,
)
from aerele_timesheet_social_contract.compliance import APPEAL_DOCTYPE
from aerele_timesheet_social_contract.reason_types import Reading
from aerele_timesheet_social_contract.reason_words import REASON_TYPES

APPEAL_MODULE = (
	"aerele_timesheet_social_contract.timesheet_social_contract.doctype"
	".timesheet_contribution_appeal.timesheet_contribution_appeal"
)

# The missed day in every test: a Thursday, due by the end of Friday.
DAY = date(2026, 11, 12)
NEXT_DAY = date(2026, 11, 13)
DEADLINE = datetime(2026, 11, 13, 23, 59, 59)
ON_TIME = "2026-11-13 10:00:00"
LATE = "2026-11-16 10:00:00"
CANCELLED_ON = "2026-11-16 09:00:00"


def row(day=DAY, start="10:00", end="12:00", hours=2.0, submitted_on=None, **values):
	return frappe._dict(
		{
			"from_time": f"{day} {start}:00",
			"to_time": f"{day} {end}:00",
			"hours": hours,
			"activity_type": "Development",
			"project": "PROJ-1",
			"task": "TASK-1",
			"is_billable": 1,
			"description": "Built the stock report",
			"sc_submitted_on": submitted_on,
			**values,
		}
	)


def entry(name, created, submitted=None, day=DAY, docstatus=1, rows=None, **timesheet):
	rows = rows or [row(day)]
	for time_log in rows:
		time_log.sc_submitted_on = submitted
	return DayEntry(
		frappe._dict(
			{
				"name": name,
				"creation": created,
				"modified": CANCELLED_ON if docstatus == 2 else submitted,
				"docstatus": docstatus,
				**timesheet,
			}
		),
		day,
		rows,
	)


def leave(created="2026-11-10 10:00:00", day=DAY, **values):
	return frappe._dict(
		{
			"name": "LEAVE-1",
			"status": "Approved",
			"docstatus": 1,
			"from_date": day,
			"to_date": day,
			"half_day": 0,
			"leave_type": "Paid Leave",
			"description": "Personal work",
			"creation": created,
			**values,
		}
	)


def late_day(**values):
	return frappe._dict(
		{"day_type": "Working Day", "is_working_day": 1, "compliant": 0, "deadline": DEADLINE, **values}
	)


class CheckTestCase(UnitTestCase):
	def run_check(
		self,
		check,
		entries=(),
		leaves=(),
		holidays=(),
		rechecked=None,
		log=(),
		attendance=None,
		reason_type="Some reason",
		reading=None,
		identified=0,
	):
		records = AppealRecords.__new__(AppealRecords)
		records.employee = "EMP-1"
		records.entries = sorted(entries, key=lambda item: item.created_on)
		records.leaves = list(leaves)
		records.holidays = None if holidays is None else set(holidays)
		records.rechecked = {} if holidays is None else {DAY: rechecked or late_day()}
		day = frappe._dict(date=DAY, deadline=DEADLINE, reason_type=reason_type, type_identified=identified)
		with (
			patch.object(AppealRecords, "count_saved_by_others", return_value=7),
			patch.object(AppealRecords, "get_change_log", return_value=list(log)),
			patch.object(DayCase, "get_attendance", return_value=attendance),
		):
			result, self.text = check_day(records, day, check, reading)
		return result

	def assertText(self, *parts):
		for part in parts:
			self.assertIn(part, self.text)


class TestLeave(CheckTestCase):
	def test_applied_in_time_and_approved(self):
		self.assertEqual(self.run_check("Leave", leaves=[leave()]), CORRECT)

	def test_applied_after_the_deadline(self):
		self.assertEqual(self.run_check("Leave", leaves=[leave("2026-11-14 00:00:00")]), PARTLY_CORRECT)
		self.assertText("applied on 14 Nov 2026 00:00, after the deadline of 13 Nov 2026 23:59")

	def test_timesheet_on_the_same_day(self):
		result = self.run_check("Leave", [entry("TS-1", LATE, LATE)], [leave()])
		self.assertEqual(result, PARTLY_CORRECT)
		self.assertText("A timesheet exists for the same day: TS-1 with 2 h.")

	def test_half_day_and_not_yet_approved(self):
		self.assertEqual(self.run_check("Leave", leaves=[leave(half_day=1)]), PARTLY_CORRECT)
		self.assertText("It is a half day")
		self.assertEqual(self.run_check("Leave", leaves=[leave(status="Open", docstatus=0)]), PARTLY_CORRECT)
		self.assertText("It is not approved yet.")

	def test_never_applied(self):
		self.assertEqual(self.run_check("Leave", attendance="Present"), NOT_CORRECT)
		self.assertText("No leave application covers 12 Nov 2026.")

	def test_leave_on_the_next_day_only(self):
		self.assertEqual(self.run_check("Leave", leaves=[leave(day=NEXT_DAY)]), NOT_CORRECT)
		self.assertText("LEAVE-1 covers 13 Nov 2026, not this day.")

	def test_rejected_or_cancelled(self):
		self.assertEqual(self.run_check("Leave", leaves=[leave(status="Rejected")]), NOT_CORRECT)
		self.assertText("was rejected")
		self.assertEqual(
			self.run_check("Leave", leaves=[leave(status="Cancelled", docstatus=2)]), NOT_CORRECT
		)
		self.assertText("was cancelled")

	def test_absent_without_an_application(self):
		self.assertEqual(self.run_check("Leave", attendance="Absent"), PARTLY_CORRECT)

	def test_amended_application_keeps_its_first_time(self):
		first = leave("2026-11-10 10:00:00", status="Cancelled", docstatus=2)
		amended = leave("2026-11-20 10:00:00", name="LEAVE-1-1", amended_from="LEAVE-1")
		self.assertEqual(self.run_check("Leave", leaves=[first, amended]), CORRECT)


class TestUnwell(CheckTestCase):
	def test_leave_for_illness(self):
		self.assertEqual(self.run_check("Unwell", leaves=[leave(description="Due to fever")]), CORRECT)
		sick = leave(description="", leave_type="Sick Leave")
		self.assertEqual(self.run_check("Unwell", leaves=[sick]), CORRECT)

	def test_leave_applied_late(self):
		sick = leave("2026-11-15 10:00:00", description="Fever")
		self.assertEqual(self.run_check("Unwell", leaves=[sick]), PARTLY_CORRECT)

	def test_only_the_next_day_was_sick_leave(self):
		self.assertEqual(
			self.run_check("Unwell", leaves=[leave(day=NEXT_DAY, description="Fever")]), PARTLY_CORRECT
		)
		self.assertText("it covers 13 Nov 2026, not 12 Nov 2026")

	def test_leave_for_something_else(self):
		for values in (
			{"description": "Travel"},
			{"description": "Mother is in hospital"},
			{"description": "Wedding", "leave_type": "Sick Leave"},
		):
			with self.subTest(values=values):
				self.assertEqual(self.run_check("Unwell", leaves=[leave(**values)]), PARTLY_CORRECT)
				self.assertText("does not say that the employee was ill")

	def test_no_leave_is_never_called_wrong(self):
		for attendance in ("Present", None):
			with self.subTest(attendance=attendance):
				self.assertEqual(self.run_check("Unwell", attendance=attendance), CANNOT_VERIFY)


class TestHolidayWork(CheckTestCase):
	def test_results(self):
		worked = [entry("TS-1", LATE, LATE)]
		self.assertEqual(self.run_check("Holiday Work", worked, holidays=[DAY]), CORRECT)
		self.assertText("TS-1 with 2 h")
		self.assertEqual(self.run_check("Holiday Work", holidays=[DAY]), PARTLY_CORRECT)
		self.assertEqual(self.run_check("Holiday Work", worked), NOT_CORRECT)
		self.assertEqual(self.run_check("Holiday Work", worked, holidays=None), CANNOT_VERIFY)


class TestReentered(CheckTestCase):
	"""Cancelled and entered again: what changed decides the result."""

	def reentered(
		self, check="Wrong Date", old_day=NEXT_DAY, submitted=ON_TIME, old=None, new=None, **values
	):
		old_entry = entry(
			"TS-OLD", "2026-11-13 09:00:00", submitted, old_day, 2, [row(old_day, **(old or {}))], **values
		)
		return self.run_check(check, [old_entry, entry("TS-NEW", LATE, LATE, rows=[row(**(new or {}))])])

	def test_only_the_date_changed(self):
		self.assertEqual(self.reentered(), CORRECT)
		self.assertText("TS-OLD was dated 13 Nov 2026 and submitted on 13 Nov 2026 10:00", "Only the date")

	def test_deleted_timesheet_counts(self):
		self.assertEqual(self.reentered(deleted_on=CANCELLED_ON), CORRECT)
		self.assertText("It was deleted and entered again as TS-NEW")

	def test_anything_else_changed(self):
		for field, value, shown in (
			("description", "Fixed the stock report", "“Built the stock report” → “Fixed the stock report”"),
			("hours", 2.5, "hours 2 → 2.5"),
			("end", "12:30", "time “10:00-12:00” → “10:00-12:30”"),
			("project", "PROJ-2", "project “PROJ-1” → “PROJ-2”"),
			("task", "TASK-2", "task “TASK-1” → “TASK-2”"),
			("is_billable", 0, "billable Yes → No"),
		):
			for check, old_day in (("Wrong Date", NEXT_DAY), ("Corrected Timesheet", DAY)):
				with self.subTest(field=field, check=check):
					result = self.reentered(check, old_day, new={field: value})
					self.assertEqual(result, PARTLY_CORRECT)
					self.assertText("The timesheet was also updated", shown)

	def test_description_changed_in_an_amendment(self):
		old = entry("TS-1", "2026-11-13 09:00:00", ON_TIME, NEXT_DAY, 2)
		new = entry("TS-1-1", LATE, LATE, rows=[row(description="Fixed it")], amended_from="TS-1")
		self.assertEqual(self.run_check("Wrong Date", [old, new]), PARTLY_CORRECT)
		self.assertText("“Built the stock report” → “Fixed it”")

	def test_missing_task_filled_in_is_not_a_change(self):
		self.assertEqual(self.reentered("Corrected Timesheet", DAY, old={"task": None}), CORRECT)
		self.assertText("A missing task was added to 1 entries.")

	def test_earlier_timesheet_was_late_or_a_draft(self):
		self.assertEqual(self.reentered(submitted="2026-11-14 00:00:01"), PARTLY_CORRECT)
		self.assertText("after the deadline", "Only the date changed.")

	def test_submission_time_was_not_recorded(self):
		# The backfill gave these their creation time, which is not when they were submitted.
		self.assertEqual(
			self.reentered("Corrected Timesheet", DAY, submitted="2026-11-13 09:00:00"), PARTLY_CORRECT
		)
		self.assertText("ERP did not record when it was submitted")

	def test_date_was_already_right(self):
		self.assertEqual(self.reentered(old_day=DAY), PARTLY_CORRECT)
		self.assertText("the date was not what changed")

	def test_no_such_timesheet(self):
		new = entry("TS-NEW", LATE, LATE)
		for check in ("Wrong Date", "Corrected Timesheet"):
			with self.subTest(check=check):
				self.assertEqual(self.run_check(check, [new]), NOT_CORRECT)

	def test_unrelated_cancelled_timesheets(self):
		def other(submitted_rows=None, **values):
			rows = submitted_rows or [row(NEXT_DAY, "14:00", "15:00", 1.0, description="Call")]
			return entry("TS-X", ON_TIME, ON_TIME, NEXT_DAY, 2, rows, **values)

		new = entry("TS-NEW", LATE, LATE, rows=[row(), row(start="13:00", end="14:00", description="Tests")])
		half = [row(NEXT_DAY), row(NEXT_DAY, "15:00", "17:00", description="Demo")]
		long_ago = {"modified": "2026-11-13 11:00:00"}
		for name, entries in (
			("cancelled days before", [other(**long_ago)]),
			("only a common line is the same", [other(half, **long_ago)]),
			(
				"amended into another timesheet",
				[other(), entry("TS-X-1", LATE, LATE, NEXT_DAY, amended_from="TS-X")],
			),
			("its own date was entered again", [other(), entry("TS-Y", LATE, LATE, NEXT_DAY)]),
		):
			with self.subTest(name):
				self.assertEqual(self.run_check("Wrong Date", [*entries, new]), NOT_CORRECT)

	def test_timesheet_with_two_dates(self):
		"""The rows of the same date belong together, not the similar ones of the other date."""
		timesheet = {"name": "TS-1", "docstatus": 2}
		entries = [
			entry(created="2026-11-13 09:00:00", submitted=ON_TIME, day=day, **timesheet)
			for day in (DAY, NEXT_DAY)
		]
		new = entry("TS-1-1", LATE, LATE, amended_from="TS-1")
		self.assertEqual(self.run_check("Wrong Date", [*entries, new]), PARTLY_CORRECT)
		self.assertText("Both have the same date")
		self.assertEqual(self.run_check("Corrected Timesheet", [*entries, new]), CORRECT)

	def test_amended_twice_uses_the_first_one(self):
		first = entry("TS-1", "2026-11-13 09:00:00", ON_TIME, NEXT_DAY, 2)
		second = entry(
			"TS-1-1", "2026-11-15 09:00:00", "2026-11-15 10:00:00", NEXT_DAY, 2, amended_from="TS-1"
		)
		third = entry("TS-1-2", LATE, LATE, amended_from="TS-1-1")
		self.assertEqual(self.run_check("Wrong Date", [first, second, third]), CORRECT)
		self.assertText("TS-1 was dated 13 Nov 2026 and submitted on 13 Nov 2026 10:00, before")

	def test_date_changed_on_a_draft_leaves_no_trace(self):
		self.assertEqual(self.run_check("Wrong Date", [entry("TS-1", ON_TIME, LATE)]), CANNOT_VERIFY)

	def test_same_entries_still_stand_under_another_date(self):
		other = entry("TS-OTHER", ON_TIME, ON_TIME, NEXT_DAY)
		self.assertEqual(self.run_check("Wrong Date", [other, entry("TS-1", LATE, LATE)]), CANNOT_VERIFY)

	def test_cancelled_and_not_entered_again(self):
		cancelled = entry("TS-1", ON_TIME, ON_TIME, docstatus=2)
		self.assertEqual(self.run_check("Corrected Timesheet", [cancelled]), PARTLY_CORRECT)
		self.assertEqual(self.run_check("Wrong Date", [cancelled]), CANNOT_VERIFY)

	def test_one_of_two_timesheets_has_no_earlier_version(self):
		old = entry("TS-OLD", "2026-11-13 09:00:00", ON_TIME, NEXT_DAY, 2)
		extra = entry("TS-2", LATE, LATE, rows=[row(start="15:00", end="16:00", description="Extra")])
		result = self.run_check("Wrong Date", [old, entry("TS-NEW", LATE, LATE), extra])
		self.assertEqual(result, PARTLY_CORRECT)
		self.assertText("No earlier timesheet was found for TS-2 with 2 h.")


class TestCompareRows(UnitTestCase):
	def test_order_and_spaces_do_not_matter(self):
		first, second = row(), row(start="14:00", end="15:00", hours=1.0, description="Call")
		moved = row(NEXT_DAY, start="14:00", end="15:00", hours=1.0, description=" Call\n")
		self.assertEqual(compare_rows([first, second], [moved, row(NEXT_DAY)]), ([], 0))

	def test_added_and_removed(self):
		extra = row(start="14:00", end="15:00", hours=1.0, description="Call")
		self.assertEqual(compare_rows([row()], [row(), extra])[0], ["added “Call” (1 h)"])
		self.assertEqual(compare_rows([row(), extra], [row()])[0], ["removed “Call” (1 h)"])


class TestDraft(CheckTestCase):
	def test_saved_in_time_and_submitted_late(self):
		self.assertEqual(self.run_check("Draft Timesheet", [entry("TS-1", ON_TIME, LATE)]), CORRECT)
		self.assertText("submitted on 16 Nov 2026 10:00, after it", "no change log")

	def test_never_submitted(self):
		self.assertEqual(self.run_check("Draft Timesheet", [entry("TS-1", ON_TIME, docstatus=0)]), CORRECT)
		self.assertText("never submitted")

	def test_change_log(self):
		changed = {"row_changed": [["time_logs", 0, "x", [["description", "Old", "New"], ["idx", 1, 2]]]]}
		task_filled = {"row_changed": [["time_logs", 0, "x", [["task", "", "TASK-1"]]]]}
		added = {"added": [["time_logs", dict(row(description="Extra"))]]}
		before, after = datetime(2026, 11, 13, 12), datetime(2026, 11, 16, 10)
		for log, expected, shown in (
			([(before, changed)], CORRECT, "Its entries were not changed after the deadline."),
			([(after, task_filled)], CORRECT, "Its entries were not changed after the deadline."),
			([(after, changed)], PARTLY_CORRECT, "description “Old” → “New”"),
			([(after, added)], PARTLY_CORRECT, "added “Extra” (2 h)"),
		):
			with self.subTest(shown=shown, expected=expected):
				result = self.run_check("Draft Timesheet", [entry("TS-1", ON_TIME, LATE)], log=log)
				self.assertEqual(result, expected)
				self.assertText(shown)

	def test_nothing_was_saved_in_time(self):
		self.assertEqual(self.run_check("Draft Timesheet", [entry("TS-1", LATE, LATE)]), NOT_CORRECT)
		self.assertText("TS-1 was first saved on 16 Nov 2026 10:00")
		self.assertEqual(self.run_check("Draft Timesheet"), NOT_CORRECT)

	def test_more_work_saved_later(self):
		entries = [entry("TS-1", ON_TIME, LATE), entry("TS-2", LATE, LATE)]
		self.assertEqual(self.run_check("Draft Timesheet", entries), PARTLY_CORRECT)
		self.assertText("TS-2 with 2 h")

	def test_was_submitted_in_time_and_cancelled(self):
		entries = [entry("TS-1", ON_TIME, ON_TIME + ".5", docstatus=2), entry("TS-2", LATE, LATE)]
		self.assertEqual(self.run_check("Draft Timesheet", entries), PARTLY_CORRECT)
		self.assertText("submitted before the deadline, then cancelled")


class TestAuditError(CheckTestCase):
	def test_still_late(self):
		self.assertEqual(self.run_check("Audit Error"), NOT_CORRECT)

	def test_on_time_by_the_right_deadline(self):
		today = late_day(
			compliant=1,
			deadline=datetime(2026, 11, 14, 23, 59, 59),
			first_submission=datetime(2026, 11, 14, 9),
		)
		self.assertEqual(self.run_check("Audit Error", rechecked=today), CORRECT)
		self.assertText("The audit used 13 Nov 2026 23:59 as the deadline.")

	def test_holiday_added_since(self):
		today = late_day(day_type="Holiday", is_working_day=0, deadline=None)
		self.assertEqual(self.run_check("Audit Error", rechecked=today), CORRECT)

	def test_leave_applied_late_is_not_an_audit_error(self):
		today = late_day(day_type="Leave", is_working_day=0, deadline=None)
		result = self.run_check("Audit Error", leaves=[leave("2026-11-20 10:00:00")], rechecked=today)
		self.assertEqual(result, PARTLY_CORRECT)

	def test_without_a_holiday_list(self):
		self.assertEqual(self.run_check("Audit Error", holidays=None), CANNOT_VERIFY)


class TestNothingToProve(CheckTestCase):
	def test_no_record_exists(self):
		for check in ("ERP Down", "Tool Failed", "No Record"):
			with self.subTest(check=check):
				self.assertEqual(self.run_check(check, [entry("TS-1", LATE, LATE)]), CANNOT_VERIFY)

	def test_erp_in_use_is_shown_but_proves_nothing(self):
		self.run_check("ERP Down", [entry("TS-9", "2026-11-12 16:17:00", ON_TIME, date(2026, 11, 11))])
		self.assertText("saved 7 timesheets in the last 3 hours", "TS-9 (12 Nov 2026 16:17)")

	def test_no_type_or_a_type_without_a_check(self):
		self.assertEqual(self.run_check(None, reason_type=None), CANNOT_VERIFY)
		self.assertEqual(self.run_check(None, reason_type="Power cut"), CANNOT_VERIFY)
		self.assertText("Power cut is not linked to a check yet")

	def test_every_seeded_type_has_a_check(self):
		options = frappe.get_meta(REASON_DOCTYPE).get_field("check_against").options.split("\n")
		self.assertEqual(set(options) - {""}, set(appeal_check.CHECKS))
		self.assertEqual(set(REASON_TYPES.values()), set(appeal_check.CHECKS))


class TestOtherFacts(CheckTestCase):
	def test_timeline(self):
		self.run_check("No Record", [entry("TS-1", LATE, "2026-11-15 02:05:59")])
		self.assertText("Due 13 Nov 2026 23:59.", "Submitted 15 Nov 2026 02:05, 1 d 2 h late.")

	def test_on_time_timesheet_cancelled_later(self):
		entries = [entry("TS-1", ON_TIME, "2026-11-13 11:00:00", docstatus=2), entry("TS-2", LATE, LATE)]
		self.run_check("No Record", entries)
		self.assertText("TS-1 for this day was submitted on time on 13 Nov 2026 11:00 and cancelled later.")

	def test_draft_at_the_deadline(self):
		self.run_check("No Record", [entry("TS-1", ON_TIME, LATE)])
		self.assertText("TS-1 was already saved on 13 Nov 2026 10:00, before the deadline.")

	def test_leave_on_a_day_with_a_timesheet(self):
		self.run_check("No Record", [entry("TS-1", LATE, LATE)], [leave()])
		self.assertText("Approved leave LEAVE-1 covers this day, but a timesheet exists")

	def test_day_would_not_be_charged_now(self):
		today = late_day(day_type="Leave", is_working_day=0, deadline=None)
		self.run_check("Leave", leaves=[leave(LATE)], rechecked=today)
		self.assertText("With today's records this day would not be charged: approved leave covers it.")

	def test_panel_warnings(self):
		text = "Accepted as a one-time exception. The leave is approved.\nFurther cases will not be accepted."
		self.assertEqual(
			find_warnings(text),
			["Accepted as a one-time exception.", "Further cases will not be accepted."],
		)
		self.assertEqual(find_warnings("Forgetting is not a valid reason for an exception."), [])


class TestAppealForm(UnitTestCase):
	def make_appeal(self, **day):
		appeal = frappe.new_doc(APPEAL_DOCTYPE)
		appeal.update({"audit": "TSCA-TEST", "employee": "EMP-1", "reason": "Late"})
		appeal.append("missed_days", {"date": DAY, "deadline": DEADLINE, **day})
		return appeal

	def test_a_result_sent_by_the_user_is_dropped(self):
		appeal = self.make_appeal(
			reason_type="On leave", explanation="Was away", system_check=CORRECT, system_analysis="Trust me"
		)
		with patch(
			f"{APPEAL_MODULE}.get_missed_day_rows", return_value=[{"date": DAY, "deadline": DEADLINE}]
		):
			appeal.set_missed_days()
		day = appeal.missed_days[0]
		self.assertEqual((day.reason_type, day.explanation), ("On leave", "Was away"))
		self.assertFalse(day.system_check or day.system_analysis)

	def test_a_failed_check_does_not_block_the_appeal(self):
		appeal = self.make_appeal(system_check=CORRECT)
		with (
			patch(f"{APPEAL_MODULE}.load_records", side_effect=ValueError),
			patch.object(type(appeal), "log_error") as log_error,
		):
			self.assertFalse(appeal.set_system_check())
		self.assertEqual(appeal.missed_days[0].system_check, CANNOT_VERIFY)
		log_error.assert_called_once()

	def test_a_reason_type_is_required(self):
		with self.assertRaises(frappe.MandatoryError):
			self.make_appeal().validate_reason_type()
		self.make_appeal(reason_type="On leave").validate_reason_type()


class TestWhatTheTextSays(CheckTestCase):
	"""How the employee's words change the result of the day's reason type."""

	LEAVE = types.MappingProxyType({"On leave": "Leave"})

	def test_only_a_clear_claim_is_judged_as_wrong(self):
		clear, hinted = Reading(clear=self.LEAVE), Reading(hinted=self.LEAVE)
		self.assertEqual(self.run_check("Leave", reading=clear, identified=1), NOT_CORRECT)
		for reading in (hinted, None):
			self.assertEqual(self.run_check("Leave", reading=reading, identified=1), CANNOT_VERIFY)
			self.assertText("No leave application covers", "does not clearly say this")
		self.assertEqual(self.run_check("Leave", leaves=[leave()], reading=hinted, identified=1), CORRECT)

	def test_a_type_picked_by_hand_is_a_clear_claim(self):
		self.assertEqual(self.run_check("Leave", reading=Reading(hinted=self.LEAVE)), NOT_CORRECT)

	def test_other_reasons_in_the_text_are_checked_too(self):
		reading = Reading(clear={"Power cut": "No Record", **self.LEAVE, "Internet problem": "No Record"})
		result = self.run_check("No Record", reason_type="Power cut", reading=reading, identified=1)
		self.assertEqual(result, CANNOT_VERIFY)
		self.assertText(
			"Also said: On leave (Not Correct). No leave application covers 12 Nov 2026.",
			"Also said: Internet problem (Cannot Verify).",
		)
		self.assertNotIn("Also said: Power cut", self.text)

	def test_a_true_reason_softens_a_wrong_one(self):
		reading = Reading(clear={**self.LEAVE, "Saved but not submitted": "Draft Timesheet"})
		entries = [entry("TS-1", ON_TIME, LATE)]
		result = self.run_check("Leave", entries, reason_type="On leave", reading=reading, identified=1)
		self.assertEqual(result, PARTLY_CORRECT)
		self.assertText("No leave application covers", "Also said: Saved but not submitted (Correct).")

	def test_an_unconfirmed_hint_is_shown_for_another_reason(self):
		reading = Reading(hinted=self.LEAVE)
		result = self.run_check("No Record", reason_type=OTHER_REASON, reading=reading, identified=1)
		self.assertEqual(result, CANNOT_VERIFY)
		self.assertText("may also mean “On leave”, but ERP does not show it: No leave application covers")


class TestReasonTypePermissions(IntegrationTestCase):
	"""Employees add types; only the panel, HR and System Managers link them to a check."""

	def setUp(self):
		self.user = frappe.get_doc(
			{"doctype": "User", "email": "tsc-reason@example.com", "first_name": "T", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.set_user, "Administrator")

	def use_role(self, role):
		# Written directly: ERPNext takes the Employee role from a user without an employee record.
		frappe.set_user("Administrator")
		frappe.db.delete("Has Role", {"parent": self.user.name})
		frappe.get_doc(
			{
				"doctype": "Has Role",
				"parent": self.user.name,
				"parenttype": "User",
				"parentfield": "roles",
				"role": role,
			}
		).db_insert()
		frappe.clear_cache(user=self.user.name)
		frappe.set_user(self.user.name)

	def test_roles(self):
		self.use_role("Employee")
		added = frappe.get_doc(
			{
				"doctype": REASON_DOCTYPE,
				"reason_type": "TSC Power cut",
				"check_against": "No Record",
				"words": "current",
			}
		).insert()
		self.assertFalse(added.check_against or added.words, "an employee cannot choose the check")
		self.assertFalse(frappe.has_permission(REASON_DOCTYPE, "write", added.name))
		self.assertFalse(frappe.has_permission(REASON_DOCTYPE, "delete", added.name))

		for role in ("Timesheet Panel", "HR Manager"):
			with self.subTest(role=role):
				self.use_role(role)
				linked = frappe.get_doc(REASON_DOCTYPE, added.name)
				linked.check_against = "No Record" if role == "HR Manager" else "ERP Down"
				linked.save()
				self.assertEqual(linked.reload().check_against, linked.check_against)
				self.assertTrue(linked.check_against)


class TestLoading(IntegrationTestCase):
	def insert(self, doctype, name, **values):
		doc = frappe.new_doc(doctype)
		doc.update({"name": name, **values})
		doc.db_insert()
		return doc

	def timesheet(self, name, employee, **values):
		self.insert("Timesheet", name, employee=employee, creation=ON_TIME, docstatus=1, **values)
		self.insert(
			"Timesheet Detail",
			f"{name}-R",
			parent=name,
			parenttype="Timesheet",
			parentfield="time_logs",
			**row(),
		)

	def test_only_the_employees_own_records(self):
		self.timesheet("TSC-T-1", "TSC-EMP-1")
		self.timesheet("TSC-T-2", "TSC-EMP-2")
		for name, employee in (("TSC-T-3", "TSC-EMP-1"), ("TSC-T-4", "TSC-EMP-2")):
			data = {"name": name, "employee": employee, "creation": ON_TIME, "time_logs": [row()]}
			self.insert(
				"Deleted Document",
				f"TSC-D-{name}",
				deleted_doctype="Timesheet",
				deleted_name=name,
				data=frappe.as_json(data),
			)
		with patch.object(AppealRecords, "_recheck_week", return_value={}):
			records = AppealRecords("TSC-EMP-1", [DAY])
		self.assertEqual({item.name for item in records.entries}, {"TSC-T-1", "TSC-T-3"})

		problems = appeal_check.check_references(
			records, "See TS-2026-99998 and HR-LAP-2026-99999 and /timesheet/TS-2026-99998"
		)
		self.assertEqual(len(problems), 2)
		self.assertIn("does not exist", problems[0])

	def test_earlier_appeals(self):
		for name, employee, docstatus in (
			("TSC-P-1", "TSC-EMP-1", 1),
			("TSC-P-2", "TSC-EMP-1", 2),
			("TSC-P-3", "TSC-EMP-2", 1),
		):
			self.insert(
				APPEAL_DOCTYPE,
				name,
				employee=employee,
				docstatus=docstatus,
				week_start="2026-11-02",
				decision="Accepted",
				decision_remarks="Accepted. This is the last warning.",
			)
			self.insert(
				"Timesheet Appeal Day",
				f"{name}-D",
				parent=name,
				parenttype=APPEAL_DOCTYPE,
				parentfield="missed_days",
				reason_type="On leave",
			)
		appeal = frappe._dict(name="new", employee="TSC-EMP-1", creation=None)
		self.assertEqual(
			appeal_check.describe_earlier_appeals(appeal, {"On leave"}),
			[
				"Earlier appeal TSC-P-1 (week of 2 Nov 2026): Accepted, for the same reason (On leave). "
				"The panel warned: “This is the last warning.”"
			],
		)
