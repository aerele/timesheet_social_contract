# Copyright (c) 2026, Aerele Technologies Private Limited and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

from aerele_timesheet_social_contract.compliance import AUDIT_DOCTYPE


def execute(filters: dict | None = None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns() -> list[dict]:
	return [
		{
			"fieldname": "employee",
			"label": _("Employee"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 140,
		},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 180},
		{"fieldname": "audits", "label": _("Weeks Audited"), "fieldtype": "Int", "width": 120},
		{"fieldname": "working_days", "label": _("Working Days"), "fieldtype": "Int", "width": 120},
		{
			"fieldname": "non_compliant_days",
			"label": _("Non-Compliant Days"),
			"fieldtype": "Int",
			"width": 150,
		},
		{"fieldname": "contribution", "label": _("Contribution"), "fieldtype": "Currency", "width": 130},
		{"fieldname": "cancelled", "label": _("Cancelled by Panel"), "fieldtype": "Currency", "width": 150},
		{"fieldname": "compliance", "label": _("Compliance %"), "fieldtype": "Percent", "width": 120},
	]


def get_data(filters) -> list[dict]:
	Audit = frappe.qb.DocType(AUDIT_DOCTYPE)
	query = (
		frappe.qb.from_(Audit)
		.select(
			Audit.name,
			Audit.employee,
			Audit.employee_name,
			Audit.docstatus,
			Audit.amended_from,
			Audit.posting_date,
			Audit.working_days,
			Audit.non_compliant_days,
			Audit.contribution,
		)
		.where(Audit.docstatus.isin([1, 2]))
	)
	if filters.from_date:
		query = query.where(Audit.posting_date >= filters.from_date)
	if filters.to_date:
		query = query.where(Audit.posting_date <= filters.to_date)
	if filters.employee:
		query = query.where(Audit.employee == filters.employee)
	audits = query.run(as_dict=True)

	rows: dict[str, dict] = {}
	for audit in audits:
		row = rows.setdefault(
			audit.employee,
			frappe._dict(
				employee=audit.employee,
				employee_name=audit.employee_name,
				audits=0,
				working_days=0,
				non_compliant_days=0,
				contribution=0.0,
				cancelled=0.0,
			),
		)
		if audit.docstatus == 1:
			row.audits += 1
			row.working_days += audit.working_days or 0
			row.non_compliant_days += audit.non_compliant_days or 0
			row.contribution += flt(audit.contribution)

	for employee, cancelled in get_cancelled_by_chain([a for a in audits if a.docstatus == 2]).items():
		rows[employee].cancelled = cancelled

	data = sorted(rows.values(), key=lambda r: (-r.contribution, r.employee_name or ""))
	for row in data:
		row.compliance = (
			flt(100 * (row.working_days - row.non_compliant_days) / row.working_days, 1)
			if row.working_days
			else 100
		)
	return data


def get_cancelled_by_chain(cancelled: list[dict]) -> dict[str, float]:
	"""Amount the panel took off each employee, per chain of amendments.

	An appeal can cancel an audit and re-issue it as an amendment with the same posting date (days
	waived, or the original charge restored). Within a chain, each cancelled audit counts only for
	what its amendment no longer charges, so the chain counts its first charge less its last one,
	and never below zero. An amendment with another posting date (an audit re-run later) does not net.
	"""
	if not cancelled:
		return {}

	amendments = {
		a.amended_from: a
		for a in frappe.get_all(
			AUDIT_DOCTYPE,
			filters={"amended_from": ["in", [a.name for a in cancelled]], "docstatus": ["in", [1, 2]]},
			fields=["amended_from", "posting_date", "contribution"],
		)
	}
	by_name = {a.name: a for a in cancelled}
	chains: dict[str, float] = {}
	for audit in cancelled:
		amendment = amendments.get(audit.name)
		net = flt(audit.contribution)
		if amendment and amendment.posting_date == audit.posting_date:
			net -= flt(amendment.contribution)

		root = audit
		while root.amended_from in by_name and by_name[root.amended_from].posting_date == root.posting_date:
			root = by_name[root.amended_from]
		chains[root.name] = chains.get(root.name, 0.0) + net

	totals: dict[str, float] = {}
	for name, net in chains.items():
		employee = by_name[name].employee
		totals[employee] = totals.get(employee, 0.0) + max(net, 0.0)
	return totals
