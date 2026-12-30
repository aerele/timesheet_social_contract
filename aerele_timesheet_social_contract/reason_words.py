"""The words employees use for each reason: English, and Tamil written in English letters.

CLEAR states a reason outright. HINTS only suggest one that ERP can check, so they count only when ERP
confirms them. UNPROVABLE are reasons ERP has no record of; a type in it that does not exist yet is added
when it is first used. In each list the more specific reasons come first.
"""

import re

from aerele_timesheet_social_contract.appeal_check import ILLNESS, OTHER_REASON, RELATIVE

HOLIDAY_WORK = "Worked on a holiday or weekend"
NO_RECORD = "No Record"

# The standard types and what each is checked against.
REASON_TYPES = {
	"On leave": "Leave",
	"Unwell or fever": "Unwell",
	HOLIDAY_WORK: "Holiday Work",
	"Wrong date on the timesheet": "Wrong Date",
	"Cancelled and corrected the timesheet": "Corrected Timesheet",
	"Saved but not submitted": "Draft Timesheet",
	"Audit or deadline is wrong": "Audit Error",
	"ERP was down": "ERP Down",
	"Jarvis or another tool failed": "Tool Failed",
	"Family emergency": NO_RECORD,
	"Power cut": NO_RECORD,
	"Internet problem": NO_RECORD,
	"Laptop or computer problem": NO_RECORD,
	"Family event or travel": NO_RECORD,
	"Busy with other work": NO_RECORD,
	"Forgot or misunderstood the rule": NO_RECORD,
	OTHER_REASON: NO_RECORD,
}

_FAILED = (
	r"(fail\w*|down|error|not working|unavailable|stopped|crash\w*|broke\w*|dead|issues?|problems?|slow|out)"
)

_KIN = (
	r"\b(wife|husband|spouse|mother|father|mom|dad|mum|son|daughter|kid|child|baby|brother|sister|uncle|aunt\w*|cousin"
	r"|grand\w+|parents?|in-?laws?|relatives?|friend|amma\w*|appa\w*|paati|thatha|akka|anna|thambi|thangachi)\b"
)

CLEAR = (
	(
		"Audit or deadline is wrong",
		r"\baudit\b.{0,40}\bdeadline|deadline.{0,20}\b(wrong|incorrect)|wrong deadline",
	),
	(
		"Wrong date on the timesheet",
		r"\bdate (is|was) (wrong|incorrect|entered (wrongly|incorrectly))|(wrong|incorrect) date|date mismatch",
	),
	("Cancelled and corrected the timesheet", r"\bcancel(led|ed)? (my|the|that|those|these) timesheets?"),
	(
		"Family emergency",
		rf"{RELATIVE.pattern}.{{0,40}}{ILLNESS.pattern}|{ILLNESS.pattern}.{{0,25}}{RELATIVE.pattern}"
		rf"|{_KIN}.{{0,40}}{ILLNESS.pattern}|\b(passed away|funeral|death|demise|bereavement|family emergency)\b",
	),
	("Unwell or fever", ILLNESS.pattern),
	(
		"On leave",
		# Not "I had to leave for home" or "I was not on leave".
		r"(?<!not )\b(on|took|taken|take|applied( for)?|raised( a)?|half[- ]day|full[- ]day|casual|paid|approved)"
		r" leave\b|(?<!to )(?<!\bi )\bleave (on|application)\b",
	),
	("Jarvis or another tool failed", rf"\bjarvis\b.{{0,60}}\b{_FAILED}\b|\b{_FAILED}\b.{{0,40}}\bjarvis\b"),
	(
		"ERP was down",
		r"\b(erp|site|server|insider|system)\b.{0,30}\b(down|not (working|loading|opening|responding)|unavailable)\b",
	),
	(
		"Saved but not submitted",
		# "Forgot to submit" alone does not say that anything was saved.
		r"\bdraft\b|\b(created|saved|filled|entered|completed)\b.{0,120}\bforgot to submit"
		r"|clicked (on )?(the )?submit|completed the timesheet",
	),
	(
		"Power cut",
		r"\b(power|electricity|current) (cut|failure|outage|shutdown|issue|problem)\b|\bno power\b",
	),
	(
		"Internet problem",
		rf"\b(internet|wi-?fi|network|broadband)\b.{{0,30}}\b{_FAILED}\b|\bno (internet|network|wi-?fi)\b",
	),
	("Laptop or computer problem", rf"\b(laptop|computer|pc)\b.{{0,30}}\b{_FAILED}\b"),
	("Family event or travel", r"\b(famil\w+|marriage|wedding|birthday|travel\w*)\b"),
	(
		"Busy with other work",
		r"\b(busy|workload|go-?live|production issue|urgent (work|task|issue)|client (call|meeting|visit))\b",
	),
	("Forgot or misunderstood the rule", r"\b(forgot|forgotten|misunder\w+|not aware|oversight)\b"),
)

HINTS = (
	(
		"On leave",
		r"\bleaves?\b|\bcomp(ensatory)?[- ]?off\b|\bpermission\b|\bhalf[- ]?day\b|\b(day|week)[- ]?off\b"
		r"|\b(lop|vacation|paternity|maternity)\b",
	),
	(
		HOLIDAY_WORK,
		r"\b(saturday|sunday|weekend|holiday|week ?off|deepavali|diwali|pongal|christmas|ayudha|sani|nyayiru)s?\b",
	),
	(
		"Wrong date on the timesheet",
		r"\b(date|calendar|thethi)\b|\b(wrong|different|another|previous|next) (day|month)\b|\binstead of\b"
		r"|\b(select\w*|chose|choose|pick\w*|put|gave|enter\w*|under|for|as) .{0,30}\b(by mistake|instead|mistakenly)\b"
		r"|\bwent (in|into|to|under|for)\b|\b(pick|select)\w* (it )?wrong\w*|\bmeant for\b",
	),
	(
		"Cancelled and corrected the timesheet",
		r"\bcancel\w*|\bamend\w*|\bre-?(creat|enter|submit|do|did)\w*|\b(took|taken) (it |that )?back\b"
		r"|\b(new|fresh) (one|entry|timesheet)\b|\bpudh?us\w*|\b(correct|chang|edit|modif)\w* (it|the|my|and)\b",
	),
	(
		"Saved but not submitted",
		r"\bdraft\w*|\bsav(e|ed|ing)\b|\bnot (yet )?(been )?submitted\b|\bsubmit (button|pann?\w*)|\bfinal step\b"
		r"|\b(thought|assum\w*)\b.{0,40}\b(submitted|done|enough)\b",
	),
	(
		"Audit or deadline is wrong",
		r"\baudit\b|\b(re-?)?calculat\w*|\bre-?check\b|\b(on|in|correct|within) time\b|\bwrongly\b|\bcounted\b"
		r"|\b(marked|counted|shown|shows|showing) (as )?(\d days? )?late\b|\bdeadline\b|\bcut ?off\b"
		r"|\b(already|was|were) submitted\b|\bsubmitted (it )?(on|before|within)\b|\bbefore (the deadline|\d+ ?[ap]m)\b",
	),
)

# --- Reasons ERP cannot prove

_NOT_WORKING = (
	r"(fail\w*|down|errors?|(not|isn'?t|wasn'?t|didn'?t) (work|load|open|respond|turn|charg|boot|start|sync)\w*"
	r"|unavailable|stopped|crash\w*|broke\w*|dead|died|issues?|problems?|slow\w*|out|over|gone|lost|cut|hang\w*|hung"
	r"|stuck|fr[eo]ez\w*|froze\w*|disconnect\w*|repair\w*|service|illa\w*|aagala|varala|pochu|poch|poiduchu|poyiduchu"
	r"|thappa|timed? ?out|spoil\w*|not giving|5\d\d)"
)
_ILL = (
	r"\b(fever|unwell|not (feeling |keeping )?well|sick\w*|ill|illness|head ?ache|migraine|cold|cough|flu|viral"
	r"|infection|vomit\w*|food poison\w*|stomach|loose motion|high temperature|drips?|doctor|hospital\w*|clinic"
	r"|emergency ward|icu|admit\w*|surgery|operation|injur\w*|fractur\w*|dizz\w*|(back|chest|body|neck|tooth|leg) ?(pain|ache)"
	r"|dengue|typhoid|covid|medical|tablets?|medicines?|k[ah]+i?chal|thala\w* ?val\w*|udambu|vayiru)\b"
)

UNPROVABLE = (
	(
		"Jarvis or another tool failed",
		rf"\b(jarvis|bot|assistant|chatbot|raven|plugin|extension|script|automation|time tracker)\b.{{0,60}}"
		rf"\b({_NOT_WORKING}|zero|nothing|wrong\w*|did not|didn'?t|never|was not|blank|empty|missed)\b",
	),
	(
		"Family emergency",
		rf"{_KIN}.{{0,60}}({_ILL}|\b(expired|died|critical|accident|emergency|passed)\b)|{_ILL}.{{0,30}}{_KIN}"
		r"|\b(passed away|funeral|death|demise|bereavement|last rites|cremation|ir[ae]n[dt]h?\w+)\b"
		r"|\b(family|medical) emergency\b",
	),
	(
		"Internet problem",
		rf"\b(internet|wi-?fi|net ?work|broadband|net|router|modem|fib(er|re)|airtel|jio|bsnl|hotspot|mobile data"
		rf"|connectivity|connection|signal|vpn|tower)\b.{{0,40}}\b{_NOT_WORKING}\b"
		r"|\bno (internet|net ?work|net|wi-?fi|signal|connectivity|connection)\b",
	),
	(
		"ERP was down",
		r"\b(erp\w*|site|server|insider|portal|website|page)\b.{0,45}\b(down|unavailable|slow\w*|hang\w*|hung|errors?"
		r"|time[d]? ?out|maintenance|gateway|loading|aagala|aagave|varala|open aa\w*"
		r"|(not|isn'?t|wasn'?t|didn'?t) (work|load|open|respond)\w*)\b|\b(gateway|server) error\b|\b50[0-4]\b",
	),
	(
		"Power cut",
		rf"\b(power|electricity|current|eb|ups|inverter|transformer)\b.{{0,25}}\b({_NOT_WORKING}|cuts?|shut ?down"
		r"|outage|off|maintenance|went|burst|drain\w*)\b|\bno (power|current|electricity)\b|\bpower ?cuts?\b"
		r"|\bblack ?out\b|\bin (the )?dark\b",
	),
	(
		"Laptop or computer problem",
		rf"\b(laptop|computer|pc|system|machine|macbook|desktop|keyboard|screen|charger|battery|motherboard|windows"
		rf"|ubuntu|hard ?disk)\b.{{0,40}}\b({_NOT_WORKING}|drain\w*|updat\w*|reboot\w*|restart\w*|blank|office"
		r"|format\w*|replac\w*)\b|\bblue screen\b|\b(replacement|spare) (laptop|machine|system)\b",
	),
	("Unwell or fever", _ILL),
	("Accident", r"\baccidents?\b"),
	("Rain or flood", r"\b(rain\w*|flood\w*|cyclone|storm|water ?logg\w*|ma[zl]h?ai)\b"),
	(
		"House shifting",
		r"\b(shift\w*|mov(ed|ing)|vacat\w*|relocat\w*)\b.{0,25}\b(house|home|flat|pg|room|apartment)\b"
		r"|\b(house|home|flat|room) (shift\w*|mov\w*)|\bpackers\b|\bveedu maa?th\w*",
	),
	(
		"Phone problem",
		r"\b(took|snatched) my (phone|mobile)\b|\b(phone|mobile|otp|sim)\b.{0,40}\b(stolen|lost|broken?|dead|died|missing|repair|switched off|not)\b",
	),
	(
		"Login or access problem",
		r"\b(log ?in|password|credentials?|2fa|authenticator)\b"
		r"|\b(access|account|user ?id|user)\b.{0,30}\b(disabled|locked|blocked|denied|removed|revoked|expired|not)\b",
	),
	(
		"Task or project missing in ERP",
		r"\b(task|project)\b.{0,40}\b(not (yet )?(created|available|there|assigned|found|listed|added)|missing"
		r"|unavailable)\b",
	),
	("Exam or interview", r"\b(exams?|semester|interview|college|certification|viva)\b"),
	("Strike or bandh", r"\b(strike|bandh|protest|curfew)\b"),
	(
		"Traffic or vehicle breakdown",
		rf"\b(traffic|puncture\w*|breakdown|tow(ed|ing))\b"
		rf"|\b(bike|car|scooter|scooty|vehicle)\b.{{0,30}}\b({_NOT_WORKING}|ninnu\w*)\b",
	),
	("Theft or police matter", r"\b(stolen|theft|robbed|police)\b"),
	(
		"Court, bank or government work",
		r"\b(court|passport|aadh?aa?r|visa|registrar|registration|rto|bank)\b",
	),
	(
		"Family event or travel",
		r"\b(famil\w+|marriage|wedding|engagement|birthday|travel\w*|trips?|train|flight|native|home ?town|function"
		r"|ceremony|house ?warming|temple|festival|kalyanam|ooru\w*|reception|relatives?|journey|airport|mandapam)\b",
	),
	("Training or event", r"\b(training|workshop|hackathon|conference|seminar)\b"),
	(
		"Busy with other work",
		r"\b(busy|work ?load|go-?live|production|prod|urgent|client|customer|meetings?|release|deploy\w*|demo|sprint"
		r"|over ?load\w*|tickets?|escalat\w*|velai|back to back|occupied|uat|bug ?fix\w*|migration|calls|priority)\b",
	),
	(
		"Forgot or misunderstood the rule",
		r"\b(for+got\w*|forget\w*|misunder\w*|misread|(not|un) ?aware|(did ?n[o']?t|do ?n[o']?t|not) (know|remember)"
		r"|(nobody|no ?one) (told|informed)|oversight|slipped|skipped|overlook\w*|remember\w*|newly joined|new joine\w*"
		r"|confus\w*|thought|assum\w*|unintention\w*|mara[nd]\w*|theriya\w*|reminder|my mind)\b",
	),
)

# A new type named after the reason itself: "because of a water leak".
CAUSE = re.compile(
	r"\b(?:because of|due to|owing to|caused by)\s+(?:(?:the|a|an|some|my|our|this|that)\s+)*([a-z][a-z' -]*)"
)
NAME_ENDS = re.compile(
	r"\b(?:in|on|at|for|and|so|i|we|he|she|it|near|from|that|which|to|as|was|is|were|by|with|of|during|yesterday|today)\b"
)
# Too vague to name a type, for example "due to personal commitments".
VAGUE = set(
	"""certain circumstances commitment commitments emergency family few important issue issues other personal problems
	reasons situation situations some technical unavoidable unexpected unforeseen urgent various work works""".split()
)

# Words that say nothing about why the timesheet was late.
FILLER = set(
	"""a about advance again all also am amount an and any apologies apologise apologize appeal appreciate approve are as at
	audit be been but by can charge charged check company complaint consider considerate considering contribution could
	couldn day days deadline deduct deducted deduction delay delayed did didn do does done don dont due during earlier
	early enter entered entry exception excuse extremely fault fill filled filling fine first for forgive from future
	genuine give granted had happen happened has have having hello help henceforth hereafter hi him his hope humbly i in
	inconvenience inform into is issue it its just kind kindly know last late look mail make manager me month my mistake need
	needful needed next no not now of off ok okay on once one onwards only our out over panel pardon penalty please pls
	possible problem promise proper properly really reason reconsider reduce regret regularly reject remove repeat
	request requesting revert salary same say send sent sheet should sincerely sir so sorry submission submit submitted
	sure system take team thank thanks that the their them then there these this those time timely timesheet timesheets
	till to today tomorrow understand unable until update updated upon very waive waived waiver was we week were what
	when will wish with won would yesterday you your
	anna akka indha intha konjam mattum oru thadava vitudunga mannichidunga mannichudunga""".split()
)

# Words worth recognising with a typing mistake in them, and ordinary words that only look like one.
VOCABULARY = set(
	"""accident amended audit battery birthday broadband calendar cancelled charger corrected current deadline doctor
	draft electricity emergency error family fever forgot function headache holiday hospital incorrect infection
	insider internet jarvis laptop leave marriage meeting migraine migration network permission power production
	saturday saved server submitted sunday travelling traffic vomiting wedding weekend working wrong""".split()
)
ORDINARY = set(
	"""batter charge charged charges charter collected connected correctly corrupted drift electrician emergence fewer
	forget forgo inception induction inflation injection injections insertion inside inspection intention intentions
	intercept interned interpret invention lease leaves melting poker powder prediction productive projection
	protection saves serve served serves sever traveling weeding welding wording""".split()
)
