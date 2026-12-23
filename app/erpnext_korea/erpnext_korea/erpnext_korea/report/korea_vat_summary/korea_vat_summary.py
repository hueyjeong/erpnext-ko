"""매출·매입처별 세금계산서합계표(부가가치세법 시행규칙 별지 제38호, 제39호서식) 작성 자료."""

import frappe
from frappe.utils import flt

from erpnext_korea.business_number import digits, is_valid

ELECTRONIC, PAPER, MISSING = "전자(세금)계산서", "종이(세금)계산서", "증빙 종류 미지정"
GROUPS = (ELECTRONIC, PAPER, MISSING)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	sales = filters.side == "매출"
	currency = frappe.get_cached_value("Company", filters.company, "default_currency")
	rows, notes = collect(filters, sales)
	return get_columns(sales), build_rows(rows, currency), get_message(rows, notes), None, get_summary(rows, sales, currency)


def get_columns(sales):
	money = {"fieldtype": "Currency", "options": "currency", "width": 150}
	columns = [
		{"fieldname": "label", "label": "상호", "fieldtype": "Data", "width": 260},
		{"fieldname": "tax_id", "label": "사업자등록번호", "fieldtype": "Data", "width": 140},
		{"fieldname": "parties", "label": "매출처 수" if sales else "매입처 수", "fieldtype": "Int", "width": 100},
		{"fieldname": "count", "label": "매수", "fieldtype": "Int", "width": 80},
		{"fieldname": "supply", "label": "공급가액", **money},
		{"fieldname": "tax", "label": "세액", **money},
		{"fieldname": "currency", "fieldtype": "Link", "options": "Currency", "hidden": 1},
	]
	if not sales:
		columns.insert(6, {"fieldname": "nondeductible", "label": "그중 불공제 세액", **money})
	return columns


def collect(filters, sales):
	"""거래처별 합계와, 확인이 필요한 청구서 수를 돌려줍니다."""
	doctype = "Sales Invoice" if sales else "Purchase Invoice"
	party = "customer" if sales else "supplier"
	period = ("between", (filters.from_date, filters.to_date))
	base = {"company": filters.company, "docstatus": 1, "is_opening": "No"}
	fields = ["name", "tax_id", party, f"{party}_name as label", "base_net_total", "kr_tax_document"]
	if sales:
		invoices = frappe.get_list(doctype, {**base, "posting_date": period}, fields, limit=0)
	else:
		# 매입은 공급업체가 적은 작성일자를 기준으로 합니다.
		invoices = frappe.get_list(doctype, {**base, "bill_date": period}, fields, limit=0)
		invoices += frappe.get_list(doctype, {**base, "bill_date": ("is", "not set"), "posting_date": period}, fields, limit=0)

	taxes, notes = get_taxes(doctype, [d.name for d in invoices], filters.company, sales)
	notes.update(excluded=0, invalid=0)
	want_taxed = not filters.tax_type.startswith("계산서")
	totals = {}
	for invoice in invoices:
		tax = taxes.get(invoice.name)
		taxed = tax.taxed if tax else 0
		# 과세 품목과 면세 품목이 섞인 청구서는 공급가액을 나눠 양쪽에 집계합니다.
		supply = taxed if want_taxed else flt(invoice.base_net_total) - taxed
		if not flt(supply, 2):
			continue
		group = invoice.kr_tax_document or MISSING
		if group not in GROUPS:
			notes["excluded"] += 1
			continue
		number = digits(invoice.tax_id)
		if not is_valid(number):  # 확정한 뒤 거래처에서 번호를 등록하거나 바로잡은 경우
			invoice.tax_id = frappe.get_cached_value(party.title(), invoice[party], "tax_id")
			number = digits(invoice.tax_id)
		if not is_valid(number):
			notes["invalid"] += 1
		row = totals.setdefault(
			(group, number or invoice.label),
			frappe._dict(group=group, tax_id=invoice.tax_id, label=invoice.label, count=0, supply=0, tax=0, nondeductible=0),
		)
		row.count += 1
		row.supply += supply
		if want_taxed:
			row.tax += tax.amount
			row.nondeductible += tax.nondeductible
	if want_taxed and not sales:
		notes["imports"] = add_imports(filters, totals)
	return list(totals.values()), notes


def add_imports(filters, totals):
	"""수입세금계산서는 매입 청구서로 만들지 않으므로 수집한 자료에서 직접 집계합니다."""
	period = ("between", (filters.from_date, filters.to_date))
	imports = frappe.get_list(
		"Korea Purchase Tax Invoice",
		{"company": filters.company, "invoice_type": "수입세금계산서", "is_test": 0, "write_date": period, "purchase_invoice": ("is", "not set")},
		["supplier_name", "supplier_tax_id", "supply_amount", "tax_amount"],
		limit=0,
	)
	for doc in imports:
		row = totals.setdefault(
			(ELECTRONIC, digits(doc.supplier_tax_id) or doc.supplier_name),
			frappe._dict(group=ELECTRONIC, tax_id=doc.supplier_tax_id, label=doc.supplier_name, count=0, supply=0, tax=0, nondeductible=0),
		)
		row.count += 1
		row.supply += flt(doc.supply_amount)
		row.tax += flt(doc.tax_amount)
	return len(imports)


def get_vat_accounts(company):
	accounts = frappe.get_all("Account", {"company": company, "account_type": "Tax", "is_group": 0}, ["name", "account_name"])
	# 한국 계정과목표에는 선납세금과 미지급세금도 세금 계정으로 들어 있습니다.
	vat = [a.name for a in accounts if a.account_name.startswith(("부가세", "부가가치세"))]
	return vat or [a.name for a in accounts]


def get_taxes(doctype, invoices, company, sales):
	"""청구서별 부가세와 과세 품목의 공급가액입니다. 세금 행의 세율이 0이면 영세율입니다."""
	result, notes = {}, {"other_charges": 0}
	if not invoices:
		return result, notes
	accounts = get_vat_accounts(company)
	fields = ["name", "parent", "rate", "account_head", "base_tax_amount_after_discount_amount as amount"]
	if not sales:
		fields += ["kr_nondeductible", "add_deduct_tax"]
	parents = {"parenttype": doctype, "parent": ("in", invoices)}
	rows = frappe.get_all(f"{'Sales' if sales else 'Purchase'} Taxes and Charges", parents, fields, limit=0)
	notes["other_charges"] = len({r.parent for r in rows if r.account_head not in accounts and flt(r.amount)})
	vat_rows = {r.name for r in rows if r.account_head in accounts}
	for row in rows:
		if row.name not in vat_rows:
			continue
		amount = -flt(row.amount) if row.add_deduct_tax == "Deduct" else flt(row.amount)
		total = result.setdefault(row.parent, frappe._dict(amount=0, nondeductible=0, taxed=0, zero_rated=True))
		total.amount += amount
		total.zero_rated = total.zero_rated and not amount and not flt(row.rate)
		if row.kr_nondeductible:
			total.nondeductible += amount

	taxed_items = {
		d.item_row
		for d in frappe.get_all("Item Wise Tax Detail", parents, ["item_row", "tax_row", "rate", "amount"], limit=0)
		if d.tax_row in vat_rows and (flt(d.rate) or flt(d.amount))
	}
	for item in frappe.get_all(f"{doctype} Item", parents, ["name", "parent", "base_net_amount", "item_tax_template"], limit=0):
		total = result.get(item.parent)
		# 영세율 청구서에서 "면세 품목"처럼 세율을 따로 지정한 품목은 면세입니다.
		if item.name in taxed_items or (total and total.zero_rated and not item.item_tax_template):
			total.taxed += flt(item.base_net_amount)
	return result, notes


def subtotal(rows, label):
	total = {field: sum(r[field] for r in rows) for field in ("count", "supply", "tax", "nondeductible")}
	return {"label": label, "parties": len({digits(r.tax_id) or r.label for r in rows}), "bold": 1, **total}


def build_rows(rows, currency):
	data = []
	for group in GROUPS:
		members = sorted((r for r in rows if r.group == group), key=lambda r: r.label or "")
		if members:
			data.append({**subtotal(members, f"{group} 소계"), "indent": 0})
			data += [{**r, "indent": 1} for r in members]
	if data:
		data.append({**subtotal(rows, "합계"), "indent": 0})
	return [{**row, "currency": currency} for row in data]


def get_summary(rows, sales, currency):
	if not rows:
		return None
	total = subtotal(rows, "합계")
	summary = [
		{"label": "매수", "value": total["count"], "datatype": "Int"},
		{"label": "공급가액", "value": total["supply"], "datatype": "Currency", "currency": currency},
		{"label": "세액", "value": total["tax"], "datatype": "Currency", "currency": currency},
	]
	if not sales:
		summary.append(
			{"label": "공제 세액", "value": total["tax"] - total["nondeductible"], "datatype": "Currency", "currency": currency}
		)
	return summary


def get_message(rows, notes):
	lines = ["전자 발급분은 과세기간 종료일 다음 달 11일까지 국세청에 전송된 것만 해당합니다. 늦게 전송했으면 그 외 발급분으로 옮겨 적으세요."]
	if missing := sum(r["count"] for r in rows if r.group == MISSING):
		lines.append(f"<b>증빙 종류를 정하지 않은 청구서가 {missing}건 있습니다.</b> 청구서에서 증빙 종류를 고른 뒤 신고하세요.")
	if notes["invalid"]:
		lines.append(f"<b>사업자등록번호가 없거나 틀린 청구서가 {notes['invalid']}건 있습니다.</b> 거래처에서 번호를 고치면 반영됩니다.")
	if notes["other_charges"]:
		lines.append(f"<b>부가세가 아닌 항목이 세금 표에 있는 청구서가 {notes['other_charges']}건 있습니다.</b> 그 금액은 공급가액에 들어 있지 않습니다.")
	if notes.get("imports"):
		lines.append(f"볼타에서 수집한 수입세금계산서 {notes['imports']}건을 포함했습니다. 공제받지 못하는 세액이 있으면 따로 빼세요.")
	if notes["excluded"]:
		lines.append(f"신용카드, 현금영수증, 기타 증빙 {notes['excluded']}건은 세금계산서 합계표 대상이 아니라서 제외했습니다.")
	return "<br>".join(lines)
