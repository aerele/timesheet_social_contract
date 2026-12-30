"""System check of the reason given in an appeal.

Each missed day has a reason type, read from the employee's text or picked by the employee. The type is
linked to one of the checks below, which compares the reason with the employee's timesheets, leave and
holidays and says whether it is true. Whether a true reason excuses the delay is for the panel to decide.
When no record proves or disproves the reason the result is Cannot Verify, never a guess.

Only the appealing employee's own records are quoted. They are read without the user's permissions,
because the employee and the panel must see the same result.
"""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import frappe
from frappe import _
from frappe.utils import cint, flt, format_datetime, formatdate, get_datetime, getdate, strip_html

from aerele_timesheet_social_contract.compliance import (
	APPEAL_DOCTYPE,
	DAY_HOLIDAY,
	DAY_LEAVE,
	WeekContext,
	describe_missed_day,
	get_settings,
	get_week_bounds,
)
from aerele_timesheet_social_contract.timesheet import ROW_KEY_FIELDS, SUBMITTED_ON_FIELD

if TYPE_CHECKING:
	from aerele_timesheet_social_contract.reason_types import Reading

REASON_DOCTYPE = "Timesheet Appeal Reason"
APPEAL_DAY_DOCTYPE = "Timesheet Appeal Day"
# The type of a reason that fits none of the others.
OTHER_REASON = "Other reason"

CORRECT = "Correct"
PARTLY_CORRECT = "Partly Correct"
NOT_CORRECT = "Not Correct"
CANNOT_VERIFY = "Cannot Verify"

# How far before the first missed day a timesheet entered under a wrong date can have been created.
LOOKBACK_DAYS = 31
# Hours before the deadline in which other people's timesheets show that ERP was working.
ACTIVITY_HOURS = 3
MAX_CHANGES_SHOWN = 6
MAX_QUOTE = 200

ILLNESS = re.compile(
	r"\b(fever|sick|sickness|ill|illness|unwell|medical|hospital\w*|doctor|health|cold|flu|viral|infection"
	r"|headache|migraine|surgery|injur\w+|vomit\w*|food poison\w*|not (feeling |keeping )?well)\b",
	re.IGNORECASE,
)
# Someone else's illness is not the employee's own.
RELATIVE = re.compile(
	r"\b(father|dad|mother|mom|mum|parents?|wife|husband|spouse|son|daughter|child|children|kids?|baby"
	r"|brother|sister|grand\w+|uncle|aunt|cousin|in-law|relatives?|family|friends?)\b",
	re.IGNORECASE,
)
WARNING = re.compile(
	r"one[- ]time|\bwarning|last chance|\bfuture|\bfurther|going forward|next time|\brepeat",
	re.IGNORECASE,
)
REFERENCE = re.compile(r"\b(?:TS|HR-LAP)-\d{4}-\d{5}(?:-\d+)?\b")


def load_records(appeal) -> "AppealRecords":
	return AppealRecords(appeal.employee, [getdate(day.date) for day in appeal.missed_days])


def check_appeal(appeal, records: "AppealRecords", readings: dict[date, "Reading"]) -> None:
	"""Sets the System Check and System Analysis of each missed day, and the appeal's other findings.
	`readings` is what the employee's text says about each day."""
	types = {day.reason_type for day in appeal.missed_days if day.reason_type}
	checks = dict(
		frappe.get_all(
			REASON_DOCTYPE,
			filters={"name": ["in", list(types)]},
			fields=["name", "check_against"],
			as_list=True,
		)
	)
	for day in appeal.missed_days:
		day.system_check, day.system_analysis = check_day(
			records, day, checks.get(day.reason_type), readings.get(getdate(day.date))
		)

	text = " ".join([appeal.reason or "", *(day.explanation or "" for day in appeal.missed_days)])
	appeal.system_findings = "\n".join(
		[*check_references(records, text), *describe_earlier_appeals(appeal, types)]
	)


def try_check(records: "AppealRecords", day, check: str) -> str:
	"""The result a check would give for this day."""
	return CHECKS[check](DayCase(records, day))[0] if check in CHECKS else CANNOT_VERIFY


def check_day(
	records: "AppealRecords", day, check: str | None, reading: "Reading | None" = None
) -> tuple[str, str]:
	"""Result and analysis for one missed day. `check` is what its reason type is checked against."""
	case = DayCase(records, day)
	also_said = []
	if not day.reason_type:
		result, text = CANNOT_VERIFY, _("No reason type is set for this day, so there is nothing to check.")
	elif check not in CHECKS:
		result = CANNOT_VERIFY
		text = _("The reason type {0} is not linked to a check yet. The panel can link one.").format(
			day.reason_type
		)
	else:
		result, text = CHECKS[check](case)
		if result == NOT_CORRECT and cint(day.type_identified) and check not in _get_clear_checks(reading):
			result = CANNOT_VERIFY
			text += " " + _("The text does not clearly say this, so it is not judged as wrong.")
		result, also_said = _check_other_reasons(case, day, check, reading, result)

	lines = [text, *also_said, describe_timeline(case)]
	if facts := find_other_facts(case, check, text):
		lines.append(_("Also found: {0}").format(" ".join(facts)))
	return result, "\n".join(lines)


def _get_clear_checks(reading: "Reading | None") -> set[str]:
	return set(reading.clear.values()) if reading else set()


def _check_other_reasons(
	case: "DayCase", day, check: str, reading: "Reading | None", result: str
) -> tuple[str, list[str]]:
	"""The other reasons the text gives for the day, each with its own result. A true one softens Not
	Correct, because then only a part of the text is wrong."""
	if not reading:
		return result, []

	lines = []
	for name, other_check in reading.clear.items():
		if name == day.reason_type or other_check not in CHECKS or (other_check == check != "No Record"):
			continue
		other_result, text = CHECKS[other_check](case)
		if result == NOT_CORRECT and other_result in (CORRECT, PARTLY_CORRECT):
			result = PARTLY_CORRECT
		line = _("Also said: {0} ({1}).").format(_(name), _(other_result))
		lines.append(line if other_result == CANNOT_VERIFY else f"{line} {text}")

	if day.reason_type == OTHER_REASON:
		for name, other_check in reading.hinted.items():
			other_result, text = CHECKS[other_check](case)
			if other_result == NOT_CORRECT:
				lines.append(
					_("The text may also mean “{0}”, but ERP does not show it: {1}").format(_(name), text)
				)
	return result, lines


# --- Records


@dataclass
class DayEntry:
	"""The rows one timesheet has for one date. `timesheet` may be cancelled or deleted by now."""

	timesheet: dict
	date: date
	rows: list

	@property
	def name(self) -> str:
		return self.timesheet.name

	@property
	def created_on(self) -> datetime:
		return get_datetime(self.timesheet.creation)

	@property
	def closed_on(self) -> datetime:
		"""When a cancelled or deleted timesheet was cancelled or deleted."""
		return get_datetime(self.timesheet.deleted_on or self.timesheet.modified)

	@property
	def is_live(self) -> bool:
		return not self.timesheet.deleted_on and cint(self.timesheet.docstatus) < 2

	@property
	def hours(self) -> float:
		return flt(sum(flt(row.hours) for row in self.rows), 2)

	@property
	def submitted_on(self) -> datetime | None:
		"""When these rows were submitted. None for a draft, or when the time was not recorded."""
		docstatus = cint(self.timesheet.docstatus)
		if docstatus == 0:
			return None

		stamps = [get_datetime(row[SUBMITTED_ON_FIELD]) for row in self.rows if row.get(SUBMITTED_ON_FIELD)]
		if len(stamps) < len(self.rows):
			return get_datetime(self.timesheet.modified) if docstatus == 1 else None
		# The backfill gave timesheets cancelled before this app was installed their creation time.
		# That is not when they were submitted.
		if docstatus == 2 and self.created_on in stamps:
			return None
		return max(stamps)

	def is_on_time(self, deadline: datetime) -> bool:
		return bool(self.submitted_on and self.submitted_on <= deadline)


class AppealRecords:
	"""Loads what the checks need for one employee and the missed days of one audit week."""

	def __init__(self, employee: str, dates: list[date]):
		self.employee = employee
		self.first_date = min(dates)
		self.last_date = max(dates)
		self.entries = self._load_entries()
		self.leaves = self._load_leaves()
		self.holidays: set[date] | None = None
		self.rechecked = self._recheck_week()

	def _load_entries(self) -> list[DayEntry]:
		since = self.first_date - timedelta(days=LOOKBACK_DAYS)
		timesheets = frappe.get_all(
			"Timesheet",
			filters={"employee": self.employee, "creation": [">=", since]},
			fields=["name", "docstatus", "creation", "modified", "amended_from"],
		)
		rows: dict[str, list] = {}
		for row in frappe.get_all(
			"Timesheet Detail",
			filters={"parenttype": "Timesheet", "parent": ["in", [ts.name for ts in timesheets]]},
			fields=["parent", *ROW_KEY_FIELDS, SUBMITTED_ON_FIELD],
			order_by="parent, idx",
		):
			rows.setdefault(row.parent, []).append(row)
		documents = [(ts, rows.get(ts.name, [])) for ts in timesheets]

		for deleted in frappe.get_all(
			"Deleted Document",
			filters={
				"deleted_doctype": "Timesheet",
				"restored": 0,
				"creation": [">=", since],
				"data": ["like", f'%"employee": "{self.employee}"%'],
			},
			fields=["data", "creation"],
		):
			timesheet = frappe._dict(json.loads(deleted.data))
			if timesheet.employee == self.employee:
				timesheet.deleted_on = deleted.creation
				documents.append((timesheet, [frappe._dict(row) for row in timesheet.time_logs or []]))

		entries = []
		for timesheet, time_logs in documents:
			by_date: dict[date, list] = {}
			for row in time_logs:
				if row.from_time:
					by_date.setdefault(getdate(row.from_time), []).append(row)
			entries.extend(DayEntry(timesheet, day, day_rows) for day, day_rows in by_date.items())
		return sorted(entries, key=lambda entry: entry.created_on)

	def _load_leaves(self) -> list[dict]:
		return frappe.get_all(
			"Leave Application",
			filters={
				"employee": self.employee,
				"from_date": ["<=", self.last_date + timedelta(days=1)],
				"to_date": [">=", self.first_date - timedelta(days=1)],
			},
			fields=[
				"name",
				"status",
				"docstatus",
				"from_date",
				"to_date",
				"half_day",
				"half_day_date",
				"leave_type",
				"description",
				"creation",
				"amended_from",
			],
			order_by="creation",
		)

	def _recheck_week(self) -> dict[date, dict]:
		"""The week judged again with today's records: leave approved, holidays added or timesheets
		cancelled since the audit count here."""
		employee = frappe.db.get_value(
			"Employee",
			self.employee,
			["name", "company", "date_of_joining", "relieving_date"],
			as_dict=True,
		)
		context = WeekContext(get_settings(), get_week_bounds(self.first_date)[0], [employee])
		if self.employee in context.missing_holiday_list:
			return {}
		self.holidays = context.holidays.get(self.employee, set())
		return {row["date"]: frappe._dict(row) for row in context.evaluate(self.employee)["days"]}

	def has_entry(self, timesheet: str, day: date) -> bool:
		return any(entry.name == timesheet and entry.date == day for entry in self.entries)

	def get_amended_names(self, timesheet: dict) -> set[str]:
		"""The timesheets that `timesheet` is an amendment of, directly or through other amendments."""
		amended_from = {entry.name: entry.timesheet.amended_from for entry in self.entries}
		names, name = set(), timesheet.amended_from
		while name and name not in names:
			names.add(name)
			name = amended_from.get(name)
		return names

	def count_saved_by_others(self, start: datetime, end: datetime) -> int:
		return frappe.db.count(
			"Timesheet", {"employee": ["!=", self.employee], "creation": ["between", [start, end]]}
		)

	def get_change_log(self, timesheet: str) -> list[tuple[datetime, dict]]:
		"""Recorded changes. Empty when Track Changes was off for Timesheet at the time."""
		return [
			(get_datetime(version.creation), json.loads(version.data or "{}"))
			for version in frappe.get_all(
				"Version",
				filters={"ref_doctype": "Timesheet", "docname": timesheet},
				fields=["creation", "data"],
				order_by="creation",
			)
		]


class DayCase:
	"""One missed day with the records that belong to it."""

	def __init__(self, records: AppealRecords, day):
		self.records = records
		self.date = getdate(day.date)
		self.rechecked = records.rechecked.get(self.date)
		self.audit_deadline = get_datetime(day.deadline)
		# The deadline by today's records, unless the day needs no timesheet any more.
		self.deadline = (self.rechecked or {}).get("deadline") or self.audit_deadline
		self.entries = [entry for entry in records.entries if entry.date == self.date]
		self.live_entries = [entry for entry in self.entries if entry.is_live]
		self.leave = self.get_leave(self.date)

	def get_leave(self, day: date) -> dict | None:
		"""The leave application that counts for `day`: approved before open, full day before half."""
		leaves = [leave for leave in self._covering(day) if is_active_leave(leave)]
		return max(leaves, key=lambda leave: (is_approved(leave), not is_half_day(leave, day)), default=None)

	def get_dropped_leave(self, day: date) -> dict | None:
		return next((leave for leave in self._covering(day) if not is_active_leave(leave)), None)

	def _covering(self, day: date) -> list[dict]:
		return [
			leave
			for leave in self.records.leaves
			if getdate(leave.from_date) <= day <= getdate(leave.to_date)
		]

	def get_applied_on(self, leave: dict) -> datetime:
		"""When leave was first applied for this day: an amended application keeps its first time."""
		covering = {other.name: other for other in self._covering(self.date)}
		while leave.amended_from in covering:
			leave = covering[leave.amended_from]
		return get_datetime(leave.creation)

	def get_attendance(self) -> str | None:
		return frappe.db.get_value(
			"Attendance",
			{"employee": self.records.employee, "attendance_date": self.date, "docstatus": 1},
			"status",
		)


def is_approved(leave: dict) -> bool:
	return leave.status == "Approved" and cint(leave.docstatus) == 1


def is_active_leave(leave: dict) -> bool:
	return cint(leave.docstatus) < 2 and leave.status in ("Approved", "Open")


def is_half_day(leave: dict, day: date) -> bool:
	return bool(cint(leave.half_day)) and getdate(leave.half_day_date or leave.from_date) == day


# --- Checks: each returns (result, text)


def check_leave(case: DayCase) -> tuple[str, str]:
	leave = case.leave
	if not leave:
		return _check_without_leave(case)

	problems = []
	if not is_approved(leave):
		problems.append(_("It is not approved yet."))
	if is_half_day(leave, case.date):
		problems.append(_("It is a half day, which still needs a timesheet."))
	if late := _describe_late_leave(case, leave):
		problems.append(late)
	if case.live_entries:
		problems.append(
			_("A timesheet exists for the same day: {0}.").format(_list_entries(case.live_entries))
		)

	text = _("Leave application {0} covers {1}.").format(leave.name, _day(case.date))
	if problems:
		return PARTLY_CORRECT, " ".join([text, *problems])
	return CORRECT, text + " " + _("It was applied on {0}, before the deadline, and is approved.").format(
		_time(case.get_applied_on(leave))
	)


def _check_without_leave(case: DayCase) -> tuple[str, str]:
	text = _("No leave application covers {0}.").format(_day(case.date))
	if dropped := case.get_dropped_leave(case.date):
		status = _("rejected") if dropped.status == "Rejected" else _("cancelled")
		text = _("Leave application {0} for {1} was {2}.").format(dropped.name, _day(case.date), status)
	elif (attendance := case.get_attendance()) in ("Absent", "On Leave", "Half Day"):
		return PARTLY_CORRECT, text + " " + _("Attendance for the day is marked {0}.").format(_(attendance))

	for day in (case.date - timedelta(days=1), case.date + timedelta(days=1)):
		if nearby := case.get_leave(day):
			text += " " + _("{0} covers {1}, not this day.").format(nearby.name, _day(day))
	return NOT_CORRECT, text


def check_unwell(case: DayCase) -> tuple[str, str]:
	leave = case.leave
	if leave and _mentions_illness(leave):
		text = _("Leave application {0} covers {1} and gives illness as the reason ({2}).").format(
			leave.name, _leave_day(leave, case.date), _leave_reason(leave)
		)
		problems = [] if is_approved(leave) else [_("It is not approved yet.")]
		if late := _describe_late_leave(case, leave):
			problems.append(late)
		return (PARTLY_CORRECT if problems else CORRECT), " ".join([text, *problems])

	texts = []
	if leave:
		texts.append(
			_(
				"Leave application {0} covers {1}, but its reason does not say that the employee was ill ({2})."
			).format(leave.name, _leave_day(leave, case.date), _leave_reason(leave))
		)
	for day in (case.date - timedelta(days=1), case.date + timedelta(days=1)):
		nearby = case.get_leave(day)
		if nearby and nearby != leave and _mentions_illness(nearby):
			texts.append(
				_(
					"Leave application {0} gives illness as the reason ({1}), but it covers {2}, not {3}."
				).format(nearby.name, _leave_reason(nearby), _day(day), _day(case.date))
			)
	if texts:
		return PARTLY_CORRECT, " ".join(texts)

	text = _("No leave application covers {0}, so ERP cannot confirm the illness.").format(_day(case.date))
	if attendance := case.get_attendance():
		text += " " + _("Attendance is marked {0}, which does not prove or rule out illness.").format(
			_(attendance)
		)
	return CANNOT_VERIFY, text


def check_holiday_work(case: DayCase) -> tuple[str, str]:
	if case.records.holidays is None:
		return CANNOT_VERIFY, _("No Holiday List is assigned to this employee.")
	if case.date not in case.records.holidays:
		return NOT_CORRECT, _("{0} is a working day in the employee's Holiday List.").format(_day(case.date))
	if not case.live_entries:
		return PARTLY_CORRECT, _(
			"{0} is a holiday in the employee's Holiday List, but no timesheet shows work on it."
		).format(_day(case.date))
	return CORRECT, _(
		"{0} is a holiday in the employee's Holiday List, and work is logged on it: {1}."
	).format(_day(case.date), _list_entries(case.live_entries))


def check_wrong_date(case: DayCase) -> tuple[str, str]:
	return _check_reentered(case, wrong_date=True)


def check_corrected(case: DayCase) -> tuple[str, str]:
	return _check_reentered(case, wrong_date=False)


def _check_reentered(case: DayCase, wrong_date: bool) -> tuple[str, str]:
	"""Compares each timesheet of the day with the cancelled or deleted one it replaced. The reason
	is correct only if the earlier one was on time and nothing else changed."""
	if not case.live_entries:
		cancelled = [entry for entry in case.entries if not entry.is_live]
		if cancelled and not wrong_date:
			return PARTLY_CORRECT, _(
				"{0} was cancelled, but no timesheet was entered again for this day."
			).format(_list_entries(cancelled))
		return CANNOT_VERIFY, _("No timesheet is dated {0} now, so there is nothing to compare.").format(
			_day(case.date)
		)

	texts, result, unmatched = [], CORRECT, []
	for new in case.live_entries:
		old = _find_replaced(new, case.records, case.deadline, wrong_date)
		if not old:
			unmatched.append(new)
			continue
		is_correct, text = _describe_replacement(old, new, case.deadline, wrong_date)
		texts.append(text)
		if not is_correct:
			result = PARTLY_CORRECT

	if texts:
		if unmatched:
			result = PARTLY_CORRECT
			texts.append(_("No earlier timesheet was found for {0}.").format(_list_entries(unmatched)))
		return result, " ".join(texts)

	if wrong_date:
		if first := next((e for e in case.live_entries if e.created_on <= case.deadline), None):
			return CANNOT_VERIFY, _(
				"{0} was saved on {1}, before the deadline. ERP cannot show whether its date was changed later."
			).format(first.name, _time(first.created_on))
		for new in case.live_entries:
			for old in case.records.entries:
				if old.is_live and old.date != new.date and old.created_on < new.created_on:
					changes, _tasks_added = compare_rows(old.rows, new.rows)
					if not changes:
						return CANNOT_VERIFY, _(
							"{0} dated {1} has the same entries, but it was not cancelled, so ERP cannot show which date is right."
						).format(old.name, _day(old.date))

	first = case.live_entries[0]
	return NOT_CORRECT, _(
		"No cancelled or deleted timesheet has these entries. {0} was first saved on {1}, {2} the deadline."
	).format(
		first.name,
		_time(first.created_on),
		_("before") if first.created_on <= case.deadline else _("after"),
	)


def _find_replaced(
	new: DayEntry, records: AppealRecords, deadline: datetime, wrong_date: bool
) -> DayEntry | None:
	"""The cancelled or deleted entry that `new` most likely replaced, or None."""
	best, best_score = None, None
	for old in records.entries:
		if old.is_live or old.created_on >= new.created_on or not _is_replaced_by(old, new, records):
			continue
		same_date = old.date == new.date
		changes, _tasks_added = compare_rows(old.rows, new.rows)
		on_time = old.is_on_time(deadline)
		score = (
			on_time and not changes and not (wrong_date and same_date),
			count_matching_rows(old.rows, new.rows),
			on_time,
			same_date != wrong_date,
		)
		if best_score is None or score > best_score:
			best, best_score = old, score
	return best


def _is_replaced_by(old: DayEntry, new: DayEntry, records: AppealRecords) -> bool:
	same_date = old.date == new.date
	if not same_date and records.has_entry(old.name, new.date):
		return False
	if old.name in records.get_amended_names(new.timesheet):
		return True
	if any(
		entry.is_live and old.name in records.get_amended_names(entry.timesheet) for entry in records.entries
	):
		# It became another timesheet.
		return False
	if same_date or _has_same_rows(old, new):
		return True

	# Different entries under another date: only when the old one was closed as the new one was made, and
	# no other timesheet took its place.
	return abs(old.closed_on - new.created_on) <= timedelta(days=1) and not any(
		entry.is_live
		and entry.created_on > old.created_on
		and (entry.date == old.date or _has_same_rows(old, entry))
		for entry in records.entries
	)


def _has_same_rows(old: DayEntry, new: DayEntry) -> bool:
	"""Whether most rows are the same. One common line, such as a daily call, is not enough."""
	return count_matching_rows(old.rows, new.rows) * 2 > max(len(old.rows), len(new.rows))


def _describe_replacement(
	old: DayEntry, new: DayEntry, deadline: datetime, wrong_date: bool
) -> tuple[bool, str]:
	is_correct = old.is_on_time(deadline)
	if is_correct:
		submitted = _("submitted on {0}, before the deadline").format(_time(old.submitted_on))
	elif old.submitted_on:
		submitted = _("submitted on {0}, after the deadline").format(_time(old.submitted_on))
	elif cint(old.timesheet.docstatus) == 0:
		submitted = _("never submitted")
	else:
		submitted = _("saved on {0}, but ERP did not record when it was submitted").format(
			_time(old.created_on)
		)

	texts = [
		_("{0} was dated {1} and {2}.").format(old.name, _day(old.date), submitted),
		_("It was {0} and entered again as {1} dated {2}.").format(
			_("deleted") if old.timesheet.deleted_on else _("cancelled"), new.name, _day(new.date)
		),
	]
	if wrong_date and old.date == new.date:
		is_correct = False
		texts.append(_("Both have the same date, so the date was not what changed."))

	changes, tasks_added = compare_rows(old.rows, new.rows)
	if changes:
		is_correct = False
		texts.append(
			_("The timesheet was also updated, not only entered again: {0}.").format(_shorten_list(changes))
		)
	elif old.date != new.date:
		texts.append(_("Only the date changed."))
	else:
		texts.append(_("Its hours, times and descriptions did not change."))
	if tasks_added:
		texts.append(_("A missing task was added to {0} entries.").format(tasks_added))
	return is_correct, " ".join(texts)


def check_draft(case: DayCase) -> tuple[str, str]:
	saved = [entry for entry in case.entries if entry.created_on <= case.deadline]
	if not saved:
		if not case.entries:
			return NOT_CORRECT, _("No timesheet exists for {0}, not even a draft.").format(_day(case.date))
		first = case.entries[0]
		return NOT_CORRECT, _(
			"Nothing was saved in ERP for {0} before the deadline. {1} was first saved on {2}."
		).format(_day(case.date), first.name, _time(first.created_on))

	drafts = [entry for entry in saved if not entry.is_on_time(case.deadline)]
	if not drafts:
		return PARTLY_CORRECT, _("{0} was saved and submitted before the deadline, then {1}.").format(
			saved[0].name, _("deleted") if saved[0].timesheet.deleted_on else _("cancelled")
		)

	draft = next((entry for entry in drafts if entry.is_live), drafts[0])
	if draft.submitted_on:
		status = _("submitted on {0}, after it").format(_time(draft.submitted_on))
	elif cint(draft.timesheet.docstatus) == 0:
		status = _("deleted without being submitted") if draft.timesheet.deleted_on else _("never submitted")
	else:
		status = _("cancelled later. ERP did not record when it was submitted")
	texts = [
		_("{0} was saved on {1}, before the deadline, and {2}.").format(
			draft.name, _time(draft.created_on), status
		)
	]

	result = CORRECT
	later = [entry for entry in case.live_entries if entry.created_on > case.deadline]
	if later:
		result = PARTLY_CORRECT
		texts.append(_("More work was first saved after the deadline: {0}.").format(_list_entries(later)))

	log = case.records.get_change_log(draft.name)
	if not log:
		texts.append(
			_(
				"ERP has no change log for this timesheet, so it cannot show whether entries were added or edited later."
			)
		)
	elif changes := describe_logged_changes(log, case.deadline):
		result = PARTLY_CORRECT
		texts.append(_("Entries were changed after the deadline: {0}.").format(_shorten_list(changes)))
	else:
		texts.append(_("Its entries were not changed after the deadline."))
	return result, " ".join(texts)


def check_audit_error(case: DayCase) -> tuple[str, str]:
	today = case.rechecked
	if not today:
		return CANNOT_VERIFY, _(
			"No Holiday List is assigned to this employee, so the day cannot be checked again."
		)
	if _is_charged(today):
		return NOT_CORRECT, _("Checked again with today's records, the day is still late: {0}").format(
			describe_missed_day(today)
		)

	text = _("Checked again with today's records, the day should not be charged: {0}.").format(
		_why_not_charged(today)
	)
	if today.deadline and today.deadline != case.audit_deadline:
		text += " " + _("The audit used {0} as the deadline.").format(_time(case.audit_deadline))
	if today.day_type == DAY_LEAVE and (late := _describe_late_leave(case, case.leave)):
		return PARTLY_CORRECT, f"{text} {late}"
	return CORRECT, text


def check_erp_down(case: DayCase) -> tuple[str, str]:
	return CANNOT_VERIFY, _("ERP keeps no record of its own outages.") + " " + _describe_activity(case)


def check_tool_failed(case: DayCase) -> tuple[str, str]:
	text = _("ERP has no record of failures in Jarvis or other tools.")
	return CANNOT_VERIFY, text + " " + _describe_activity(case)


def check_no_record(case: DayCase) -> tuple[str, str]:
	return CANNOT_VERIFY, _("ERP has no record that can confirm or rule out this reason.")


# What a reason type can be checked against. The keys are the options of Check Against.
CHECKS = {
	"Leave": check_leave,
	"Unwell": check_unwell,
	"Holiday Work": check_holiday_work,
	"Wrong Date": check_wrong_date,
	"Corrected Timesheet": check_corrected,
	"Draft Timesheet": check_draft,
	"Audit Error": check_audit_error,
	"ERP Down": check_erp_down,
	"Tool Failed": check_tool_failed,
	"No Record": check_no_record,
}


# --- Facts shown whatever the reason


def describe_timeline(case: DayCase) -> str:
	texts = [_("Due {0}.").format(_time(case.deadline))]
	if not case.entries:
		return " ".join([*texts, _("No timesheet was saved for this day.")])

	first = case.entries[0]
	texts.append(_("First saved {0} ({1}).").format(_time(first.created_on), first.name))
	stamps = [
		get_datetime(row.get(SUBMITTED_ON_FIELD) or entry.timesheet.modified)
		for entry in case.live_entries
		if cint(entry.timesheet.docstatus) == 1
		for row in entry.rows
	]
	if not stamps:
		texts.append(_("Not submitted now."))
	elif min(stamps) <= case.deadline:
		texts.append(_("Submitted {0}, on time.").format(_time(min(stamps))))
	else:
		texts.append(
			_("Submitted {0}, {1} late.").format(_time(min(stamps)), _duration(min(stamps) - case.deadline))
		)
	return " ".join(texts)


def find_other_facts(case: DayCase, check: str | None, text: str) -> list[str]:
	"""What the panel should know besides the reason. Timesheets already named in `text` are left out."""
	facts = []
	if case.rechecked and check != "Audit Error" and not _is_charged(case.rechecked):
		facts.append(
			_("With today's records this day would not be charged: {0}.").format(
				_why_not_charged(case.rechecked)
			)
		)

	for entry in case.entries:
		if entry.name in text:
			continue
		if not entry.is_live and entry.is_on_time(case.deadline):
			facts.append(
				_("{0} for this day was submitted on time on {1} and {2} later.").format(
					entry.name,
					_time(entry.submitted_on),
					_("deleted") if entry.timesheet.deleted_on else _("cancelled"),
				)
			)
		elif entry.created_on <= case.deadline and not entry.is_on_time(case.deadline):
			facts.append(
				_("{0} was already saved on {1}, before the deadline.").format(
					entry.name, _time(entry.created_on)
				)
			)

	leave = case.leave
	if (
		check != "Leave"
		and case.live_entries
		and leave
		and is_approved(leave)
		and not is_half_day(leave, case.date)
	):
		facts.append(
			_("Approved leave {0} covers this day, but a timesheet exists: {1}.").format(
				leave.name, _list_entries(case.live_entries)
			)
		)
	return facts


def check_references(records: AppealRecords, text: str) -> list[str]:
	"""Timesheets and leave applications named in the appeal that are not the employee's own."""
	names = sorted(set(REFERENCE.findall(text)))
	deleted = {entry.name for entry in records.entries if entry.timesheet.deleted_on}
	problems = []
	for prefix, doctype in (("TS-", "Timesheet"), ("HR-LAP-", "Leave Application")):
		named = [name for name in names if name.startswith(prefix)]
		if not named:
			continue
		owners = dict(
			frappe.get_all(
				doctype, filters={"name": ["in", named]}, fields=["name", "employee"], as_list=True
			)
		)
		for name in named:
			if name in deleted:
				problems.append(_("{0}, named in the appeal, was deleted.").format(name))
			elif name not in owners:
				problems.append(_("{0}, named in the appeal, does not exist in ERP.").format(name))
			elif owners[name] != records.employee:
				problems.append(_("{0}, named in the appeal, belongs to another employee.").format(name))
	return problems


def describe_earlier_appeals(appeal, reason_types: set[str]) -> list[str]:
	"""The employee's earlier decided appeals with the panel's warning or reason."""
	filters = {"employee": appeal.employee, "docstatus": 1, "name": ["!=", appeal.name]}
	if appeal.creation:
		filters["creation"] = ["<", appeal.creation]
	earlier = frappe.get_all(
		APPEAL_DOCTYPE,
		filters=filters,
		fields=["name", "week_start", "decision", "decision_remarks"],
		order_by="creation desc",
	)
	if not earlier:
		return []

	names = [row.name for row in earlier]
	types: dict[str, set] = {}
	for row in frappe.get_all(
		APPEAL_DAY_DOCTYPE,
		filters={"parenttype": APPEAL_DOCTYPE, "parent": ["in", names]},
		fields=["parent", "reason_type"],
	):
		types.setdefault(row.parent, set()).add(row.reason_type)
	remarks: dict[str, list] = {}
	for row in frappe.get_all(
		"Timesheet Appeal Vote",
		filters={"parenttype": APPEAL_DOCTYPE, "parent": ["in", names]},
		fields=["parent", "remarks"],
		order_by="parent, idx",
	):
		remarks.setdefault(row.parent, []).append(row.remarks or "")

	lines = []
	for row in earlier:
		line = _("Earlier appeal {0} (week of {1}): {2}").format(
			row.name, _day(row.week_start), _(row.decision)
		)
		if same := sorted(reason_types & types.get(row.name, set())):
			line += _(", for the same reason ({0})").format(", ".join(same))
		line += "."
		texts = [
			text
			for text in map(_squash_lines, [row.decision_remarks, *remarks.get(row.name, [])])
			if text.rstrip(".").lower() != (row.decision or "").lower()
		]
		if warning := " ".join(find_warnings("\n".join(texts))):
			line += " " + _("The panel warned: “{0}”").format(warning)
		elif reason := _squash(next(filter(None, texts), "")):
			line += " " + _("The panel wrote: “{0}”").format(_shorten(reason, MAX_QUOTE))
		lines.append(line)
	return lines


def find_warnings(text: str) -> list[str]:
	"""Sentences that limit the decision to this once or warn about the next time, without repeats."""
	sentences = (_squash(part) for part in re.split(r"(?<=[.!?])\s+|\n+", text))
	return list(dict.fromkeys(part for part in sentences if WARNING.search(part)))


# --- Comparing entries


def _line(row) -> dict:
	"""A row without its date, in the form it is compared and shown."""
	start = get_datetime(row.from_time)
	end = get_datetime(row.to_time) if row.to_time else None
	return frappe._dict(
		description=_squash(row.description),
		hours=flt(row.hours, 2),
		time=f"{start:%H:%M}-{end:%H:%M}" if end else f"{start:%H:%M}",
		project=row.project or "",
		activity_type=row.activity_type or "",
		task=row.task or "",
		is_billable=cint(row.is_billable),
	)


def _pair_lines(old: list[dict], new: list[dict], keys) -> list[tuple[dict, dict]]:
	"""Takes the lines that match on a key out of `old` and `new`, trying the keys in order."""
	pairs = []
	for key in keys:
		for line in list(old):
			match = next((other for other in new if key(line) and key(other) == key(line)), None)
			if match:
				pairs.append((line, match))
				old.remove(line)
				new.remove(match)
	return pairs


def _same_except_task(line: dict) -> tuple:
	return tuple(value for field, value in line.items() if field != "task")


def _same_description(line: dict) -> str:
	return line.description.lower()


def count_matching_rows(old_rows: list, new_rows: list) -> int:
	return len(
		_pair_lines(
			[_line(row) for row in old_rows],
			[_line(row) for row in new_rows],
			(_same_except_task, _same_description),
		)
	)


def compare_rows(old_rows: list, new_rows: list) -> tuple[list[str], int]:
	"""What changed between two versions of a day's entries besides the date, and how many missing
	tasks were filled in. Filling in a missing task is the correction the contract asks for, so it is
	not counted as a change."""
	old, new = [_line(row) for row in old_rows], [_line(row) for row in new_rows]
	pairs = _pair_lines(old, new, (_same_except_task, _same_description, lambda line: line.time))
	common = min(len(old), len(new))
	pairs += zip(old[:common], new[:common], strict=True)

	labels = {
		"description": _("description"),
		"hours": _("hours"),
		"time": _("time"),
		"project": _("project"),
		"activity_type": _("activity"),
		"task": _("task"),
		"is_billable": _("billable"),
	}
	changes, tasks_added = [], 0
	for before, after in pairs:
		parts = []
		for field, label in labels.items():
			if before[field] == after[field]:
				continue
			if field == "task" and not before.task:
				tasks_added += 1
				continue
			parts.append(f"{label} {_value(before[field])} → {_value(after[field])}")
		if parts:
			entry = "" if before.description != after.description else f"{_value(before.description)}: "
			changes.append(entry + ", ".join(parts))
	changes += [_("removed {0}").format(_describe_line(line)) for line in old[common:]]
	changes += [_("added {0}").format(_describe_line(line)) for line in new[common:]]
	return changes, tasks_added


def describe_logged_changes(log: list[tuple[datetime, dict]], after: datetime) -> list[str]:
	"""Changes to the entries recorded after `after`. Filling in a missing task is left out."""
	changes = []
	for changed_on, data in log:
		if changed_on <= after:
			continue
		for key, label in (("added", _("added {0}")), ("removed", _("removed {0}"))):
			for table, row in data.get(key) or []:
				if table == "time_logs":
					changes.append(label.format(_describe_line(_line(frappe._dict(row)))))
		for table, _index, _name, fields in data.get("row_changed") or []:
			if table != "time_logs":
				continue
			changes += [
				f"{field.replace('_', ' ')} {_value(before)} → {_value(now)}"
				for field, before, now in fields
				if field in ROW_KEY_FIELDS and not (field == "task" and not before)
			]
	return changes


# --- Wording


def _is_charged(day: dict) -> bool:
	return bool(cint(day.is_working_day)) and not cint(day.compliant)


def _why_not_charged(day: dict) -> str:
	if day.day_type == DAY_LEAVE:
		return _("approved leave covers it")
	if day.day_type == DAY_HOLIDAY:
		return _("it is a holiday without a timesheet")
	if day.first_submission:
		return _("it was due {0} and submitted {1}").format(_time(day.deadline), _time(day.first_submission))
	return _(day.day_type)


def _describe_late_leave(case: DayCase, leave: dict) -> str:
	applied_on = case.get_applied_on(leave)
	if applied_on <= case.deadline:
		return ""
	return _("The leave was applied on {0}, after the deadline of {1}.").format(
		_time(applied_on), _time(case.deadline)
	)


def _describe_activity(case: DayCase) -> str:
	"""Signs that ERP was in use: other people's timesheets (a count only) and the employee's own."""
	start = case.deadline - timedelta(hours=ACTIVITY_HOURS)
	text = _("Other employees saved {0} timesheets in the last {1} hours before the deadline.").format(
		case.records.count_saved_by_others(start, case.deadline), ACTIVITY_HOURS
	)
	day_start = datetime.combine(case.date, datetime.min.time())
	own = {
		entry.name: entry.created_on
		for entry in case.records.entries
		if day_start <= entry.created_on <= case.deadline
	}
	if own:
		text += " " + _("This employee saved {0} before the deadline.").format(
			", ".join(f"{name} ({_time(created_on)})" for name, created_on in own.items())
		)
	return text


def _mentions_illness(leave: dict) -> bool:
	"""Whether the leave was for the employee's own illness. The leave type counts only without a reason."""
	reason = _squash(leave.description) or leave.leave_type or ""
	return bool(ILLNESS.search(reason)) and not RELATIVE.search(reason)


def _leave_reason(leave: dict) -> str:
	reason = _squash(leave.description)
	return ": ".join(part for part in (_(leave.leave_type or ""), _value(reason) if reason else "") if part)


def _leave_day(leave: dict, day: date) -> str:
	return _("{0} (half day)").format(_day(day)) if is_half_day(leave, day) else _day(day)


def _list_entries(entries: list[DayEntry]) -> str:
	return ", ".join(_("{0} with {1} h").format(entry.name, f"{entry.hours:g}") for entry in entries)


def _describe_line(line: dict) -> str:
	return f"{_value(line.description or line.project or line.activity_type)} ({line.hours:g} h)"


def _shorten_list(items: list[str]) -> str:
	shown = "; ".join(items[:MAX_CHANGES_SHOWN])
	if len(items) > MAX_CHANGES_SHOWN:
		shown += "; " + _("and {0} more").format(len(items) - MAX_CHANGES_SHOWN)
	return shown


def _value(value) -> str:
	if isinstance(value, int) and not isinstance(value, bool):
		return _("Yes") if value else _("No")
	if isinstance(value, float):
		return f"{value:g}"
	return f"“{_shorten(_squash(value), 80)}”" if value else _("empty")


def _shorten(text: str, length: int) -> str:
	return text if len(text) <= length else text[: length - 1].rstrip() + "…"


def _squash(text) -> str:
	return " ".join(strip_html(str(text or "")).split())


def _squash_lines(text) -> str:
	return "\n".join(filter(None, map(_squash, str(text or "").splitlines())))


def _day(value) -> str:
	return formatdate(value, "d MMM yyyy")


def _time(value) -> str:
	return format_datetime(value, "d MMM yyyy HH:mm")


def _duration(delta: timedelta) -> str:
	minutes = round(delta.total_seconds() / 60)
	days, hours, minutes = minutes // 1440, minutes % 1440 // 60, minutes % 60
	if days:
		return _("{0} d {1} h").format(days, hours)
	if hours:
		return _("{0} h {1} min").format(hours, minutes)
	return _("{0} min").format(minutes)
