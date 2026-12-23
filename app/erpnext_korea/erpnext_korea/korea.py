"""한국에서 쓸 때 어색하거나 깨지는 기본 동작을 고칩니다."""

import base64
import mimetypes
import re

import frappe

HANGUL = re.compile(r"[가-힣]")
BOM = b"\xef\xbb\xbf"


SURNAMES = set(
	"김 이 박 최 정 강 조 윤 장 임 한 오 서 신 권 황 안 송 전 홍 유 고 문 양 손 배 백 허 남 심 노 하 곽 성 차 주 우 구 나 민 류 진 지 엄 채 원 천 방 공 현 함 변 "
	"염 여 추 도 소 석 선 설 마 길 연 위 표 명 기 반 라 왕 금 옥 육 인 맹 제 모 탁 국 어 은 편 용 예 봉 사 부 황보 남궁 선우 제갈 사공 서문 독고 동방".split()
)


def join_korean_name(doc, method=None):
	"""ERPNext는 이름과 성을 "길동 홍" 순서로 붙입니다. 한글 성명은 "홍길동"으로 합쳐 이름 칸에 저장합니다.

	"홍 길동"처럼 한 칸에 띄어 쓴 이름은 ERPNext가 앞을 이름, 뒤를 성으로 나누므로 성씨를 보고 순서를 정합니다.
	성씨로 판단할 수 없는 상호("삼성 전자")나 애매한 이름은 원래 값을 그대로 둡니다.
	"""
	first, last = (doc.first_name or "").strip(), (doc.last_name or "").strip()
	if not (HANGUL.search(first) and HANGUL.search(last)) or doc.get("middle_name") or " " in first + last:
		return
	first_is_surname, last_is_surname = first in SURNAMES, last in SURNAMES
	if first_is_surname == last_is_surname:
		return
	if first_is_surname:
		doc.first_name = first + last
	else:
		doc.first_name = first if len(first) > 2 and first.startswith(last) else last + first
	doc.last_name = None


def add_csv_bom(response, request=None):
	"""엑셀은 BOM이 없는 UTF-8 CSV의 한글을 깨뜨립니다."""
	if response.mimetype != "text/csv" or response.direct_passthrough or response.is_streamed:
		return
	if request and request.path.endswith("download_file"):  # 첨부 파일은 원본 그대로 내려받습니다.
		return
	data = response.get_data()
	if not data.isascii() and not data.startswith(BOM):
		response.set_data(BOM + data)


@frappe.whitelist()
def get_boot_translations(lang: str | None = None, v: str | None = None):
	from frappe.translate import get_all_translations

	return get_all_translations(lang or frappe.local.lang)


def after_setup_wizard(args=None):
	"""부가세 끝수는 사사오입으로 계산합니다. 설치 마법사의 기본값은 2.5를 2로 만드는 은행가 반올림입니다."""
	if frappe.db.get_single_value("System Settings", "country") == "Korea, Republic of":
		frappe.db.set_single_value("System Settings", "rounding_method", "Commercial Rounding")


REPORT_TEMPLATES = {"Profit and Loss Statement": "한국식 손익계산서", "Balance Sheet": "한국식 재무상태표"}


def add_boot_info(bootinfo):
	"""한국 계정과목표를 쓰는 회사에서는 손익계산서와 재무상태표를 열 때 한국식 양식을 먼저 고릅니다."""
	company = frappe.defaults.get_user_default("Company")
	if company and frappe.db.exists("Account", {"company": company, "account_name": "판매비와관리비", "is_group": 1}):
		names = frappe.get_all("Financial Report Template", {"name": ("in", list(REPORT_TEMPLATES.values())), "disabled": 0}, pluck="name")
		bootinfo.default_report_templates = {report: name for report, name in REPORT_TEMPLATES.items() if name in names}


def setup_company(doc, method=None):
	if doc.country != "Korea, Republic of":
		return
	set_transfer_account(doc)
	if doc.flags.in_insert:
		set_party_accounts(doc)
		if "hrms" in frappe.get_installed_apps():
			from erpnext_korea.payroll import set_accounts

			set_accounts(doc.name, doc)


def set_transfer_account(doc):
	"""계좌이체로 받거나 낼 때 기본 예금 계정이 채워지게 합니다. ERPNext는 현금만 채웁니다."""
	if not doc.default_bank_account:
		return
	for name in {"Wire Transfer", "송금", frappe._("Wire Transfer", "ko")}:  # 송금은 이전 번역입니다.
		key = {"parent": name, "parenttype": "Mode of Payment", "parentfield": "accounts", "company": doc.name}
		if frappe.db.exists("Mode of Payment", name) and not frappe.db.exists("Mode of Payment Account", key):
			# 결제수단 문서를 저장하면 다른 회사의 계정까지 검사해, 그쪽 문제로 회사를 만들지 못할 수 있습니다.
			frappe.get_doc(doctype="Mode of Payment Account", default_account=doc.default_bank_account, **key).insert(ignore_permissions=True)


def set_party_accounts(doc):
	"""미리 받거나 낸 돈을 외상매출금과 외상매입금에서 빼지 않고 선수금과 선급금으로 기록합니다."""
	find = lambda name: frappe.db.get_value("Account", {"company": doc.name, "account_name": name, "is_group": 0})  # noqa: E731
	received, paid = find("선수금"), find("선급금")
	receivable, payable = find("외상매출금"), find("외상매입금")
	if not (received and paid and receivable and payable):
		return
	frappe.db.set_value("Account", received, "account_type", "Receivable")
	frappe.db.set_value("Account", paid, "account_type", "Payable")
	doc.db_set(
		{
			"book_advance_payments_in_separate_party_account": 1,
			"default_advance_received_account": received,
			"default_advance_paid_account": paid,
			# ERPNext는 같은 유형의 계정 중 하나를 고르므로, 다른 회사를 복사하면 선급금이 기본값이 될 수 있습니다.
			"default_receivable_account": receivable,
			"default_payable_account": payable,
			"default_inventory_account": find("상품") or doc.default_inventory_account,
		}
	)


def seal_image(company):
	"""비공개 파일도 PDF에 나오도록 직인을 문서 안에 넣습니다."""
	url = frappe.get_cached_value("Company", company, "kr_seal")
	name = url and frappe.db.exists("File", {"file_url": url})
	kind = mimetypes.guess_type(url or "")[0]
	if not name or kind not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
		return ""
	try:
		content = frappe.get_doc("File", name).get_content()
	except OSError:
		frappe.log_error("직인 파일을 읽지 못했습니다.", reference_doctype="Company", reference_name=company)
		return ""
	content = content.encode() if isinstance(content, str) else content
	return f"data:{kind};base64,{base64.b64encode(content).decode()}"
