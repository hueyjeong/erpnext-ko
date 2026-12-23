import erpnext
import frappe
from frappe.utils import flt

KOREA = "Korea, Republic of"


def _stock_items(doc):
	return set(doc.get_stock_items() + doc.get_asset_items())


def prepare_nondeductible(doc, method=None):
	"""불공제 세금이 원가 계산에 들어가도록 매입 청구서와 입고 문서를 저장하기 전에 맞춥니다."""
	if doc.doctype == "Purchase Invoice":
		_check_receipts(doc)
	taxes = [tax for tax in doc.taxes if tax.get("kr_nondeductible")]
	if not taxes:
		return
	if erpnext.get_region() != KOREA:
		frappe.throw("매입세액 불공제를 쓰려면 시스템 설정의 국가가 대한민국이어야 합니다.")
	if _stock_items(doc):
		for tax in taxes:  # 비용 품목만 있을 때 ERPNext가 "Total"로 바꾼 뒤 되돌리지 않습니다.
			tax.category = "Valuation and Total"


def _check_receipts(doc):
	"""입고 때 원가에 넣은 세금과 청구서의 세금이 다르면 차액이 세금 계정에 남습니다."""
	stock_items = _stock_items(doc)
	receipts = {item.purchase_receipt for item in doc.items if item.purchase_receipt and item.item_code in stock_items}
	if not receipts:
		return
	nondeductible = set(
		frappe.get_all(
			"Purchase Taxes and Charges",
			{"parenttype": "Purchase Receipt", "parent": ("in", receipts), "kr_nondeductible": 1},
			pluck="parent",
		)
	)
	wanted = any(tax.get("kr_nondeductible") for tax in doc.taxes)
	if different := receipts - nondeductible if wanted else nondeductible:
		frappe.throw(
			f"입고 문서와 청구서의 매입세액 불공제 여부가 다릅니다: {', '.join(sorted(different))}. "
			"입고 문서를 취소하고 같은 세금 템플릿으로 다시 만든 뒤 청구하세요."
		)


def expense_nondeductible_vat(gl_entries, doc):
	"""매입세액 불공제분을 부가세대급금에서 품목의 비용 계정으로 옮깁니다.

	ERPNext는 "Valuation and Total" 세금을 재고와 자산의 원가에만 넣습니다.
	비용 품목의 몫은 세금 계정에 남아, 공제받지 못하는 세금이 받을 돈으로 잡힙니다.
	"""
	taxes = {tax.name: tax for tax in doc.taxes if tax.get("kr_nondeductible")}
	if not taxes or doc.is_opening == "Yes":
		return gl_entries

	stock_items = _stock_items(doc) if doc.auto_accounting_for_stock else set()
	# 입고나 재고 업데이트 없이 청구한 자산은 ERPNext가 품목 평가액에만 세금을 더하고 분개에서는 빠뜨립니다.
	in_cost = {
		item.name
		for item in doc.items
		if item.item_code in stock_items and (doc.update_stock or item.pr_detail or not item.is_fixed_asset)
	}
	valued = doc.get_capitalized_valuation_tax() if in_cost else {}
	credited = valued if doc.update_stock else {}  # ERPNext가 이 청구서에서 이미 세금 계정에서 뺀 금액

	def signed(tax):
		return flt(tax.base_tax_amount_after_discount_amount) * (-1 if tax.add_deduct_tax == "Deduct" else 1)

	shares = {}
	for detail in doc.item_wise_tax_details:
		if detail.tax_row in taxes and detail.item_row not in in_cost and flt(detail.amount):
			shares[detail.item_row] = shares.get(detail.item_row, 0) + flt(detail.amount)
	items = [item for item in doc.items if item.name in shares]
	if not items:
		return gl_entries

	# 원가에 들어간 금액은 ERPNext가 품목별로 반올림한 값을 써야 끝수가 맞습니다. 운송비 같은 다른 부대비용은 뺍니다.
	other_costs = sum(amount for name, amount in valued.items() if name not in taxes)
	in_stock = sum(flt(item.item_tax_amount) for item in doc.items if item.name in in_cost) - other_costs
	expense = sum(signed(tax) for tax in taxes.values()) - in_stock
	if not (total := expense + in_stock):
		return gl_entries
	shares[items[-1].name] += expense - sum(shares.values())

	def add(account, side, amount, cost_center, item):
		gl_entries.append(
			doc.get_gl_dict(
				{
					"account": account,
					"against": doc.supplier,
					side: amount,
					f"{side}_in_transaction_currency": amount / flt(doc.conversion_rate or 1),
					"cost_center": cost_center,
					"project": item.get("project") or doc.project,
					"remarks": "매입세액 불공제",
				},
				item=item,
			)
		)

	for item in items:
		add(item.expense_account, "debit", flt(shares[item.name], 2), item.cost_center, item)
	for tax in taxes.values():
		amount = signed(tax) - flt(credited.get(tax.name))
		if not doc.update_stock:  # 입고 문서가 뺄 재고 몫은 남겨 둡니다.
			amount -= in_stock * signed(tax) / total
		if amount := flt(amount, 2):
			add(tax.account_head, "credit", amount, tax.cost_center, tax)
	return gl_entries
