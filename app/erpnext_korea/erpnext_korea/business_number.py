import re

import frappe

WEIGHTS = (1, 3, 7, 1, 3, 7, 1, 3, 5)


def digits(value):
	return re.sub(r"\D", "", value or "")


def local_digits(phone):
	"""+82 10-1234-5678을 01012345678로 바꿉니다."""
	value = digits(phone)
	return "0" + value[2:].lstrip("0") if value.startswith("82") and len(value) >= 11 else value


def is_valid(value):
	"""국세청 사업자등록번호의 검증번호를 확인합니다."""
	n = [int(c) for c in digits(value)]
	if len(n) != 10:
		return False
	total = sum(a * b for a, b in zip(n, WEIGHTS)) + n[8] * 5 // 10
	return (10 - total % 10) % 10 == n[9]


def check_tax_id(doc, method=None):
	"""번호를 000-00-00000 형식으로 맞추고, 잘못된 번호는 저장할 때 알립니다.

	해외 거래처의 세금 번호도 같은 칸에 적으므로 저장은 막지 않습니다. 발행할 때는 막습니다.
	"""
	if not doc.tax_id or not doc.has_value_changed("tax_id"):
		return
	n = digits(doc.tax_id)
	if is_valid(n):
		doc.tax_id = f"{n[:3]}-{n[3:5]}-{n[5:]}"
	elif frappe.db.get_default("country") == "Korea, Republic of":
		frappe.msgprint(
			f"사업자등록번호 {frappe.utils.escape_html(doc.tax_id)}이(가) 올바르지 않습니다. 해외 사업자가 아니면 번호를 확인하세요.",
			indicator="orange",
			alert=True,
		)
