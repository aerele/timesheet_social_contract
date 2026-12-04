"""Rules of the social contract, checked against the examples in the agreement.

These tests build a WeekContext in memory, so they need no employees, holiday lists or
timesheets in the database.
"""

from datetime import date, datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from aerele_timesheet_social_contract.compliance import (
	ACCEPTED,
	PARTLY_ACCEPTED,
	REJECTED,
	WeekContext,
	appeal_decision,
	apply_monthly_cap,
	apply_monthly_cap_by_day,
	calculate_contribution,
	decide_days,
	describe_missed_day,
	get_deadline,
	get_latest_auditable_week_end,
	missing_vote_rows,
	split_contribution,
	summarise_days,
)
from aerele_timesheet_social_contract.timesheet import stamp_rows

WEEK_START = date(2026, 11, 2)  # Monday


def make_settings(**overrides):
	settings = frappe._dict(
		effective_from=date(2026, 11, 1),
		base_amount=5000,
		per_day_factor=0.15,
		full_week_factor=1,
		monthly_cap=20000,
		grace_days=1,
		deadline_time="23:59:59",
		deadline_time_zone="Asia/Kolkata",
		month_end_same_day=1,
		minimum_hours_per_day=0,
	)
	settings.update(overrides)
	return settings


def make_context(
	week_start=WEEK_START, logs=None, holidays=None, leave_days=None, settings=None, employee=None
):
	"""WeekContext with data set directly, Saturday and Sunday as holidays by default."""
	context = WeekContext.__new__(WeekContext)
	context.settings = settings or make_settings()
	context.week_start = week_start
	context.week_end = week_start + timedelta(days=6)
	context.range_start = week_start - timedelta(days=14)
	context.range_end = week_start + timedelta(days=70)
	context.employees = {"EMP-1": frappe._dict(name="EMP-1", company="C", **(employee or {}))}
	context.missing_holiday_list = set()
	if holidays is None:
		holidays = set()
		day = context.range_start
		while day <= context.range_end:
			if day.weekday() >= 5:
				holidays.add(day)
			day += timedelta(days=1)
	context.holidays = {"EMP-1": holidays}
	context.leave_days = {"EMP-1": leave_days or set()}
	context.time_logs = {"EMP-1": logs or []}
	return context


def log(work_date, submitted_on, hours=8, docstatus=1):
	return frappe._dict(
		employee="EMP-1",
		docstatus=docstatus,
		from_time=datetime.combine(work_date, datetime.min.time()).replace(hour=10),
		hours=hours,
		sc_submitted_on=submitted_on,
		timesheet_modified=submitted_on,
	)


def at(day, hour=18):
	return datetime.combine(day, datetime.min.time()).replace(hour=hour)


def weekdays(start=WEEK_START):
	return [start + timedelta(days=i) for i in range(5)]


@patch("aerele_timesheet_social_contract.compliance.get_system_timezone", return_value="Asia/Kolkata")
class TestCompliance(UnitTestCase):
	def evaluate(self, **kwargs):
		return make_context(**kwargs).evaluate("EMP-1")

	def test_everything_on_time(self, _tz):
		result = self.evaluate(logs=[log(d, at(d)) for d in weekdays()])
		self.assertEqual(result["working_days"], 5)
		self.assertEqual(result["non_compliant_days"], 0)
		self.assertEqual(result["calculated_contribution"], 0)

	def test_next_day_is_on_time(self, _tz):
		result = self.evaluate(logs=[log(d, at(d + timedelta(days=1), 23)) for d in weekdays()])
		self.assertEqual(result["non_compliant_days"], 0)

	def test_monday_only(self, _tz):
		# You submit Monday, and nothing for Tuesday to Friday. Four days: INR 3,000.
		monday = WEEK_START
		result = self.evaluate(logs=[log(monday, at(monday))])
		self.assertEqual(result["non_compliant_days"], 4)
		self.assertEqual(result["calculated_contribution"], 3000)

	def test_monday_to_thursday_entered_on_friday(self, _tz):
		# Monday, Tuesday and Wednesday are late; Thursday is on time. Three days: INR 2,250.
		friday = WEEK_START + timedelta(days=4)
		logs = [log(d, at(friday)) for d in weekdays()[:4]] + [log(friday, at(friday))]
		result = self.evaluate(logs=logs)
		self.assertEqual(result["non_compliant_days"], 3)
		self.assertEqual(result["calculated_contribution"], 2250)

	def test_friday_submitted_on_sunday(self, _tz):
		# The deadline was Saturday night. One day: INR 750.
		days = weekdays()
		logs = [log(d, at(d)) for d in days[:4]] + [log(days[4], at(days[4] + timedelta(days=2), 10))]
		result = self.evaluate(logs=logs)
		self.assertEqual(result["non_compliant_days"], 1)
		self.assertEqual(result["calculated_contribution"], 750)

	def test_nothing_submitted(self, _tz):
		# You work Monday to Friday and submit nothing that week. Full week: INR 5,000.
		result = self.evaluate()
		self.assertEqual(result["non_compliant_days"], 5)
		self.assertEqual(result["calculated_contribution"], 5000)

	def test_draft_does_not_count(self, _tz):
		logs = [log(d, at(d)) for d in weekdays()[:4]] + [log(weekdays()[4], None, docstatus=0)]
		result = self.evaluate(logs=logs)
		self.assertEqual(result["non_compliant_days"], 1)
		self.assertIn("draft", result["days"][4]["remarks"].lower())

	def test_leave_is_not_a_working_day(self, _tz):
		days = weekdays()
		result = self.evaluate(logs=[log(d, at(d)) for d in days[1:]], leave_days={days[0]})
		self.assertEqual(result["working_days"], 4)
		self.assertEqual(result["non_compliant_days"], 0)
		self.assertEqual(result["days"][0]["day_type"], "Leave")

	def test_weekend_work_is_a_working_day(self, _tz):
		saturday = WEEK_START + timedelta(days=5)
		logs = [log(d, at(d)) for d in weekdays()] + [log(saturday, at(saturday + timedelta(days=3)))]
		result = self.evaluate(logs=logs)
		self.assertEqual(result["working_days"], 6)
		self.assertEqual(result["days"][5]["day_type"], "Worked on Holiday")
		self.assertEqual(result["non_compliant_days"], 1)

	def test_before_effective_date_and_joining(self, _tz):
		week = date(2026, 10, 26)
		result = self.evaluate(week_start=week, employee={"date_of_joining": None})
		# Only Sunday 1 Nov is on or after the effective date, and it is a holiday.
		self.assertEqual(result["working_days"], 0)

		result = self.evaluate(employee={"date_of_joining": WEEK_START + timedelta(days=3)})
		self.assertEqual(result["working_days"], 2)

	def test_month_end_is_same_day(self, _tz):
		# Monday 30 Nov 2026 is the last working day of November.
		week = date(2026, 11, 30)
		monday = week
		late_by_a_day = self.evaluate(week_start=week, logs=[log(monday, at(monday + timedelta(days=1), 9))])
		self.assertEqual(late_by_a_day["days"][0]["compliant"], 0)

		same_day = self.evaluate(week_start=week, logs=[log(monday, at(monday, 23))])
		self.assertEqual(same_day["days"][0]["compliant"], 1)

		# Tuesday 1 Dec is back to the next-day rule.
		tuesday = week + timedelta(days=1)
		next_day = self.evaluate(week_start=week, logs=[log(tuesday, at(tuesday + timedelta(days=1), 23))])
		self.assertEqual(next_day["days"][1]["compliant"], 1)

	def test_leave_does_not_move_month_end(self, _tz):
		# Leave on Monday 30 Nov, applied after Friday 27 Nov was submitted on Saturday.
		# Friday keeps the usual Saturday-night deadline.
		week = date(2026, 11, 23)
		friday = week + timedelta(days=4)
		result = self.evaluate(
			week_start=week,
			logs=[log(friday, at(friday + timedelta(days=1), 18))],
			leave_days={date(2026, 11, 30)},
		)
		self.assertEqual(result["days"][4]["deadline"], datetime(2026, 11, 28, 23, 59, 59))
		self.assertEqual(result["days"][4]["compliant"], 1)

	def test_relieving_date_is_month_end(self, _tz):
		# Relieved on Friday 27 Nov: Friday is the last working day, so it is due the same day.
		week = date(2026, 11, 23)
		friday = week + timedelta(days=4)
		result = self.evaluate(week_start=week, employee={"relieving_date": friday})
		self.assertEqual(result["days"][4]["deadline"], datetime(2026, 11, 27, 23, 59, 59))

	def test_minimum_hours(self, _tz):
		settings = make_settings(minimum_hours_per_day=4)
		result = self.evaluate(logs=[log(d, at(d), hours=2) for d in weekdays()], settings=settings)
		self.assertEqual(result["non_compliant_days"], 5)

	def test_missing_holiday_list_stops_the_audit(self, _tz):
		context = make_context()
		context.missing_holiday_list = {"EMP-1"}
		self.assertRaises(frappe.ValidationError, context.evaluate, "EMP-1")


@patch("aerele_timesheet_social_contract.compliance.get_system_timezone", return_value="Asia/Kolkata")
class TestRules(UnitTestCase):
	def test_contribution_table(self, _tz):
		settings = make_settings()
		self.assertEqual(calculate_contribution(5, 0, settings), 0)
		self.assertEqual(calculate_contribution(5, 1, settings), 750)
		self.assertEqual(calculate_contribution(5, 2, settings), 1500)
		self.assertEqual(calculate_contribution(5, 3, settings), 2250)
		self.assertEqual(calculate_contribution(5, 4, settings), 3000)
		self.assertEqual(calculate_contribution(5, 5, settings), 5000)
		self.assertEqual(calculate_contribution(0, 0, settings), 0)

	def test_contribution_uses_settings(self, _tz):
		settings = make_settings(base_amount=1000, per_day_factor=0.2, full_week_factor=2)
		self.assertEqual(calculate_contribution(5, 2, settings), 400)
		self.assertEqual(calculate_contribution(5, 5, settings), 2000)

	def test_monthly_cap(self, _tz):
		self.assertEqual(apply_monthly_cap(5000, 10000, 20000)[0], 5000)
		amount, note = apply_monthly_cap(5000, 18000, 20000)
		self.assertEqual(amount, 2000)
		self.assertTrue(note)
		self.assertEqual(apply_monthly_cap(5000, 20000, 20000)[0], 0)
		self.assertEqual(apply_monthly_cap(5000, 99999, 0)[0], 5000)

	def test_deadline(self, _tz):
		friday = date(2026, 11, 6)
		self.assertEqual(get_deadline(friday, None, make_settings()), datetime(2026, 11, 7, 23, 59, 59))
		self.assertEqual(get_deadline(friday, friday, make_settings()), datetime(2026, 11, 6, 23, 59, 59))

	def test_deadline_in_other_system_time_zone(self, tz):
		tz.return_value = "UTC"
		self.assertEqual(
			get_deadline(date(2026, 11, 6), None, make_settings()), datetime(2026, 11, 7, 18, 29, 59)
		)

	def test_latest_auditable_week(self, _tz):
		settings = make_settings()
		# Run on Sunday 15 Nov: audits 2 to 8 Nov.
		self.assertEqual(get_latest_auditable_week_end(settings, date(2026, 11, 15)), date(2026, 11, 8))
		# Monday 9 Nov: Sunday 8's deadline (Monday night) has not passed, so 26 Oct to 1 Nov.
		self.assertEqual(get_latest_auditable_week_end(settings, date(2026, 11, 9)), date(2026, 11, 1))
		self.assertEqual(get_latest_auditable_week_end(settings, date(2026, 11, 10)), date(2026, 11, 8))


class TestSubmissionStamps(UnitTestCase):
	def row(self, **kw):
		base = dict(
			from_time="2026-11-02 10:00:00",
			to_time="2026-11-02 12:00:00",
			hours=2,
			activity_type="Development",
			project="P1",
			task="T1",
			is_billable=1,
			description="Work",
		)
		base.update(kw)
		return frappe._dict(base)

	def test_amendment_keeps_original_time_for_unchanged_rows(self):
		original_time = datetime(2026, 11, 2, 19, 0)
		now = datetime(2026, 11, 5, 9, 0)
		original = [
			self.row(sc_submitted_on=original_time),
			self.row(task="T2", sc_submitted_on=original_time),
		]
		amended = [self.row(), self.row(task="T2", description="Changed"), self.row(task="T3")]

		stamp_rows(amended, original, now)

		self.assertEqual(amended[0].sc_submitted_on, original_time)
		self.assertEqual(amended[1].sc_submitted_on, now)
		self.assertEqual(amended[2].sc_submitted_on, now)

	def test_duplicate_rows_inherit_once_each(self):
		t1, t2 = datetime(2026, 11, 2, 19, 0), datetime(2026, 11, 2, 20, 0)
		original = [self.row(sc_submitted_on=t2), self.row(sc_submitted_on=t1)]
		amended = [self.row(), self.row(), self.row()]
		now = datetime(2026, 11, 5)

		stamp_rows(amended, original, now)

		self.assertEqual([r.sc_submitted_on for r in amended], [t1, t2, now])


def day(on, working=1, compliant=0, waived=0):
	return frappe._dict(date=on, is_working_day=working, compliant=compliant, waived=waived)


class TestAppealDays(UnitTestCase):
	"""Panel decisions per day, and what waiving days does to the week's contribution."""

	FRI, SUN = date(2026, 11, 13), date(2026, 11, 15)

	def week_of_late_days(self, waived=()):
		start = date(2026, 11, 2)
		return [day(start + timedelta(days=i), waived=int(i in waived)) for i in range(5)]

	def test_waiving_keeps_the_full_week_rule_for_what_remains(self):
		settings = make_settings()
		self.assertEqual(summarise_days(self.week_of_late_days(), settings)["calculated_contribution"], 5000)
		one_waived = summarise_days(self.week_of_late_days(waived=(0,)), settings)
		self.assertEqual(one_waived["calculated_contribution"], 3000)
		self.assertEqual(one_waived["working_days"], 5)
		self.assertEqual(one_waived["non_compliant_days"], 4)
		self.assertEqual(
			summarise_days(self.week_of_late_days(waived=range(5)), settings)["calculated_contribution"], 0
		)

	def test_week_of_9_nov_waiving_sunday(self):
		# Holiday Monday, compliant Tuesday to Thursday, late Friday and late worked Sunday.
		days = [
			day(date(2026, 11, 9), working=0),
			*[day(date(2026, 11, d), compliant=1) for d in (10, 11, 12)],
			day(self.FRI),
			day(date(2026, 11, 14), working=0),
			day(self.SUN),
		]
		self.assertEqual(summarise_days(days, make_settings())["calculated_contribution"], 1500)
		days[-1].waived = 1
		result = summarise_days(days, make_settings())
		self.assertEqual(result["calculated_contribution"], 750)
		self.assertEqual(result["compliant_days"], 4)

	def test_undated_votes_decide_every_day(self):
		votes = [("a", None, "Accept"), ("b", None, "Accept")]
		results = decide_days([self.FRI, self.SUN], votes, 2)
		self.assertEqual(results, {self.FRI: ACCEPTED, self.SUN: ACCEPTED})
		self.assertEqual(appeal_decision(results), ACCEPTED)

		rejected = decide_days([self.FRI, self.SUN], [("a", None, "Reject"), ("b", None, "Reject")], 2)
		self.assertEqual(appeal_decision(rejected), REJECTED)

	def test_one_vote_is_not_a_decision(self):
		results = decide_days([self.FRI, self.SUN], [("a", None, "Reject")], 2)
		self.assertEqual(appeal_decision(results), "")

	def test_split_by_day_is_partly_accepted(self):
		votes = [
			("a", self.FRI, "Reject"),
			("b", self.FRI, "Reject"),
			("a", self.SUN, "Accept"),
			("b", self.SUN, "Accept"),
		]
		results = decide_days([self.FRI, self.SUN], votes, 2)
		self.assertEqual(results, {self.FRI: REJECTED, self.SUN: ACCEPTED})
		self.assertEqual(appeal_decision(results), PARTLY_ACCEPTED)

	def test_dated_vote_replaces_the_members_blank_vote(self):
		# Both reject everything, except that both accept Sunday.
		votes = [
			("a", None, "Reject"),
			("b", None, "Reject"),
			("a", self.SUN, "Accept"),
			("b", self.SUN, "Accept"),
		]
		results = decide_days([self.FRI, self.SUN], votes, 2)
		self.assertEqual(results, {self.FRI: REJECTED, self.SUN: ACCEPTED})

	def test_mixed_blank_and_dated_votes_can_leave_a_day_undecided(self):
		results = decide_days([self.FRI, self.SUN], [("a", None, "Accept"), ("b", self.SUN, "Accept")], 2)
		self.assertEqual(results, {self.FRI: "", self.SUN: ACCEPTED})
		self.assertEqual(appeal_decision(results), "")

	def test_accept_wins_a_tie_as_before(self):
		votes = [("a", None, "Accept"), ("b", None, "Accept"), ("c", None, "Reject"), ("d", None, "Reject")]
		self.assertEqual(decide_days([self.FRI], votes, 2), {self.FRI: ACCEPTED})

	def test_without_late_days_all_votes_make_one_decision(self):
		results = decide_days([], [("a", None, "Accept"), ("b", None, "Accept")], 2)
		self.assertEqual(results, {None: ACCEPTED})
		self.assertEqual(appeal_decision(results), ACCEPTED)


class TestAppealForm(UnitTestCase):
	"""What the appeal fills in by itself: the panel's empty vote rows and each missed day's evidence."""

	FRI, SUN = date(2026, 11, 13), date(2026, 11, 15)
	PANEL = ("a@x", "b@x", "c@x")

	def test_a_row_for_each_member_and_day(self):
		rows = missing_vote_rows(self.PANEL, [self.FRI, self.SUN], [])
		self.assertEqual(len(rows), 6)
		self.assertEqual(rows[0], ("a@x", self.FRI))

	def test_a_whole_week_vote_needs_no_rows(self):
		rows = missing_vote_rows(self.PANEL, [self.FRI, self.SUN], [("a@x", None, "Reject")])
		self.assertNotIn("a@x", {member for member, _ in rows})
		self.assertEqual(len(rows), 4)

	def test_existing_rows_are_kept(self):
		votes = [("b@x", self.FRI, "Accept"), ("c@x", self.SUN, None)]
		rows = missing_vote_rows(self.PANEL, [self.FRI, self.SUN], votes)
		self.assertNotIn(("b@x", self.FRI), rows)
		self.assertNotIn(("c@x", self.SUN), rows)
		self.assertEqual(len(rows), 4)

	def test_empty_rows_do_not_count_as_votes(self):
		votes = [("a@x", None, "Accept"), ("a@x", self.FRI, None), ("b@x", None, "Accept")]
		self.assertEqual(decide_days([self.FRI], votes, 2), {self.FRI: ACCEPTED})

	def test_evidence_of_a_late_submission(self):
		text = describe_missed_day(
			frappe._dict(
				remarks="Submitted after the deadline.",
				deadline=datetime(2026, 11, 14, 23, 59, 59),
				first_submission=datetime(2026, 11, 15, 11, 25, 8),
				submitted_hours=7,
				on_time_hours=0,
			)
		)
		self.assertTrue(text.startswith("Submitted after the deadline."))
		self.assertIn("first submitted", text)
		self.assertIn("7.0 h submitted, 0.0 h on time", text)

	def test_evidence_when_never_submitted(self):
		text = describe_missed_day(
			frappe._dict(deadline=datetime(2026, 11, 14, 23, 59, 59), submitted_hours=0, on_time_hours=0)
		)
		self.assertIn("never submitted", text)


class TestContributionPerDay(UnitTestCase):
	"""Each charged day carries its own share of the week, capped by the month the day falls in."""

	NOV = tuple(date(2026, 11, d) for d in (23, 24, 25, 26, 27))

	def test_part_week_is_the_per_day_amount(self):
		self.assertEqual(split_contribution(self.NOV[:2], 1500), {self.NOV[0]: 750, self.NOV[1]: 750})

	def test_full_week_is_shared_equally(self):
		self.assertEqual(set(split_contribution(self.NOV, 5000).values()), {1000})

	def test_rounding_remainder_on_the_last_day(self):
		amounts = split_contribution(self.NOV[:3], 5000)
		self.assertEqual(list(amounts.values()), [1666.67, 1666.67, 1666.66])
		self.assertEqual(round(sum(amounts.values()), 2), 5000)

	def test_no_charged_days(self):
		self.assertEqual(split_contribution([], 0), {})

	def test_cap_follows_the_month_of_each_day(self):
		# Week of 30 Nov: Monday in November, Tuesday in December. November has room for 500 only.
		mon, tue = date(2026, 11, 30), date(2026, 12, 1)
		amounts, note = apply_monthly_cap_by_day({mon: 750, tue: 750}, {(2026, 11): 19500}, 20000)
		self.assertEqual(amounts, {mon: 500, tue: 750})
		self.assertIn("Reduced from", note)

	def test_cap_takes_the_last_days_first(self):
		amounts, _note = apply_monthly_cap_by_day(
			dict.fromkeys(self.NOV[:3], 750), {(2026, 11): 19000}, 20000
		)
		self.assertEqual(list(amounts.values()), [750, 250, 0])

	def test_no_cap(self):
		amounts, note = apply_monthly_cap_by_day({self.NOV[0]: 750}, {(2026, 11): 50000}, 0)
		self.assertEqual(amounts, {self.NOV[0]: 750})
		self.assertIsNone(note)
