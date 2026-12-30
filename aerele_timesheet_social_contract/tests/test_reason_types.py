"""The reason type read from what the employee wrote, for new appeals and in the patch for old ones."""

from datetime import date
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from aerele_timesheet_social_contract import reason_types
from aerele_timesheet_social_contract.appeal_check import (
	CANNOT_VERIFY,
	CORRECT,
	NOT_CORRECT,
	OTHER_REASON,
	PARTLY_CORRECT,
	REASON_DOCTYPE,
)
from aerele_timesheet_social_contract.compliance import APPEAL_DOCTYPE, DAY_WORKED_ON_HOLIDAY
from aerele_timesheet_social_contract.reason_types import (
	PROVABLE,
	DayText,
	Reading,
	ReasonTypes,
	name_cause,
	names_day,
	split_by_day,
)
from aerele_timesheet_social_contract.reason_words import CLEAR, HINTS, HOLIDAY_WORK, REASON_TYPES, UNPROVABLE

DAY = date(2026, 11, 12)
NEXT_DAY = date(2026, 11, 13)
APPEAL_MODULE = (
	"aerele_timesheet_social_contract.timesheet_social_contract.doctype"
	".timesheet_contribution_appeal.timesheet_contribution_appeal"
)
# The label of each type in reason_texts.txt. O is any other reason, N is none.
LABELS = dict(zip("LUHDCSAEJFPIMTBR", REASON_TYPES, strict=False))


def reason_type(name, check_against=None, disabled=0, words=""):
	return frappe._dict(name=name, check_against=check_against, disabled=disabled, words=words)


STANDARD = [reason_type(name, check) for name, check in REASON_TYPES.items()]


def read(text, *added, explanation="", worked_on_holiday=(), types=STANDARD, days=(DAY,)):
	"""The reading of each of `days`, or the only one."""
	types = ReasonTypes([*types, *added])
	parts = split_by_day(text, list(days), types.gives_reason)
	readings = [
		types.read(
			explanation,
			parts.get(day) or DayText(),
			text,
			DAY_WORKED_ON_HOLIDAY if day in worked_on_holiday else None,
		)
		if explanation or day in parts
		else Reading()
		for day in days
	]
	return readings[0] if len(days) == 1 else readings


def confirm(*checks, result=CORRECT):
	"""ERP confirms only these checks."""
	return lambda check: result if check in checks else NOT_CORRECT


NOTHING = confirm()


class TestClearWords(UnitTestCase):
	def test_standard_types(self):
		for text, expected in (
			("I entered the wrong date and fixed it", "Wrong date on the timesheet"),
			("Jarvis was used but the date was entered incorrectly", "Wrong date on the timesheet"),
			("I had to cancel my timesheet and create it again", "Cancelled and corrected the timesheet"),
			("I took leave as I had a fever", "Unwell or fever"),
			("My father was in hospital", "Family emergency"),
			("I was on leave for a wedding", "On leave"),
			("Jarvis failed with an error", "Jarvis or another tool failed"),
			("The ERP was down that night", "ERP was down"),
			("I saved it on time but forgot to submit it", "Saved but not submitted"),
			("The audit has used a same-day deadline", "Audit or deadline is wrong"),
			("There was a power cut", "Power cut"),
			("My wifi was not working", "Internet problem"),
			("My laptop crashed", "Laptop or computer problem"),
			("I was at a family function", "Family event or travel"),
			("I was busy with a go-live", "Busy with other work"),
			("I forgot to enter it", "Forgot or misunderstood the rule"),
		):
			with self.subTest(text=text):
				self.assertEqual(next(iter(read(text).clear)), expected)
				self.assertEqual(read(text).choose(NOTHING), expected)
		self.assertLessEqual({name for name, _pattern in (*CLEAR, *HINTS)}, set(REASON_TYPES))

	def test_wording_that_only_looks_similar(self):
		"""These would otherwise be called Not Correct although the employee never said it."""
		for text, wrong in (
			("I forgot to submit my timesheet", "Saved but not submitted"),
			("I had to leave for my hometown", "On leave"),
			("I was not on leave that day", "On leave"),
		):
			with self.subTest(text=text):
				self.assertNotIn(wrong, read(text).clear)

	def test_the_days_own_explanation_comes_first(self):
		self.assertEqual(read("I had fever", explanation="Power cut").choose(NOTHING), "Power cut")
		self.assertEqual(
			list(read("I had fever", explanation="Power cut").clear), ["Power cut", "Unwell or fever"]
		)

	def test_work_on_a_holiday_needs_no_words(self):
		worked = {"worked_on_holiday": [DAY]}
		self.assertEqual(read("I forgot it", **worked).choose(NOTHING), HOLIDAY_WORK)
		self.assertEqual(read("", explanation="Power cut", **worked).choose(NOTHING), "Power cut")


class TestHints(UnitTestCase):
	"""Words that only hint at a reason count when ERP confirms it, and are never judged as wrong."""

	def test_confirmed_by_erp(self):
		for text, check, expected in (
			("The status was still not submitted", "Draft Timesheet", "Saved but not submitted"),
			(
				"Adha cancel pannitu pudhusa potten",
				"Corrected Timesheet",
				"Cancelled and corrected the timesheet",
			),
			("The calendar picked the previous month", "Wrong Date", "Wrong date on the timesheet"),
			("I had comp off", "Leave", "On leave"),
			("It was sent before 11 pm, please recheck", "Audit Error", "Audit or deadline is wrong"),
			("We had a release on Sunday", "Holiday Work", HOLIDAY_WORK),
		):
			with self.subTest(text=text):
				reading = read(text)
				self.assertNotIn(expected, reading.clear)
				self.assertEqual(reading.choose(confirm(check)), expected)
				self.assertEqual(reading.choose(confirm(check, result=PARTLY_CORRECT)), expected)
				self.assertNotEqual(reading.choose(NOTHING), expected)
				self.assertNotEqual(reading.choose(confirm(check, result=CANNOT_VERIFY)), expected)

	def test_the_best_confirmed_reason_wins(self):
		reading = read("I cancelled it because the calendar showed another month")
		results = {"Wrong Date": PARTLY_CORRECT, "Corrected Timesheet": CORRECT}
		self.assertEqual(reading.choose(results.get), "Cancelled and corrected the timesheet")

	def test_a_stated_reason_comes_before_a_hint(self):
		self.assertEqual(
			read("Power cut, so it stayed as saved").choose(confirm("Draft Timesheet")), "Power cut"
		)


class TestUnprovable(UnitTestCase):
	def test_tamil_typing_mistakes_and_new_types(self):
		for text, expected in (
			("Current illa veetla, so timesheet podala", "Power cut"),
			("net romba slow", "Internet problem"),
			("marandhe poiten", "Forgot or misunderstood the rule"),
			("Producton isue whole day", "Busy with other work"),
			("I had fevar", "Unwell or fever"),
			("Bike accident on the way home", "Accident"),
			("Heavy rain near my house", "Rain or flood"),
			("Due to a water leak at home I missed it", "Water leak"),
			("We played cricket until midnight", OTHER_REASON),
		):
			with self.subTest(text=text):
				self.assertEqual(read(text).choose(NOTHING), expected)
		for name, _pattern in UNPROVABLE:
			self.assertNotIn(REASON_TYPES.get(name), PROVABLE)

	def test_no_reason_gives_no_type(self):
		for text in (
			"Please waive this one",
			"Sorry for the delay, it will not happen again",
			"Timesheet was late",
			"Kindly consider this. Mail me at a@b.com or see https://x.com/timesheet",
			"Due to this I was charged",
		):
			with self.subTest(text=text):
				self.assertIsNone(read(text).choose(NOTHING))

	def test_a_very_long_text_is_cut(self):
		self.assertEqual(len(reason_types._plain("a" * 50_000)), reason_types.MAX_TEXT)

	def test_name_of_a_new_type(self):
		for text, expected in (
			("because of the water leak at home", "Water leak"),
			("it was late due to my neighbour's noisy party last night", "Neighbour's noisy party"),
			("due to 12-11-2026", None),
			("because I was out", None),
			("because of this delay", None),
			("due to some personal commitments", None),
		):
			with self.subTest(text=text):
				self.assertEqual(name_cause(text), expected)


class TestTypeRecords(UnitTestCase):
	"""What the panel does with the types changes the reading, without a new version of the app."""

	def test_words_added_by_the_panel(self):
		water = reason_type("Water problem", "No Record", words="thanni illa, no water\nmotor repair")
		self.assertEqual(read("Veetla thanni innaiku illa", water).choose(NOTHING), "Water problem")
		self.assertEqual(read("The motor was under repair", water).choose(NOTHING), "Water problem")
		self.assertNotEqual(read("Thanni", water).choose(NOTHING), "Water problem")

	def test_words_for_a_reason_erp_can_check_still_need_erp(self):
		types = [row for row in STANDARD if row.name != "On leave"]
		reading = read("I was in kerala", reason_type("On leave", "Leave", words="kerala"), types=types)
		self.assertEqual(reading.choose(confirm("Leave")), "On leave")
		self.assertEqual(reading.choose(NOTHING), OTHER_REASON)

	def test_types_added_before_are_used_again(self):
		added = reason_type("Office shifting")
		self.assertEqual(read("We were shifting the office", added).choose(NOTHING), "Office shifting")

	def test_disabled_and_renamed_types(self):
		types = [row for row in STANDARD if row.name not in ("Power cut", "On leave", OTHER_REASON)]
		types += [
			reason_type("Power cut", "No Record", disabled=1),
			reason_type(OTHER_REASON, "No Record", disabled=1),
			reason_type("Approved time off", "Leave"),
		]
		self.assertIsNone(read("Power cut", types=types).choose(NOTHING))
		self.assertEqual(read("I was on leave", types=types).choose(NOTHING), "Approved time off")
		self.assertEqual(read("I had comp off", types=types).choose(confirm("Leave")), "Approved time off")


class TestDays(UnitTestCase):
	def choose(self, text, get_result=NOTHING):
		return [reading.choose(get_result) for reading in read(text, days=(DAY, NEXT_DAY))]

	def test_each_day_gets_its_own_reason(self):
		for text in (
			"I was on leave on 12 Nov and there was a power cut on 13 Nov",
			"12-11-2026: on leave. 13-11-2026: power cut",
			"On 12 Nov, I was on leave. On Friday, no power",
			"12th on leave, 13th current illa",
		):
			with self.subTest(text=text):
				self.assertEqual(self.choose(text, confirm("Leave")), ["On leave", "Power cut"])

	def test_one_reason_for_both_days(self):
		for text in (
			"Power cut",
			"Power cut on 12 and 13 Nov",
			"On 12 Nov and 13 Nov, there was a power cut",
			"There was a power cut, so 12 Nov is late. The timesheet of 13 Nov is late too",
		):
			with self.subTest(text=text):
				self.assertEqual(self.choose(text), ["Power cut", "Power cut"])
		text = "I cancelled those timesheets of 12 Nov and 13 Nov to add the task"
		self.assertEqual(self.choose(text), ["Cancelled and corrected the timesheet"] * 2)

	def test_a_day_the_text_leaves_out_is_not_disputed(self):
		self.assertEqual(self.choose("There was a power cut on Friday"), [None, "Power cut"])

	def test_a_sentence_without_a_day_is_not_a_clear_claim(self):
		first, second = read("12 Nov power cut. I was on leave. 13 Nov fever", days=(DAY, NEXT_DAY))
		self.assertEqual(list(first.clear), ["Power cut"])
		self.assertIn("On leave", first.hinted)
		self.assertNotIn("On leave", second.clear | second.hinted)

	def test_a_reason_for_another_day_is_not_a_clear_claim(self):
		_first, second = read(
			"I was on leave on 12 Nov. The timesheet of 13 Nov is late", days=(DAY, NEXT_DAY)
		)
		self.assertEqual((second.clear, second.hinted), ({}, {"On leave": "Leave"}))
		_first, second = read("On leave on 12 Nov because of a wedding. 13 Nov is late", days=(DAY, NEXT_DAY))
		self.assertIsNone(second.choose(confirm("Leave")))

	def test_days_named_in_the_reason(self):
		for text in (
			"12-11-2026",
			"12.11.26",
			"2026-11-12",
			"Nov 12",
			"12 November",
			"12th",
			"12 and 13 Nov",
			"my Thursday timesheet",
		):
			with self.subTest(text=text):
				self.assertTrue(names_day(text, DAY))
				self.assertFalse(names_day(text, date(2026, 11, 20)))


class TestExamples(UnitTestCase):
	"""Made-up texts with the reason each one gives, among them the sets of two separate writers."""

	def test_examples(self):
		one_day, two_days = (
			Path(__file__).with_name("reason_texts.txt").read_text(encoding="utf-8").split("Part 2:")
		)
		cases = [({DAY: label}, text) for label, text in self.get_lines(one_day)]
		for labels, text in self.get_lines(two_days):
			days = (part.split("=") for part in labels.split(","))
			cases.append(({date.fromisoformat(day.strip()): label for day, label in days}, text))

		wrong = []
		for labels, text in cases:
			days = tuple(labels)
			holidays = [day for day, label in labels.items() if label.startswith("H")]
			readings = read(text, days=days, worked_on_holiday=holidays)
			for (_day, label), reading in zip(
				labels.items(), readings if len(days) > 1 else [readings], strict=True
			):
				label = label.strip()[0]
				true_check = REASON_TYPES.get(LABELS.get(label))
				name = reading.choose(confirm(true_check))
				# The part that matters most: nobody is told that a reason they never gave is wrong.
				if (check := reading.clear.get(name)) in PROVABLE:
					self.assertEqual(check, true_check, text)
				expected = LABELS.get(label)
				is_right = name == expected if label != "O" else name and name not in LABELS.values()
				if not is_right:
					wrong.append((label, name, text))
		self.assertLessEqual(len(wrong), 2, wrong)

	def get_lines(self, text):
		return [line.split(" | ", 1) for line in text.splitlines() if " | " in line]


class TestOnSave(UnitTestCase):
	"""What the employee picked or cleared stays; the system fills only what is open."""

	def save(self, day, before=None, reason="There was a power cut", old_reason=None):
		def make(values, text):
			appeal = frappe.new_doc(APPEAL_DOCTYPE)
			appeal.reason = text
			appeal.append("missed_days", {"date": DAY, **values})
			return appeal

		appeal = make(day, reason)
		saved = make(before, old_reason or reason) if before is not None else None
		with (
			patch.object(type(appeal), "get_doc_before_save", return_value=saved),
			patch.object(reason_types.frappe, "get_all", return_value=STANDARD),
			patch(f"{APPEAL_MODULE}.load_records"),
			patch(f"{APPEAL_MODULE}.check_appeal"),
			patch("frappe.msgprint") as self.message,
		):
			days = appeal.get_unread_days()
			self.assertTrue(appeal.set_system_check(days))
			appeal.show_identified_types(days)
		row = appeal.missed_days[0]
		return row.reason_type, row.type_identified

	def test_new_appeal(self):
		self.assertEqual(self.save({}), ("Power cut", 1))
		self.assertIn("Power cut", self.message.call_args.args[0])
		self.assertEqual(self.save({"reason_type": "On leave"}), ("On leave", 0))
		self.message.assert_not_called()

	def test_a_mark_sent_by_the_user_is_ignored(self):
		self.assertEqual(self.save({"reason_type": "On leave", "type_identified": 1}), ("On leave", 0))

	def test_identified_type_is_kept_or_changed(self):
		before = {"reason_type": "Power cut", "type_identified": 1}
		self.assertEqual(self.save({"reason_type": "Power cut"}, before), ("Power cut", 1))
		self.assertEqual(self.save({"reason_type": "On leave"}, before), ("On leave", 0))

	def test_a_cleared_type_stays_cleared_until_the_text_changes(self):
		before = {"reason_type": "Power cut", "type_identified": 1}
		self.assertEqual(self.save({}, before), (None, 0))
		self.assertEqual(self.save({"type_identified": 1}, before), (None, 0))
		self.assertEqual(self.save({"explanation": "I had fever"}, before), ("Unwell or fever", 1))
		self.assertEqual(self.save({}, before, old_reason="Something else"), ("Power cut", 1))


class TestAddType(IntegrationTestCase):
	def test_added_once_with_the_check_of_a_standard_type(self):
		added = reason_types.add_reason_type("TSC test bank strike")
		self.assertEqual(reason_types.add_reason_type("TSC test bank strike"), added)
		self.assertFalse(frappe.db.get_value(REASON_DOCTYPE, added, "check_against"))

		frappe.db.delete(REASON_DOCTYPE, {"name": "Power cut"})
		reason_types.add_reason_type("Power cut")
		self.assertEqual(frappe.db.get_value(REASON_DOCTYPE, "Power cut", "check_against"), "No Record")

	def test_a_built_in_type_is_added_when_it_is_first_used(self):
		frappe.db.delete(REASON_DOCTYPE, {"name": "Accident"})
		day = frappe._dict(date=DAY)
		readings = {DAY: Reading(other="Accident")}
		self.assertEqual(reason_types.identify_reason_types(None, readings, [day]), ["Accident"])
		self.assertEqual((day.reason_type, day.type_identified), ("Accident", 1))
		self.assertEqual(frappe.db.get_value(REASON_DOCTYPE, "Accident", "check_against"), "No Record")
		self.assertEqual(reason_types.identify_reason_types(None, readings, [day]), [])
