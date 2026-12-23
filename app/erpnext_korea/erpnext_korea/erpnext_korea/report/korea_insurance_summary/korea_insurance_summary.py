"""직원별 4대보험 부담 내역입니다. 공단이 보낸 고지 금액과 맞춰 볼 때 씁니다."""

import frappe
from frappe.utils import flt, get_last_day, getdate

from erpnext_korea.payroll import EMPLOYER

NAMES = list(EMPLOYER)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	frappe.has_permission("Company", "read", filters.company, throw=True)
	first = getdate(f"{filters.month}-01")
	slips = frappe.get_list(
		"Salary Slip",
		{"company": filters.company, "docstatus": 1, "end_date": ("between", (first, get_last_day(first)))},
		["name", "employee", "employee_name", "kr_taxable_pay", "kr_bonus_pay"],
		order_by="employee_name",
	)
	fields = {name: f"own_{i}" for i, name in enumerate(NAMES)} | {EMPLOYER[name][0]: f"company_{i}" for i, name in enumerate(NAMES)}
	rows = {s.name: {"employee": s.employee, "employee_name": s.employee_name, "pay": flt(s.kr_taxable_pay) + flt(s.kr_bonus_pay)} for s in slips}
	if rows:
		details = frappe.get_all(
			"Salary Detail", {"parent": ("in", list(rows)), "salary_component": ("in", list(fields))}, ["parent", "salary_component", "amount"]
		)
		for d in details:
			key = fields[d.salary_component]
			rows[d.parent][key] = rows[d.parent].get(key, 0) + flt(d.amount)
	data = [r for r in rows.values() if any(k in r for k in fields.values())]
	for row in data:
		row["own_total"] = sum(v for k, v in row.items() if k.startswith("own_"))
		row["company_total"] = sum(v for k, v in row.items() if k.startswith("company_"))
	if data:
		keys = ["pay", *fields.values(), "own_total", "company_total"]
		data.append({"employee_name": "합계", "bold": 1, **{k: sum(r.get(k, 0) for r in data) for k in keys}})
	return get_columns(), data


def get_columns():
	money = lambda name, label: {"fieldname": name, "label": label, "fieldtype": "Currency", "width": 125}  # noqa: E731
	columns = [
		{"fieldname": "employee", "label": "직원", "fieldtype": "Link", "options": "Employee", "width": 130},
		{"fieldname": "employee_name", "label": "이름", "fieldtype": "Data", "width": 100},
		money("pay", "과세 급여"),
	]
	for i, name in enumerate(NAMES):
		if name != "산재보험":  # 산재보험은 회사가 모두 부담합니다.
			columns.append(money(f"own_{i}", f"{name} (직원)"))
		columns.append(money(f"company_{i}", f"{name} (회사)"))
	return [*columns, money("own_total", "직원 부담 합계"), money("company_total", "회사 부담 합계")]
