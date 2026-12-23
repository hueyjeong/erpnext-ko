"""신용카드매출전표등 수령명세서를 적을 때 쓰는 자료입니다. 전표로 만든 공제 내역을 카드와 가맹점별로 합칩니다."""

import frappe
from frappe.utils import flt


def execute(filters=None):
	filters = frappe._dict(filters or {})
	rows = frappe.get_list(
		"Korea Card Transaction",
		{
			"company": filters.company,
			"status": "전표 완료",
			"deductible": 1,
			"used_date": ("between", (filters.from_date, filters.to_date)),
		},
		["card", "store_name", "store_tax_id", "supply_amount", "tax_amount"],
		limit=0,
	)
	totals, missing = {}, 0
	for row in rows:
		missing += not row.store_tax_id
		total = totals.setdefault(
			(row.card, row.store_tax_id or row.store_name),
			frappe._dict(card=row.card, store_name=row.store_name, store_tax_id=row.store_tax_id, count=0, supply=0, tax=0),
		)
		total.count += 1
		total.supply += flt(row.supply_amount)
		total.tax += flt(row.tax_amount)
	cards = {c.name: c for c in frappe.get_all("Korea Company Card", {"company": filters.company}, ["name", "card_name", "card_number"])}
	data = [{**t, "card_number": cards[t.card].card_number, "card_name": cards[t.card].card_name} for t in totals.values()]
	data.sort(key=lambda r: (r["card_name"], r["store_name"]))
	if data:
		data.append({"card_name": "합계", **{k: sum(r[k] for r in data) for k in ("count", "supply", "tax")}, "bold": 1})
	message = f"<b>가맹점 사업자번호가 없는 내역이 {missing}건 있습니다.</b> 번호를 입력해야 공제받을 수 있습니다." if missing else None
	return get_columns(), data, message


def get_columns():
	return [
		{"fieldname": "card_name", "label": "카드", "fieldtype": "Data", "width": 150},
		{"fieldname": "card_number", "label": "카드번호", "fieldtype": "Data", "width": 210},
		{"fieldname": "store_name", "label": "가맹점", "fieldtype": "Data", "width": 220},
		{"fieldname": "store_tax_id", "label": "사업자등록번호", "fieldtype": "Data", "width": 140},
		{"fieldname": "count", "label": "건수", "fieldtype": "Int", "width": 80},
		{"fieldname": "supply", "label": "공급가액", "fieldtype": "Currency", "width": 140},
		{"fieldname": "tax", "label": "세액", "fieldtype": "Currency", "width": 130},
	]
