### Aerele Timesheet Social Contract

Runs the Timesheet Social Contract agreed by the Aerele team on 2 November 2026 (effective 1 November 2026) on the Aerele ERP.

Every Tuesday at 00:30 it audits the Monday to Sunday that just ended for each employee (Sunday's timesheets can be submitted until the end of Monday), counts the working days whose timesheet was not submitted by the deadline (submitted late or not at all), and charges each of those days as its own **Additional Salary** under the deduction component **Social Contract Contribution**, dated on the timesheet's date. If that date's payroll has already been processed, the entry is dated the day after the last processed payroll, so the next payroll deducts it. The Timesheet Panel handles appeals, and an accepted appeal cancels or refunds the contribution.

### What it adds

| Item | What it does |
| --- | --- |
| **Timesheet Social Contract Settings** | All amounts and rules: base amount, per-day and full-week factors, monthly cap, deadline (grace days, time, time zone, month-end rule), minimum hours per day, salary components, votes required, appeal window, excluded employees. Off until **Enabled** is ticked. |
| **Timesheet Compliance Audit** | One per employee per week. Shows every day (working day, holiday, leave, worked on holiday), its deadline, on-time hours and why it is or isn't compliant. Submitting it creates one Additional Salary per charged day, linked on that day's row. Cancelling it cancels each one, or refunds it if a salary slip already deducted it. |
| **Timesheet Contribution Appeal** | Raised by the employee within the appeal window. Choosing the audit fills **Missed Days**: each late day with the system's evidence (deadline, first submission, hours submitted and on time, and the reason), where the employee adds their own explanation and evidence for that day. The reason type is set from that text (see **How a reason is checked**), and the employee can change it. The system then checks the reason against ERP records. The panel records votes: the vote table is pre-filled with an empty row for each panel member and missed day (not for the employee's own user), so each member only picks Accept or Reject; a row added by hand defaults to the logged-in panel member, and rows nobody voted on are dropped on submit; a decision needs the configured number of matching votes (default 2 of 3). A panel member can't vote on their own appeal. Submitting an accepted appeal cancels the audit's contribution. Votes can be given per day: a vote with no Day covers every late day, and a dated vote replaces that member's blank vote for that day. Each day is decided by the configured number of matching votes. If some days are accepted and others rejected, the appeal is **Partly Accepted**: the audit is re-issued as an amendment with the same days, the accepted days marked **Waived by Appeal**, and only the remaining late days charged (the full-week rule applies to what remains, and the charge never goes above the original). Waived days count as compliant in the totals. Cancelling an appeal reverses its decision: an accepted or partly accepted appeal restores the original charge exactly (still within the monthly cap, deducted from the current payroll at the earliest), a rejected appeal cancels the contribution. |
| **Timesheet Appeal Reason** | The reason types. One is added from the employee's text, or by the employee, when none fits; only the panel, HR Manager and System Manager can edit one, disable it, or set what it is checked against and the words that identify it. |
| **Social Contract Contributions** report | Per employee: weeks audited, working days, non-compliant days, contribution, amount cancelled by the panel, compliance %. The total row is the Team Fund collected for the period. |
| **Submitted On** on Timesheet Detail | Set when a timesheet is submitted. Entries carried over unchanged into an amended timesheet keep their original time; new or changed entries get the amendment's time. |
| Track Changes on Timesheet | Turned on, so changes to a draft after its deadline are recorded. |
| **Timesheet Panel** role | Can run and cancel audits, decide appeals, cancel invoiced timesheets. |
| Salary components | **Social Contract Contribution** (Deduction) and **Social Contract Refund** (Earning), created on install if missing. |

### How a day is judged

- **Working day**: a day that is not a holiday (from the employee's Holiday List Assignment) and not approved full-day leave, within joining and relieving dates, on or after the effective date. Any day with a timesheet entry (draft or submitted) is also a working day, including holidays and leave days. Half-day leave is still a working day.
- **Deadline**: the work date plus Grace Days (default 1, so the next calendar day) at Deadline Time (23:59:59) in the Deadline Time Zone (Asia/Kolkata). From the last working day of the month on the employee's Holiday List (within joining and relieving dates) onwards, the deadline is the same day. Approved leave does not move this day.
- **Compliant**: submitted entries for that date whose Submitted On is before the deadline add up to more than zero hours (or to the Minimum Hours per Day when that is set). Drafts and cancelled timesheets don't count.
- **Contribution**: non-compliant days x Base Amount x Per-Day Factor. If every working day of the week is non-compliant: Base Amount x Full-Week Factor, shared equally over those days (the rounding remainder on the last day). Each day's amount is charged on that day and capped per employee per calendar month of the day, so a week across a month end is split between the two months.

### How a reason is checked

When an appeal is saved, each day without a **Reason Type** gets one from the employee's text: the day's own explanation first, then the part of the overall reason that is about that day. No AI or outside service is used. The words are tried in this order:

1. Words that state a reason outright, such as "I was on leave".
2. Words that only hint at a reason ERP can check, such as "cancelled" or "saved". They count only if ERP's records confirm that reason.
3. Words for a reason ERP has no record of, such as a power cut or a family event. English, common Tamil in English letters and typing mistakes are recognised. If the type does not exist yet, it is added (for example **Accident**, or a short name after "because of" or "due to").
4. **Other reason**, when the text says something else.

A day that the text leaves out, or a text without a reason, gets no type, and an appeal without any type can't be saved. A type the employee picks or clears is kept until the text changes. If a text is not recognised, the panel can add its words to **Words** on the Timesheet Appeal Reason, and the next appeal uses them.

Each missed day of an appeal gets a **System Check** and a **System Analysis** with the document numbers and times behind it. They are worked out again whenever a draft is saved or opened, and stay as they are once the appeal is submitted. They say whether the reason is **true**, not whether it excuses the delay: the panel decides that, and nothing is accepted or rejected automatically. Without a record that proves or disproves the reason, the result is **Cannot Verify**.

| Check Against | Correct | Partly Correct | Not Correct |
| --- | --- | --- | --- |
| Leave | Approved full-day leave, applied by the deadline, and no timesheet that day | Applied after the deadline, half day, not approved yet, a timesheet exists that day, or no application but attendance is marked absent | No application, or it was rejected or cancelled |
| Unwell | Approved leave that day for the employee's own illness, applied by the deadline | Applied late or not approved yet, leave for illness only the day before or after, or leave for something else | Never: no leave is Cannot Verify |
| Holiday Work | The day is in the Holiday List and has a timesheet | A holiday without a timesheet | A working day |
| Wrong Date | A timesheet with the same entries under another date was submitted on time, then cancelled or deleted, and only the date changed | It was late, still a draft or its submission time was not recorded, its date was already right, or anything else changed (each change is listed) | No such timesheet |
| Corrected Timesheet | The day's timesheet was submitted on time, then cancelled and entered again with the same content | It was late, its submission time was not recorded, or the content changed (each change is listed) | No such timesheet |
| Draft Timesheet | Saved by the deadline, submitted later | Entries were added or changed after the deadline | Nothing was saved by the deadline |
| Audit Error | Judged again with today's records, the day is not charged | Only because of leave applied late | The day is still late |
| ERP Down, Tool Failed, No Record | Never | Never | Never: always Cannot Verify, with the facts there are |

**Not Correct** needs a clear claim: words that state the reason for that day, or a type the employee picked. Otherwise the result is Cannot Verify. Other reasons stated for the same day are listed with their own result (**Also said**), and if one of them is true, Not Correct becomes Partly Correct.

Filling in a missing task is not counted as a change. The analysis also shows when the timesheet was due, first saved and submitted, other facts the panel should know (such as an on-time timesheet that was cancelled later), and the employee's earlier appeals with the panel's warning or reason. A reason type without a check gives Cannot Verify until the panel sets one.

### Weekly audit

If a Tuesday run is missed, the next one first audits every week since the first audited week that has no audit at all, then the latest week. An employee whose appeal for a week was accepted is not audited again for that week.

### Emails

| When | To |
| --- | --- |
| An audit with a contribution is submitted | The employee: charged days, amounts, reasons and the last day to appeal |
| An appeal is raised | Each Timesheet Panel member, except the employee who appeals: the reason and the system check for each day |
| An appeal is decided | The employee: the decision, the panel's reason (**Decision Remarks**, required to submit) and the contribution now |

Emails are sent in the background and need a default outgoing Email Account. A failed email goes to the Error Log and never blocks an audit or appeal. The update that added emails also sends them once for the last 7 days' charges without an appeal and undecided appeals: mute emails on a copy of a live site before migrating it.

### Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch develop
bench --site $SITE install-app aerele_timesheet_social_contract
bench --site $SITE migrate
```

Then, in **Timesheet Social Contract Settings**: set the Company, check the amounts, add excluded employees, assign the **Timesheet Panel** role to the panel, and tick **Enabled**. Make sure the two salary components have accounts set for the company before payroll is run.

### Running the tests

```bash
bench --site $TEST_SITE run-tests --app aerele_timesheet_social_contract
```

### Contributing

This app uses `pre-commit` for code formatting and linting:

```bash
cd apps/aerele_timesheet_social_contract
pre-commit install
```

### License

mit
