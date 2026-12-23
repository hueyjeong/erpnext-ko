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


BUSINESS_CODES = "\n".join(
	(
		"940100 저술가",
		"940200 화가관련",
		"940301 작곡가",
		"940302 배우",
		"940303 모델",
		"940304 가수",
		"940305 성악가",
		"940306 1인미디어콘텐츠창작자",
		"940500 연예보조",
		"940600 자문·고문",
		"940901 바둑기사",
		"940902 꽃꽂이교사",
		"940903 학원강사",
		"940904 직업운동가",
		"940905 봉사료수취자",
		"940906 보험설계",
		"940907 음료배달",
		"940908 방판·외판",
		"940909 기타인적용역자",
		"940910 다단계판매",
		"940911 기타모집수당",
		"940912 간병인",
		"940913 대리운전",
		"940914 캐디",
		"940915 목욕관리사",
		"940916 행사도우미",
		"940917 심부름용역",
		"940918 퀵서비스",
		"940919 물품배달",
		"940920 학습지방문강사",
		"940921 교육교구방문강사",
		"940922 대여제품방문점검원",
		"940923 대출모집인",
		"940924 신용카드회원모집인",
		"940925 방과후강사",
		"940926 소프트웨어프리랜서",
		"940927 관광통역안내사",
		"940928 어린이통학버스기사",
		"940929 중고자동차판매원",
	)
)


LEAVE_CODES = "\n".join(
	(
		"",
		"11 개인사정으로 인한 자진퇴사",
		"12 사업장 이전, 근로조건변동, 임금체불 등으로 자진퇴사",
		"22 폐업·도산",
		"23 경영상 필요 및 회사불황으로 인원감축 등에 의한 퇴사",
		"26 근로자의 귀책사유에 의한 징계해고·권고사직",
		"31 정년",
		"32 계약만료, 공사종료",
		"41 고용보험 비적용, 이중 고용",
	)
)


def update_payroll_fields():
	"""새 버전에서 늘어난 급여 칸을 만듭니다."""
	if "hrms" in frappe.get_installed_apps():
		create_payroll_fields()


def create_payroll_fields():
	"""급여 계산에 쓰는 칸입니다. 급여 앱이 설치된 사이트에만 만듭니다."""
	base = {"depends_on": "eval:doc.kr_income_type=='근로소득 (4대보험)'"}
	employee = [
		{"fieldname": "kr_payroll_section", "label": "한국 급여", "fieldtype": "Section Break", "insert_after": "payroll_cost_center"},
		{"fieldname": "kr_income_type", "label": "소득 구분", "fieldtype": "Select", "options": "근로소득 (4대보험)\n사업소득 (프리랜서)\n계산 안 함", "default": "근로소득 (4대보험)"},
		{"fieldname": "kr_business_code", "label": "업종", "fieldtype": "Select", "options": BUSINESS_CODES, "default": "940909 기타인적용역자", "depends_on": "eval:doc.kr_income_type=='사업소득 (프리랜서)'", "description": "원천징수 세율과 간이지급명세서에 씁니다."},
		{"fieldname": "kr_resident_number", "label": "주민등록번호", "fieldtype": "Password", "no_copy": 1, "description": "신고 파일을 만들 때만 씁니다. 암호화해 저장하고 화면에는 표시하지 않습니다."},
		{"fieldname": "kr_family_count", "label": "공제대상 가족 수 (본인 포함)", "fieldtype": "Int", "default": "1", **base},
		{"fieldname": "kr_child_count", "label": "8세 이상 20세 이하 자녀 수", "fieldtype": "Int", **base},
		{"fieldname": "kr_tax_percent", "label": "원천징수 비율 (%)", "fieldtype": "Select", "options": "80\n100\n120", "default": "100", **base},
		{"fieldname": "kr_payroll_column", "fieldtype": "Column Break"},
		{"fieldname": "kr_pension_base", "label": "국민연금 기준소득월액", "fieldtype": "Currency", "description": "공단이 결정한 금액입니다. 비워 두면 급여 체계의 월 과세 급여로 계산합니다. 상여와 연장수당은 넣지 않습니다.", **base},
		{"fieldname": "kr_health_base", "label": "건강보험 보수월액", "fieldtype": "Currency", "description": "공단에 신고한 금액입니다. 비워 두면 급여 체계의 월 과세 급여로 계산합니다. 상여와 연장수당은 넣지 않습니다.", **base},
		{"fieldname": "kr_no_pension", "label": "국민연금 제외", "fieldtype": "Check", "description": "만 60세가 지나면 선택하지 않아도 공제하지 않습니다.", **base},
		{"fieldname": "kr_pension_from_join", "label": "국민연금을 입사한 달부터 납부", "fieldtype": "Check", "description": "월 중간에 입사하면 다음 달부터 냅니다. 본인이 희망할 때만 선택합니다.", **base},
		{"fieldname": "kr_pension_continued", "label": "국민연금 임의계속가입 (만 60세 이상)", "fieldtype": "Check", **base},
		{"fieldname": "kr_no_health", "label": "건강보험 제외", "fieldtype": "Check", **base},
		{"fieldname": "kr_no_employment", "label": "고용보험 제외", "fieldtype": "Check", "description": "예: 대표이사와 등기임원", **base},
		{"fieldname": "kr_no_accident", "label": "산재보험 제외", "fieldtype": "Check", "description": "예: 대표이사", **base},
		{"fieldname": "kr_monthly_hours", "label": "월 통상임금 산정 시간", "fieldtype": "Float", "default": "209", "description": "주 40시간 근무에 유급 주휴 8시간을 더하면 209시간입니다.", **base},
		{"fieldname": "kr_filing_section", "label": "4대보험 취득·상실 신고", "fieldtype": "Section Break", "collapsible": 1, **base},
		{"fieldname": "kr_job_code", "label": "직종 코드 (3자리)", "fieldtype": "Data", "description": "고용·산재보험 신고에 쓰는 한국고용직업분류 소분류입니다. 예: 026 경영지원 사무원"},
		{"fieldname": "kr_weekly_hours", "label": "주 소정근로시간", "fieldtype": "Float", "default": "40"},
		{"fieldname": "kr_is_ceo", "label": "대표자", "fieldtype": "Check"},
		{"fieldname": "kr_filing_column", "fieldtype": "Column Break"},
		{"fieldname": "kr_leave_code", "label": "상실사유", "fieldtype": "Select", "options": LEAVE_CODES, "description": "퇴사하는 직원만 고릅니다. 실업급여 수급에 영향을 주므로 사실대로 고르세요."},
	]
	for before, field in zip(employee, employee[1:]):
		field.setdefault("insert_after", before["fieldname"])
	create_custom_fields(
		{
			"Employee": employee,
			"Company": [
				{"fieldname": "kr_insurance_section", "label": "4대보험 회사 부담률", "fieldtype": "Section Break", "insert_after": "default_payroll_payable_account"},
				{"fieldname": "kr_employment_stability_rate", "label": "고용안정·직업능력개발 (%)", "fieldtype": "Percent", "precision": "4", "default": "0.25", "insert_after": "kr_insurance_section", "description": "150명 미만 0.25, 150명 이상 우선지원 기업 0.45, 150~999명 0.65, 1,000명 이상 0.85"},
				{"fieldname": "kr_under_five", "label": "상시 근로자 5명 미만", "fieldtype": "Check", "insert_after": "kr_accident_rate", "description": "연장·야간·휴일근로에 가산수당을 더하지 않고 일한 시간만큼만 계산합니다."},
				{"fieldname": "kr_accident_rate", "label": "산재보험료율 (%)", "fieldtype": "Percent", "precision": "4", "insert_after": "kr_employment_stability_rate", "description": "근로복지공단이 통지한 업종별 요율에 출퇴근재해 요율 등을 더한 값을 입력합니다."},
				{"fieldname": "kr_filing_section", "label": "급여 신고 정보", "fieldtype": "Section Break", "insert_after": "kr_under_five", "collapsible": 1},
				{"fieldname": "kr_tax_office", "label": "관할 세무서 코드 (3자리)", "fieldtype": "Data", "insert_after": "kr_filing_section"},
				{"fieldname": "kr_hometax_id", "label": "홈택스 아이디", "fieldtype": "Data", "insert_after": "kr_tax_office"},
				{"fieldname": "kr_filing_number", "label": "법인등록번호", "fieldtype": "Password", "insert_after": "kr_hometax_id", "no_copy": 1, "description": "개인사업자는 대표자의 주민등록번호를 입력합니다. 암호화해 저장합니다."},
				{"fieldname": "kr_filing_column", "fieldtype": "Column Break", "insert_after": "kr_filing_number"},
				{"fieldname": "kr_filing_department", "label": "신고 담당 부서", "fieldtype": "Data", "insert_after": "kr_filing_column"},
				{"fieldname": "kr_filing_person", "label": "신고 담당자", "fieldtype": "Data", "insert_after": "kr_filing_department"},
				{"fieldname": "kr_filing_phone", "label": "담당자 전화번호", "fieldtype": "Data", "insert_after": "kr_filing_person"},
			],
			"Salary Slip": [
				{"fieldname": "kr_bonus_months", "label": "상여 지급대상기간 (개월)", "fieldtype": "Int", "insert_after": "posting_date", "description": "분기 상여 3, 반기 상여 6처럼 정해진 기간이 있을 때만 입력합니다. 비우면 올해 1월부터(이미 상여를 받았으면 그다음 달부터) 계산합니다."},
				{"fieldname": "kr_manual_deductions", "label": "세금과 보험료 직접 입력", "fieldtype": "Check", "insert_after": "kr_bonus_months", "description": "자동 계산을 멈추고 입력한 공제 항목과 회사 부담금을 그대로 씁니다. 보험료 환급은 음수로 입력합니다."},
				{"fieldname": "kr_prior_section", "label": "시스템 도입 전 급여 (상여 세액 계산)", "fieldtype": "Section Break", "insert_after": "total_in_words", "collapsible": 1, "collapsible_depends_on": "kr_prior_months", "depends_on": "eval:doc.kr_bonus_pay"},
				{"fieldname": "kr_prior_months", "label": "급여명세서가 없는 달 수", "fieldtype": "Int", "insert_after": "kr_prior_section", "description": "상여의 지급대상기간에 들어가지만 이 시스템에 급여명세서가 없는 달의 수입니다."},
				{"fieldname": "kr_prior_pay", "label": "그 기간의 과세 급여 합계", "fieldtype": "Currency", "insert_after": "kr_prior_months"},
				{"fieldname": "kr_prior_tax", "label": "그 기간에 뗀 소득세 합계", "fieldtype": "Currency", "insert_after": "kr_prior_pay"},
				{"fieldname": "kr_overtime_note", "label": "연장·야간·휴일수당 계산식", "fieldtype": "Small Text", "insert_after": "earnings", "read_only": 1, "no_copy": 1, "depends_on": "kr_overtime_note"},
				{"fieldname": "kr_income_type", "label": "소득 구분", "fieldtype": "Data", "insert_after": "kr_calculation_note", "read_only": 1, "no_copy": 1, "description": "이 급여를 계산할 때의 소득 구분입니다."},
				{"fieldname": "kr_business_code", "label": "업종", "fieldtype": "Data", "insert_after": "kr_income_type", "read_only": 1, "no_copy": 1, "depends_on": "kr_business_code"},
				{"fieldname": "kr_taxable_pay", "label": "과세 급여 (상여 제외)", "fieldtype": "Currency", "insert_after": "gross_pay", "read_only": 1, "no_copy": 1},
				{"fieldname": "kr_bonus_pay", "label": "과세 상여", "fieldtype": "Currency", "insert_after": "kr_taxable_pay", "read_only": 1, "no_copy": 1},
				{"fieldname": "kr_calculation_note", "label": "수당 계산 방법", "fieldtype": "Small Text", "insert_after": "kr_overtime_note", "allow_on_submit": 1, "description": "임금명세서에 더 적을 계산 방법입니다. 연장·야간·휴일근로 문서로 넣은 수당은 자동으로 표시됩니다."},
			],
			"Salary Component": [
				{"fieldname": "kr_nontaxable_limit", "label": "월 비과세 한도", "fieldtype": "Currency", "insert_after": "is_tax_applicable", "depends_on": "eval:doc.type=='Earning'", "description": "한도까지는 비과세, 넘는 금액은 과세합니다. 예: 식대 200,000원"},
				{"fieldname": "kr_bonus", "label": "상여", "fieldtype": "Check", "insert_after": "kr_nontaxable_limit", "depends_on": "eval:doc.type=='Earning'", "description": "소득세를 지급대상기간의 월평균 급여로 계산합니다."},
				{"fieldname": "kr_ordinary_wage", "label": "통상임금에 포함", "fieldtype": "Check", "insert_after": "kr_bonus", "depends_on": "eval:doc.type=='Earning'", "description": "연장·야간·휴일수당의 시급을 계산할 때 더합니다. 정기적, 일률적으로 주는 임금이 해당합니다."},
				{"fieldname": "kr_leave_pay", "label": "연차수당", "fieldtype": "Check", "insert_after": "kr_ordinary_wage", "depends_on": "eval:doc.type=='Earning'", "description": "퇴직금을 계산할 때 3개월 임금에서 빼고 따로 입력받습니다."},
				{"fieldname": "kr_not_wage", "label": "평균임금에서 제외", "fieldtype": "Check", "insert_after": "kr_leave_pay", "depends_on": "eval:doc.type=='Earning'", "description": "자가운전보조금처럼 실제 쓴 비용을 돌려주는 항목입니다. 퇴직금 계산에서 뺍니다."},
			],
		}
	)


RATES = (
	{"valid_from": "2026-01-01", "pension_rate": 4.75, "pension_min": 400000, "pension_max": 6370000, "care_rate": 0.9448},
	{"valid_from": "2026-07-01", "pension_rate": 4.75, "pension_min": 410000, "pension_max": 6590000, "care_rate": 0.9448},
	{
		"valid_from": "2027-01-01", "pension_rate": 5, "pension_min": 410000, "pension_max": 6590000, "care_rate": 0.9994,
		"note": "고용보험을 1.0%로 올리는 개정안이 예고되어 있습니다(2026년 12월 기준 공포 전). 공포되면 0.9를 1.0으로 고치세요. 건강보험료 상한과 하한은 2026년 값이므로 새 고시를 확인하세요.",
	},
)  # fmt: skip


def add_insurance_rates():
	for rate in RATES:
		if not frappe.db.exists("Korea Insurance Rate", {"valid_from": rate["valid_from"]}):
			common = {"health_rate": 3.595, "health_min": 10080, "health_max": 4591740, "employment_rate": 0.9}
			frappe.get_doc({"doctype": "Korea Insurance Rate", **common, **rate}).insert(ignore_permissions=True)


def translate_names():
	"""이름을 고르는 칸에도 번역한 이름을 표시합니다. 저장되는 값은 그대로입니다."""
	for doctype in ("Print Format", "Print Style", "Letter Head", "Account Category", "Financial Report Template"):
		make_property_setter(doctype, None, "translated_doctype", 1, "Check", for_doctype=True)


def after_install():
	from erpnext.accounts.doctype.financial_report_template.financial_report_template import _sync_templates_for

	from erpnext_korea import payroll

	create_fields()
	_sync_templates_for("erpnext_korea")
	translate_names()
	add_insurance_rates()
	payroll.setup()
	if not frappe.db.exists("Address Template", KOREA):
		frappe.get_doc(doctype="Address Template", country=KOREA, template=ADDRESS_TEMPLATE).insert()
	frappe.db.set_value("Language", "ko", "enabled", 1)
	# 원화를 소수점 없이 표시합니다. 외화는 통화별 자릿수를 따릅니다.
	frappe.db.set_single_value("System Settings", "use_number_format_from_currency", 1)
	frappe.db.set_default("use_number_format_from_currency", 1)
	for doctype, print_format in {"Delivery Note": "거래명세서", "Quotation": "견적서", "Purchase Order": "발주서", "Sales Invoice": "청구서"}.items():
		make_property_setter(doctype, None, "default_print_format", print_format, "Data", for_doctype=True)
