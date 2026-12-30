"""Reads why each day was late from what the employee wrote, without the employee picking a type.

For each day, in this order:
1. words that state a reason outright;
2. words that hint at a reason ERP can check, if ERP confirms it;
3. words for a reason ERP has no record of, or for a type somebody added;
4. "Other reason", when the text says something else;
5. no type, when it gives no reason ("please waive this").

Only a reason stated outright, or a type picked by hand, can turn out Not Correct (see `check_day`). The
employee can change or clear the result.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

import frappe
from frappe.utils import cint, getdate, strip_html
from rapidfuzz.distance import OSA

from aerele_timesheet_social_contract.appeal_check import (
	CORRECT,
	OTHER_REASON,
	PARTLY_CORRECT,
	REASON_DOCTYPE,
	AppealRecords,
	try_check,
)
from aerele_timesheet_social_contract.compliance import DAY_WORKED_ON_HOLIDAY
from aerele_timesheet_social_contract.reason_words import (
	CAUSE,
	CLEAR,
	FILLER,
	HINTS,
	HOLIDAY_WORK,
	NAME_ENDS,
	NO_RECORD,
	ORDINARY,
	REASON_TYPES,
	UNPROVABLE,
	VAGUE,
	VOCABULARY,
)

# The checks that can prove a reason wrong.
PROVABLE = {"Leave", "Holiday Work", "Wrong Date", "Corrected Timesheet", "Draft Timesheet", "Audit Error"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
MAX_NAME_WORDS = 3
LINK_OR_EMAIL = re.compile(r"https?://\S+|(?<!\S)\S{1,100}@\S+")
# Far more than anybody writes. Keeps a pasted log or a very long word from slowing down the save.
MAX_TEXT = 10_000
# Stands for a late day named in the text.
DAY_MARK = re.compile(r"@(\d+)@")


@dataclass
class Reading:
	"""What the text says about one day. `clear` and `hinted` give each type with its check."""

	clear: dict[str, str] = field(default_factory=dict)
	hinted: dict[str, str] = field(default_factory=dict)
	other: str | None = None

	def choose(self, get_result: Callable[[str], str]) -> str | None:
		"""The day's reason type. `get_result` gives the result of a check on ERP's records."""
		if self.clear:
			return next(iter(self.clear))
		results = {name: get_result(check) for name, check in self.hinted.items()}
		for wanted in (CORRECT, PARTLY_CORRECT):
			for name, result in results.items():
				if result == wanted:
					return name
		return self.other


def read_appeal(appeal) -> dict[date, Reading]:
	"""What the appeal says about each late day. A reason that names some of the days does not dispute the
	others, so those have no reading unless they have their own explanation."""
	types = ReasonTypes(
		frappe.get_all(
			REASON_DOCTYPE, fields=["name", "check_against", "disabled", "words"], order_by="creation"
		)
	)
	reason = _plain(appeal.reason)
	parts = split_by_day(reason, [getdate(day.date) for day in appeal.missed_days], types.gives_reason)
	readings = {}
	for day in appeal.missed_days:
		explanation, part = _plain(day.explanation), parts.get(getdate(day.date))
		if explanation or part:
			readings[getdate(day.date)] = types.read(explanation, part or DayText(), reason, day.day_type)
	return readings


def identify_reason_types(records: AppealRecords, readings: dict[date, Reading], days) -> list[str]:
	"""Sets the reason type of each of `days`; returns the types that had to be added."""
	added = []
	for day in days:
		reading = readings.get(getdate(day.date))
		if not reading:
			continue
		name = reading.choose(lambda check, day=day: try_check(records, day, check))
		if name and not frappe.db.exists(REASON_DOCTYPE, name):
			name = add_reason_type(name)
			added.append(name)
		if name:
			day.reason_type = name
			day.type_identified = 1
	return added


def add_reason_type(name: str) -> str:
	# Without the user's permissions: an employee may add a type, but not set its check.
	check = REASON_TYPES.get(name) or (NO_RECORD if name in dict(UNPROVABLE) else None)
	doc = frappe.get_doc({"doctype": REASON_DOCTYPE, "reason_type": name, "check_against": check})
	return doc.insert(ignore_permissions=True, ignore_if_duplicate=True).name


class ReasonTypes:
	"""The reason types with the words that identify them. A disabled type is never used."""

	def __init__(self, rows: list[dict]):
		self.enabled = {row.name: row.check_against for row in rows if not cint(row.disabled)}
		self.disabled = {row.name.lower() for row in rows if cint(row.disabled)}
		# The words the panel entered, then the name of a type somebody added. Longer phrases first.
		phrases = [
			(phrase, row.name)
			for row in rows
			if row.name in self.enabled
			for phrase in [
				*re.split(r"[,\n]", (row.words or "").lower()),
				*([] if row.name in REASON_TYPES else [" ".join(_key_words(row.name))]),
			]
			if phrase.strip()
		]
		self.phrases = sorted(phrases, key=lambda item: -len(item[0].split()))
		self.vocabulary = VOCABULARY | {
			word for phrase, _name in phrases for word in phrase.split() if len(word) >= 5
		}

	def read(self, explanation: str, part: "DayText", reason: str, day_type: str | None = None) -> Reading:
		"""The day's own explanation comes first, then its part of the overall reason."""
		clear = self._match(CLEAR, explanation)
		if day_type == DAY_WORKED_ON_HOLIDAY:
			clear.setdefault(*self._current(HOLIDAY_WORK))
		clear |= {name: check for name, check in self._match(CLEAR, part.own).items() if name not in clear}
		reading = Reading(clear={name: check for name, check in clear.items() if self._is_usable(name)})

		texts = [self._fix_typos(text) for text in (explanation, part.own, part.nearby) if text]
		for text in texts:
			reading.hinted |= {
				name: check for name, check in self._get_hints(text).items() if name not in reading.clear
			}
		# With several days in one text, a sentence that does not name the day may be about another one.
		for name, check in self._match(CLEAR, part.nearby).items():
			if check in PROVABLE and name not in reading.clear:
				reading.hinted[name] = check
		reading.other = next(filter(None, map(self._get_unprovable, texts)), None)
		if reading.clear or reading.other:
			return reading
		if reading.hinted or any(len(_key_words(text)) > 1 for text in texts):
			reading.other = OTHER_REASON if self._is_usable(OTHER_REASON) else None
		elif part.is_split:
			# Nothing for this day in particular: the reason given for the others, if there is only one.
			whole = self.read("", DayText(own=reason), reason)
			if len(whole.clear) == 1 and not whole.hinted:
				name, check = next(iter(whole.clear.items()))
				(reading.hinted if check in PROVABLE else reading.clear)[name] = check
		return reading

	def gives_reason(self, text: str) -> bool:
		return any(self._match(wording, text) for wording in (CLEAR, HINTS, UNPROVABLE))

	def _match(self, wording, text: str) -> dict[str, str]:
		"""The standard types whose words are in the text, under the name they have now."""
		found = {}
		for name, pattern in wording:
			if text and name.lower() not in self.disabled and re.search(pattern, text, re.I | re.S):
				found.setdefault(*self._current(name))
		return found

	def _current(self, name: str) -> tuple[str, str]:
		"""The standard type, or the one the panel has renamed it to."""
		check = REASON_TYPES.get(name, NO_RECORD)
		if name not in self.enabled and check != NO_RECORD:
			name = next((other for other, against in self.enabled.items() if against == check), name)
		return name, self.enabled.get(name) or check

	def _is_usable(self, name: str) -> bool:
		return name.lower() not in self.disabled

	def _get_hints(self, text: str) -> dict[str, str]:
		hints = {
			name: self.enabled[name] for name in self._match_phrases(text) if self.enabled[name] in PROVABLE
		}
		return hints | self._match(HINTS, text)

	def _get_unprovable(self, text: str) -> str | None:
		"""A type ERP has no record for, or the name of one to add."""
		for name in self._match_phrases(text):
			if self.enabled[name] not in PROVABLE:
				return name
		found = self._match(UNPROVABLE, text) | self._match(CLEAR, text)
		if name := next((name for name, check in found.items() if check not in PROVABLE), None):
			return name
		name = name_cause(text)
		return name if name and self._is_usable(name) else None

	def _match_phrases(self, text: str) -> list[str]:
		words = set(_words(text))
		return [name for phrase, name in self.phrases if set(_words(phrase)) <= words]

	def _fix_typos(self, text: str) -> str:
		return re.sub(r"[a-z]{5,}", lambda match: self._fix_word(match[0]), text.lower())

	def _fix_word(self, word: str) -> str:
		if word in self.vocabulary or word in ORDINARY:
			return word
		allowed = 2 if len(word) >= 9 else 1
		near = [
			known
			for known in self.vocabulary
			if known[0] == word[0]
			and word != known + "s"
			and OSA.distance(known, word, score_cutoff=allowed) <= allowed
		]
		return near[0] if len(near) == 1 else word


def name_cause(text: str) -> str | None:
	"""A short name for a new type from "because of ..." or "due to ...", or None."""
	for match in CAUSE.finditer(LINK_OR_EMAIL.sub(" ", text.lower())):
		words = NAME_ENDS.split(match[1])[0].split()[:MAX_NAME_WORDS]
		if _key_words(" ".join(words)) - VAGUE:
			return " ".join(words).capitalize()
	return None


# --- Days


@dataclass
class DayText:
	"""The part of a text that is about one day: sentences that name it, and those that follow them or come
	before any day is named."""

	own: str = ""
	nearby: str = ""
	is_split: bool = False


def split_by_day(text: str, days: list[date], gives_reason: Callable[[str], bool]) -> dict[date, DayText]:
	"""The text for each day it is about. It is about every day unless it names some of them."""
	days = sorted(set(days))
	named = [day for day in days if names_day(text, day)]
	if len(named) < 2:
		return {day: DayText(own=text) for day in named or days} if text else {}

	for number, day in enumerate(named):
		for pattern in _day_patterns(day):
			text = re.sub(pattern, f" @{number}@ ", text, flags=re.IGNORECASE)
	own: dict[int, list] = {number: [] for number in range(len(named))}
	nearby: dict[int, list] = {number: [] for number in range(len(named))}
	current: list[int] = []
	for clause in _split_clauses(text, gives_reason):
		if mentioned := sorted({int(number) for number in DAY_MARK.findall(clause)}):
			current = mentioned
		for number in current or own:
			(own if mentioned else nearby)[number].append(DAY_MARK.sub(" ", clause))
	return {
		day: DayText(". ".join(own[number]), ". ".join(nearby[number]), is_split=True)
		for number, day in enumerate(named)
	}


def _split_clauses(text: str, gives_reason: Callable[[str], bool]) -> list[str]:
	"""Sentences and their parts. A part with nothing but a day in it belongs to the next one, so that
	"12 and 13 Nov, I was on leave" stays together."""
	clauses: list[str] = []
	for sentence in re.split(r"[;,\n!?]+|\.(?=\s|$)", text):
		# "On leave on the 12th and power cut on the 13th" are two parts, but "cancelled the 12th and the
		# 13th to add a task" is one.
		pieces = [""]
		for piece in re.split(r"(\band\b|&)", sentence, flags=re.IGNORECASE):
			if DAY_MARK.search(piece) and DAY_MARK.search(pieces[-1]) and gives_reason(piece):
				pieces.append(piece)
			else:
				pieces[-1] += piece
		clauses += filter(str.strip, pieces)

	joined: list[str] = []
	for clause in clauses:
		if joined and DAY_MARK.search(joined[-1]) and not _key_words(DAY_MARK.sub(" ", joined[-1])):
			joined[-1] += ", " + clause
		else:
			joined.append(clause)
	return joined


def names_day(text: str, day: date) -> bool:
	"""Whether the text names this day: 13-11-2026, 2026-11-13, Nov 13, 13 November, 13th or Friday."""
	return any(re.search(pattern, text, re.IGNORECASE) for pattern in _day_patterns(day))


def _day_patterns(day: date) -> tuple[str, ...]:
	# The full stop after "13 Nov." may end the sentence, so it is left alone.
	month = MONTHS[day.month - 1] + "[a-z]*"
	return (
		rf"\b{day:%Y-%m-%d}\b",
		rf"\b0?{day.day}[-/.]0?{day.month}([-/.](20)?{day:%y})?\b",
		rf"\b{month}\.? 0?{day.day}(st|nd|rd|th)?\b",
		rf"\b0?{day.day}(st|nd|rd|th)?( of)? {month}(?!\w)",
		# "12 and 13 Nov"
		rf"\b0?{day.day}(?= ?(,|&|and|to|-) ?\d{{1,2}}(st|nd|rd|th)?( of)? {month})",
		rf"\b{day.day}(st|nd|rd|th)\b",
		rf"\b{day:%A}s?\b",
	)


# --- Words


def _plain(text) -> str:
	# A line break ends a sentence, so it is kept.
	lines = (
		strip_html(re.sub(r"</(p|div|li)>|<br\s*/?>", "\n", text or "")).replace("\u2019", "'").splitlines()
	)
	return "\n".join(" ".join(line.split()) for line in lines if line.strip())[:MAX_TEXT]


def _words(text: str) -> list[str]:
	return re.findall(r"[^\W\d_]+", text.lower())


def _key_words(text: str) -> set[str]:
	return {word for word in _words(LINK_OR_EMAIL.sub(" ", text)) if len(word) > 2 and word not in FILLER}
