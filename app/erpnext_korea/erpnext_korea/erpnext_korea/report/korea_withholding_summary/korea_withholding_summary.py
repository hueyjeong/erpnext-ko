"""원천징수이행상황신고서(소득세법 시행규칙 별지 제21호서식)에 옮겨 적을 금액입니다. 귀속연월이 다르면 신고서를 따로 씁니다."""

import frappe
from frappe.utils import flt, get_last_day, getdate

from erpnext_korea.payroll import FREELANCER, INCOME_TAX, LOCAL_TAX, NONE, excluded_pay

LABELS = {"A01": "근로소득 간이세액", "A02": "근로소득 중도퇴사", "A04": "근로소득 연말정산", "A10": "근로소득 가감계", "A22": "퇴직소득 그 외", "A20": "퇴직소득 가감계", "A25": "사업소득 매월징수", "A30": "사업소득 가감계", "A99": "총합계", "⑮": "일반환급 (환급세액 조정란)"}
TOTALS = {"A01": "A10", "A02": "A10", "A04": "A10", "A22": "A20", "A25": "A30"}


def execute(filters=None):
	filters = frappe._dict(filters or {})
	first = getdate(f"{filters.month}-01")
	period = ("between", (first, get_last_day(first)))
	months = {}

	def add(month, code, people, paid, tax, local):
		for key in (code, TOTALS[code], "A99"):
			total = months.setdefault(month, {}).setdefault(key, frappe._dict(people=set(), paid=0, tax=0, local=0))
			total.people.add((code, people))
			total.paid += paid
			total.tax += tax
			total.local += local

	slips = frappe.get_all(
		"Salary Slip", {"company": filters.company, "docstatus": 1, "posting_date": period}, ["name", "employee", "start_date", "gross_pay"], order_by="start_date"
	)
	kinds = dict(frappe.get_all("Employee", {"name": ("in", [s.employee for s in slips])}, ["name", "kr_income_type"], as_list=True)) if slips else {}
	excluded, withheld = excluded_pay([s.name for s in slips]), _withheld(slips)
	for slip in slips:
		if kinds.get(slip.employee) == NONE:
			continue
		code = "A25" if kinds.get(slip.employee) == FREELANCER else "A01"
		month = getdate(slip.start_date).strftime("%Y-%m")
		tax = withheld.get(slip.name, {})
		add(month, code, slip.employee, flt(slip.gross_pay) - excluded.get(slip.name, 0), flt(tax.get(INCOME_TAX)), flt(tax.get(LOCAL_TAX)))

	for row in frappe.get_all(
		"Korea Severance Pay",
		{"company": filters.company, "docstatus": 1, "posting_date": period},
		["employee", "last_day", "severance_pay", "income_tax", "local_tax"],
	):
		add(getdate(row.last_day).strftime("%Y-%m"), "A22", row.employee, flt(row.severance_pay), flt(row.income_tax), flt(row.local_tax))

	for row in frappe.get_all(
		"Korea Year End Settlement",
		{"company": filters.company, "docstatus": 1, "payroll_date": period},
		["name", "employee", "settlement_type", "gross", "own_nontaxable", "due_tax", "due_local_tax"],
	):
		nontaxable = flt(row.own_nontaxable) + sum(frappe.get_all("Korea Year End Income", {"parent": row.name}, pluck="nontaxable"))
		code = "A02" if row.settlement_type == "중도 퇴사" else "A04"
		add(first.strftime("%Y-%m"), code, row.employee, flt(row.gross) + nontaxable, flt(row.due_tax), flt(row.due_local_tax))

	data = []
	for month in sorted(months):
		_move_refunds(months[month])
		for code in LABELS:
			if total := months[month].get(code):
				bold = code in (*TOTALS.values(), "A99", "⑮")
				data.append(
					{"month": month, "code": code, "label": LABELS[code], "people": len(total.people), "paid": total.paid, "tax": total.tax, "local": total.local, "bold": bold}
				)
	message = "귀속연월이 여러 개입니다. 신고서를 귀속연월별로 따로 작성하세요." if len(months) > 1 else None
	return get_columns(), data, message


def _move_refunds(rows):
	"""환급할 세액은 총합계에 넣지 않고 일반환급란에 따로 적습니다."""
	refund = [rows[code] for code in set(TOTALS.values()) if code in rows and rows[code].tax < 0]
	if refund:
		tax, local = sum(r.tax for r in refund), sum(r.local for r in refund)
		rows["A99"].tax -= tax
		rows["A99"].local -= local
		rows["⑮"] = frappe._dict(people=(), paid=0, tax=-tax, local=-local)


def _withheld(slips):
	if not slips:
		return {}
	filters = {"parent": ("in", [s.name for s in slips]), "parentfield": "deductions", "salary_component": ("in", (INCOME_TAX, LOCAL_TAX))}
	out = {}
	for row in frappe.get_all("Salary Detail", filters, ["parent", "salary_component", "amount"]):
		taxes = out.setdefault(row.parent, {})
		taxes[row.salary_component] = taxes.get(row.salary_component, 0) + flt(row.amount)
	return out


def get_columns():
	return [
		{"fieldname": "month", "label": "귀속연월", "fieldtype": "Data", "width": 100},
		{"fieldname": "code", "label": "코드", "fieldtype": "Data", "width": 80},
		{"fieldname": "label", "label": "소득 구분", "fieldtype": "Data", "width": 180},
		{"fieldname": "people", "label": "④ 인원", "fieldtype": "Int", "width": 90},
		{"fieldname": "paid", "label": "⑤ 총지급액", "fieldtype": "Currency", "width": 150},
		{"fieldname": "tax", "label": "⑥ 소득세 등", "fieldtype": "Currency", "width": 140},
		{"fieldname": "local", "label": "지방소득세 (따로 신고)", "fieldtype": "Currency", "width": 170},
	]
