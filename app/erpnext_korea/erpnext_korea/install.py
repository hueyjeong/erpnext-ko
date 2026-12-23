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

# 부가세 합계표는 전자 발급분과 그 외를 나눠 적으므로 청구서마다 증빙 종류를 기록합니다.
TAX_DOCUMENT_FIELD = {
	"fieldname": "kr_tax_document",
	"label": "증빙 종류",
	"fieldtype": "Select",
	"options": "\n전자(세금)계산서\n종이(세금)계산서\n신용카드\n현금영수증\n기타",
	"description": "부가세 합계표에 쓰입니다. ERPNext에서 전자세금계산서를 발행하면 자동으로 채워집니다.",
	"allow_on_submit": 1,
	"no_copy": 1,
	"in_standard_filter": 1,
}


def create_fields():
	fields = {
		"Sales Invoice": [{**TAX_DOCUMENT_FIELD, "insert_after": "due_date"}],
		"Purchase Invoice": [
			{
				**TAX_DOCUMENT_FIELD,
				"insert_after": "bill_date",
				"description": "부가세 합계표에 쓰입니다. 공급업체에서 받은 증빙을 고르세요.",
			},
			{
				"fieldname": "kr_purchase_tax_invoice",
				"label": "매입 세금계산서",
				"fieldtype": "Link",
				"options": "Korea Purchase Tax Invoice",
				"insert_after": "kr_tax_document",
				"read_only": 1,
				"no_copy": 1,
				"allow_on_submit": 1,
				"depends_on": "kr_purchase_tax_invoice",
			},
		],
		"Notification": [
			{
				"fieldname": "kr_alimtalk_template",
				"label": "알림톡 템플릿",
				"fieldtype": "Link",
				"options": "Korea Alimtalk Template",
				"insert_after": "channel",
				"depends_on": "eval:doc.channel=='SMS'",
				"link_filters": '[["Korea Alimtalk Template","status","=","승인"]]',
				"description": "선택하면 문자 대신 카카오 알림톡으로 보냅니다. 아래 메시지 대신 승인받은 문구를 씁니다.",
			}
		],
		"Purchase Taxes and Charges": [
			{
				"fieldname": "kr_nondeductible",
				"label": "매입세액 불공제",
				"fieldtype": "Check",
				"insert_after": "category",
				"description": "공제받지 못하는 부가세입니다. 부가세대급금이 아니라 품목의 비용이나 원가에 넣습니다.",
			}
		],
	}
	for doctype in ("Company", "Customer", "Supplier"):
		previous, fields[doctype] = "tax_id", []
		for field in BUSINESS_FIELDS:
			fields[doctype].append({**field, "insert_after": previous})
			previous = field["fieldname"]
	fields["Company"].append(
		{
			"fieldname": "kr_seal",
			"label": "직인",
			"fieldtype": "Attach Image",
			"insert_after": "kr_business_item",
			"description": "거래명세서, 견적서, 발주서, 청구서의 대표자명 옆에 찍힙니다. 배경이 투명한 PNG를 권장합니다.",
		}
	)
	for doctype in ("Customer", "Supplier"):
		fields[doctype] += [
			{"fieldname": "kr_business_status", "label": "사업자등록 상태", "fieldtype": "Data", "insert_after": "kr_business_item", "read_only": 1, "no_copy": 1, "depends_on": "kr_business_status"},
			{"fieldname": "kr_business_status_date", "label": "상태 확인일", "fieldtype": "Date", "insert_after": "kr_business_status", "read_only": 1, "no_copy": 1, "depends_on": "kr_business_status"},
		]
	create_custom_fields(fields)


def translate_names():
	"""이름을 고르는 칸에도 번역한 이름을 표시합니다. 저장되는 값은 그대로입니다."""
	for doctype in ("Print Format", "Print Style", "Letter Head", "Account Category", "Financial Report Template"):
		make_property_setter(doctype, None, "translated_doctype", 1, "Check", for_doctype=True)


def after_install():
	from erpnext.accounts.doctype.financial_report_template.financial_report_template import _sync_templates_for

	create_fields()
	_sync_templates_for("erpnext_korea")
	translate_names()
	if not frappe.db.exists("Address Template", KOREA):
		frappe.get_doc(doctype="Address Template", country=KOREA, template=ADDRESS_TEMPLATE).insert()
	frappe.db.set_value("Language", "ko", "enabled", 1)
	# 원화를 소수점 없이 표시합니다. 외화는 통화별 자릿수를 따릅니다.
	frappe.db.set_single_value("System Settings", "use_number_format_from_currency", 1)
	frappe.db.set_default("use_number_format_from_currency", 1)
	for doctype, print_format in {"Delivery Note": "거래명세서", "Quotation": "견적서", "Purchase Order": "발주서", "Sales Invoice": "청구서"}.items():
		make_property_setter(doctype, None, "default_print_format", print_format, "Data", for_doctype=True)
