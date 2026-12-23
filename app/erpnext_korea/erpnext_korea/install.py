import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

# 거래명세서와 세금계산서의 필수 기재 항목. 사업자등록번호는 기본 필드(tax_id)를 씁니다.
BUSINESS_FIELDS = [
	{"fieldname": "kr_ceo_name", "label": "대표자명", "fieldtype": "Data"},
	{"fieldname": "kr_business_type", "label": "업태", "fieldtype": "Data"},
	{"fieldname": "kr_business_item", "label": "종목", "fieldtype": "Data"},
]

KOREA = "Korea, Republic of"
ADDRESS_TEMPLATE = """{% if pincode %}({{ pincode }}) {% endif %}{% if state %}{{ state }} {% endif %}{% if city %}{{ city }} {% endif %}{{ address_line1 }}{% if address_line2 %}<br>{{ address_line2 }}{% endif %}
{% if phone %}<br>전화: {{ phone }}{% endif %}{% if fax %}<br>팩스: {{ fax }}{% endif %}{% if email_id %}<br>이메일: {{ email_id }}{% endif %}"""


def create_fields():
	fields = {}
	for doctype in ("Company", "Customer", "Supplier"):
		previous, fields[doctype] = "tax_id", []
		for field in BUSINESS_FIELDS:
			fields[doctype].append({**field, "insert_after": previous})
			previous = field["fieldname"]
	create_custom_fields(fields)


def after_install():
	create_fields()
	if not frappe.db.exists("Address Template", KOREA):
		frappe.get_doc(doctype="Address Template", country=KOREA, template=ADDRESS_TEMPLATE).insert()
	frappe.db.set_value("Language", "ko", "enabled", 1)
	# 원화를 소수점 없이 표시합니다. 외화는 통화별 자릿수를 따릅니다.
	frappe.db.set_single_value("System Settings", "use_number_format_from_currency", 1)
	frappe.db.set_default("use_number_format_from_currency", 1)
	for doctype, print_format in {"Delivery Note": "거래명세서", "Quotation": "견적서", "Purchase Order": "발주서", "Sales Invoice": "청구서"}.items():
		make_property_setter(doctype, None, "default_print_format", print_format, "Data", for_doctype=True)
