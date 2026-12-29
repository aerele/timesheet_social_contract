### Aerele Timesheet Social Contract

Runs the Timesheet Social Contract agreed by the Aerele team on 2 November 2026 (effective 1 November 2026) on the Aerele ERP.

Every Tuesday at 00:30 it audits the Monday to Sunday that just ended for each employee (Sunday's timesheets can be submitted until the end of Monday), counts the working days whose timesheet was not submitted by the deadline (submitted late or not at all), and charges each of those days as its own **Additional Salary** under the deduction component **Social Contract Contribution**, dated on the timesheet's date. If that date's payroll has already been processed, the entry is dated the day after the last processed payroll, so the next payroll deducts it. The Timesheet Panel handles appeals, and an accepted appeal cancels or refunds the contribution.

### What it adds

| Item | What it does |
| --- | --- |
| **Timesheet Social Contract Settings** | All amounts and rules: base amount, per-day and full-week factors, monthly cap, deadline (grace days, time, time zone, month-end rule), minimum hours per day, salary components, votes required, appeal window, excluded employees. Off until **Enabled** is ticked. |
| **Timesheet Compliance Audit** | One per employee per week. Shows every day (working day, holiday, leave, worked on holiday), its deadline, on-time hours and why it is or isn't compliant. Submitting it creates one Additional Salary per charged day, linked on that day's row. Cancelling it cancels each one, or refunds it if a salary slip already deducted it. |
| **Timesheet Contribution Appeal** | Raised by the employee within the appeal window. Choosing the audit fills **Missed Days**: each late day with the system's evidence (deadline, first submission, hours submitted and on time, and the reason), where the employee adds their own explanation and evidence for that day. The panel records votes: the vote table is pre-filled with an empty row for each panel member and missed day (not for the employee's own user), so each member only picks Accept or Reject; a row added by hand defaults to the logged-in panel member, and rows nobody voted on are dropped on submit; a decision needs the configured number of matching votes (default 2 of 3). A panel member can't vote on their own appeal. Submitting an accepted appeal cancels the audit's contribution. Votes can be given per day: a vote with no Day covers every late day, and a dated vote replaces that member's blank vote for that day. Each day is decided by the configured number of matching votes. If some days are accepted and others rejected, the appeal is **Partly Accepted**: the audit is re-issued as an amendment with the same days, the accepted days marked **Waived by Appeal**, and only the remaining late days charged (the full-week rule applies to what remains, and the charge never goes above the original). Waived days count as compliant in the totals. Cancelling an appeal reverses its decision: an accepted or partly accepted appeal restores the original charge exactly (still within the monthly cap, deducted from the current payroll at the earliest), a rejected appeal cancels the contribution. |
| **Social Contract Contributions** report | Per employee: weeks audited, working days, non-compliant days, contribution, amount cancelled by the panel, compliance %. The total row is the Team Fund collected for the period. |
| **Submitted On** on Timesheet Detail | Set when a timesheet is submitted. Entries carried over unchanged into an amended timesheet keep their original time; new or changed entries get the amendment's time. |
| **Timesheet Panel** role | Can run and cancel audits, decide appeals, cancel invoiced timesheets. |
| Salary components | **Social Contract Contribution** (Deduction) and **Social Contract Refund** (Earning), created on install if missing. |

### How a day is judged

- **Working day**: a day that is not a holiday (from the employee's Holiday List Assignment) and not approved full-day leave, within joining and relieving dates, on or after the effective date. Any day with a timesheet entry (draft or submitted) is also a working day, including holidays and leave days. Half-day leave is still a working day.
- **Deadline**: the work date plus Grace Days (default 1, so the next calendar day) at Deadline Time (23:59:59) in the Deadline Time Zone (Asia/Kolkata). From the last working day of the month on the employee's Holiday List (within joining and relieving dates) onwards, the deadline is the same day. Approved leave does not move this day.
- **Compliant**: submitted entries for that date whose Submitted On is before the deadline add up to more than zero hours (or to the Minimum Hours per Day when that is set). Drafts and cancelled timesheets don't count.
- **Contribution**: non-compliant days x Base Amount x Per-Day Factor. If every working day of the week is non-compliant: Base Amount x Full-Week Factor, shared equally over those days (the rounding remainder on the last day). Each day's amount is charged on that day and capped per employee per calendar month of the day, so a week across a month end is split between the two months.

### Weekly audit

If a Tuesday run is missed, the next one first audits every week since the first audited week that has no audit at all, then the latest week. An employee whose appeal for a week was accepted is not audited again for that week.

### Emails

| When | To |
| --- | --- |
| An audit with a contribution is submitted | The employee: charged days, amounts, reasons and the last day to appeal |
| An appeal is raised | Each Timesheet Panel member, except the employee who appeals |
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
