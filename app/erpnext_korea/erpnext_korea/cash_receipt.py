"""매출 청구서를 현금영수증으로 발행하고 취소합니다. 볼타를 사용합니다."""

import re

import frappe
from frappe.utils import cint, flt

from erpnext_korea import tax_invoice
from erpnext_korea.business_number import digits, is_valid
from erpnext_korea.collect import BoltaError, _bolta_settings, _call

DOCTYPE = "Korea Cash Receipt"
PENDING = ("발행 요청", "확인 필요", "전송 중")
CLOSED = ("발행 실패", "취소 완료")
SELF, DEDUCTION, PROOF_PHONE, PROOF_BUSINESS = "자진발급", "소득공제 (휴대폰)", "지출증빙 (휴대폰)", "지출증빙 (사업자등록번호)"
LIMIT = 999_999_999




def active_receipt(sales_invoice, test_mode, for_update=False):
	filters = {"sales_invoice": sales_invoice, "is_test": cint(test_mode), "status": ("not in", CLOSED)}
	return frappe.db.get_value(DOCTYPE, filters, ["name", "status"], as_dict=True, for_update=for_update)


@frappe.whitelist()
def get_state(sales_invoice: str):
	invoice = frappe.get_doc("Sales Invoice", sales_invoice)
	invoice.check_permission("read")
	settings = tax_invoice._settings(invoice.company)
	state = (
		frappe.db.get_value(DOCTYPE, {"sales_invoice": sales_invoice}, ["name", "status", "is_test"], order_by="creation desc", as_dict=True)
		or frappe._dict()
	)
	state.can_issue = bool(
		settings
		and settings.provider == "볼타"
		and invoice.docstatus == 1
		and not (invoice.is_return or invoice.is_debit_note)
		and invoice.has_permission("submit")
		and not active_receipt(sales_invoice, settings.test_mode)
		and not tax_invoice._blocks_issue(sales_invoice, settings.test_mode)
	)
	return state


def _recipient(kind, number):
	"""볼타에 보낼 수취인 정보와, 기록에 남길 가린 번호입니다."""
	value = digits(number)
	if kind == SELF:
		return {"type": "SELF"}, None
	if kind == PROOF_BUSINESS:
		if not is_valid(value):
			frappe.throw("사업자등록번호를 확인하세요.")
		return {"type": "BUSINESS_REGISTRATION_NUMBER", "value": value}, f"{value[:3]}-{value[3:5]}-{value[5:]}"
	if kind not in (DEDUCTION, PROOF_PHONE):
		frappe.throw("발급 유형을 선택하세요.")
	if not re.fullmatch(r"010\d{8}", value):
		frappe.throw("010으로 시작하는 휴대폰 번호 11자리를 입력하세요.")
	purpose = "INCOME_DEDUCTION" if kind == DEDUCTION else "EXPENSE_PROOF"
	return {"type": "PHONE", "value": value, "purpose": purpose}, f"010-****-{value[-4:]}"


def _amounts(invoice):
	if invoice.docstatus != 1 or invoice.is_return or invoice.is_debit_note:
		frappe.throw("확정한 매출 청구서만 발행할 수 있습니다.")
	if invoice.currency != "KRW":
		frappe.throw("원화 청구서만 발행할 수 있습니다.")
	taxes = tax_invoice.item_taxes(invoice)
	exempt = sum(
		flt(row.net_amount) for row in invoice.items if tax_invoice._tax_kind(row, round(taxes.get(row.name, 0)), invoice) == "면세"
	)
	whole = tax_invoice._whole
	amounts = {
		"supply": whole(invoice.net_total - exempt, "공급가액"),
		"tax": whole(invoice.total_taxes_and_charges, "부가세"),
		"exempt": whole(exempt, "면세금액"),
	}
	total = sum(amounts.values())
	if total != whole(invoice.grand_total, "합계금액") or not 0 < total <= LIMIT:
		frappe.throw("발행할 수 없는 금액입니다. 청구서 합계를 확인하세요.")
	return {**amounts, "total": total}


def _issuer(company):
	issuer = {
		"businessRegistrationNumber": digits(company.tax_id),
		"organizationName": (company.company_name or "")[:20],
		"representativeName": (company.kr_ceo_name or "")[:10],
		"telephone": company.phone_no,
	}
	for key, label in (("businessRegistrationNumber", "사업자등록번호"), ("representativeName", "대표자명"), ("telephone", "전화번호")):
		if not issuer[key]:
			frappe.throw(f"회사의 {label}을(를) 입력하세요.")
	return issuer


@frappe.whitelist()
def preview(sales_invoice: str):
	invoice = frappe.get_doc("Sales Invoice", sales_invoice)
	invoice.check_permission("submit")
	customer = frappe.get_doc("Customer", invoice.customer)
	return {
		**_amounts(invoice),
		"test_mode": cint(_bolta_settings(invoice.company).test_mode),
		"outstanding": flt(invoice.outstanding_amount),
		"phone": invoice.contact_mobile or customer.mobile_no,
		"tax_id": customer.tax_id,
	}


@frappe.whitelist(methods=["POST"])
def issue(sales_invoice: str, test_mode: int, kind: str, number: str | None = None):
	invoice = frappe.get_doc("Sales Invoice", sales_invoice, for_update=True)
	invoice.check_permission("submit")
	settings = _bolta_settings(invoice.company)
	if cint(test_mode) != cint(settings.test_mode):
		frappe.throw("확인한 뒤에 테스트/운영 환경이 바뀌었습니다. 화면을 새로 고친 뒤 다시 발행하세요.")
	if existing := active_receipt(sales_invoice, settings.test_mode, for_update=True):
		frappe.throw(f"이미 발행한 현금영수증이 있습니다: {existing.name} ({existing.status})")
	if existing := tax_invoice._blocks_issue(sales_invoice, settings.test_mode, for_update=True):
		frappe.throw(f"전자세금계산서 {existing.name}을(를) 발행한 청구서에는 현금영수증을 발행할 수 없습니다.")

	recipient, masked = _recipient(kind, number)
	amounts = _amounts(invoice)
	company = frappe.get_doc("Company", invoice.company)
	address = frappe.utils.strip_html((invoice.company_address_display or "").replace("<br>", " "))
	if not (address := " ".join(address.split())[:512]):
		frappe.throw("청구서에 회사 주소가 없습니다. 회사 주소를 등록하고 청구서에 지정하세요.")
	name = invoice.items[0].item_name
	body = {
		"itemName": f"{name[:80]} 외 {len(invoice.items) - 1}건" if len(invoice.items) > 1 else name[:100],
		"issuer": {**_issuer(company), "address": address},
		"recipient": recipient,
		"amount": {"supplyAmount": amounts["supply"], "vatAmount": amounts["tax"], "taxFreeAmount": amounts["exempt"]},
	}
	doc = frappe.get_doc(
		doctype=DOCTYPE,
		sales_invoice=invoice.name,
		company=invoice.company,
		customer=invoice.customer,
		status="발행 요청",
		is_test=settings.test_mode,
		receipt_type=kind,
		recipient=masked,
		supply_amount=amounts["supply"],
		tax_amount=amounts["tax"],
		exempt_amount=amounts["exempt"],
		total_amount=amounts["total"],
	).insert(ignore_permissions=True)
	# 전송 중에 서버가 멈춰도 발행 여부를 추적할 수 있도록 기록을 먼저 저장하고 잠급니다.
	frappe.db.commit()
	doc = frappe.get_doc(DOCTYPE, doc.name, for_update=True)
	return _save(doc, _send(settings, "/cashReceipts", doc.name, "전송 중", "발행 실패", json=body))


def _send(settings, path, reference, accepted, rejected, **kwargs):
	try:
		result = _call(settings, "POST", path, headers={"Bolta-Client-Reference-Id": reference}, **kwargs)
	except BoltaError as e:
		if e.status and e.status < 500:  # 볼타가 접수를 거절한 것이 확실합니다.
			return {"status": rejected, "message": str(e)}
		return {"status": "취소 중" if accepted == "취소 중" else "확인 필요", "message": f"접수됐는지 확인하지 못했습니다. 10분 뒤 상태를 확인하세요. {e}"}
	values = {"status": accepted, "message": ""}
	if accepted == "전송 중":
		values["external_key"] = result["issuanceKey"]
	return values


def _save(doc, values):
	doc.db_set({k: v for k, v in values.items() if v is not None})
	if not doc.is_test and doc.status in ("발행 완료", "취소 완료"):
		document = "현금영수증" if doc.status == "발행 완료" else ""
		frappe.db.set_value("Sales Invoice", doc.sales_invoice, "kr_tax_document", document, update_modified=False)
	frappe.db.commit()
	return {"name": doc.name, "status": doc.status, "message": doc.message}


def _get(name):
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	settings = _bolta_settings(doc.company)
	if cint(settings.test_mode) != cint(doc.is_test):
		frappe.throw(f"{doc.name}을(를) 발행한 환경이 현재 설정과 다릅니다.")
	return doc, settings


@frappe.whitelist(methods=["POST"])
def cancel(name: str):
	"""볼타는 전액 취소만 지원합니다. 일부 반품이면 취소한 뒤 남은 금액으로 다시 발행합니다."""
	doc, settings = _get(name)
	frappe.get_doc("Sales Invoice", doc.sales_invoice).check_permission("submit")
	if doc.status != "발행 완료":
		frappe.throw("발행이 끝난 현금영수증만 취소할 수 있습니다.")
	doc.db_set({"status": "취소 중", "cancel_count": cint(doc.cancel_count) + 1})
	frappe.db.commit()
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	reference = f"{doc.name}-C{doc.cancel_count}"
	return _save(doc, _send(settings, f"/cashReceipts/{doc.external_key}/cancellation", reference, "취소 중", "발행 완료"))


@frappe.whitelist(methods=["POST"])
def refresh(name: str):
	frappe.get_doc("Sales Invoice", frappe.db.get_value(DOCTYPE, name, "sales_invoice")).check_permission("submit")
	return _refresh(name)


def _refresh(name):
	doc, settings = _get(name)
	cancelling = doc.status == "취소 중"
	if not cancelling and doc.status not in PENDING:
		return {"name": doc.name, "status": doc.status, "message": doc.message}
	reference = f"{doc.name}-C{doc.cancel_count}" if cancelling else doc.name
	try:
		result = _call(settings, "GET", "/cashReceipts/status", params={"clientReferenceId": reference})
	except BoltaError as e:
		if e.code != "INVALID_REQUEST":
			raise
		if frappe.utils.time_diff_in_seconds(frappe.utils.now(), doc.modified) < 600:
			frappe.throw("아직 접수 여부를 판단할 수 없습니다. 10분 뒤 다시 확인하세요.")
		status = "발행 완료" if cancelling else "발행 실패"
		return _save(doc, {"status": status, "message": "볼타에 접수되지 않았습니다. 다시 요청할 수 있습니다."})
	failure = result.get("failure") or {}
	reason = f"{failure.get('message')} ({failure.get('code')})" if failure else None
	status = result["status"]
	if status in ("CANCELED", "EXTERNALLY_CANCELED"):
		return _save(doc, {"status": "취소 완료", "message": ""})
	if status == "ISSUED":
		return _save(doc, {"status": "발행 완료", "approval_number": result.get("cashReceiptApprovalNumber"), "external_key": result["issuanceKey"], "message": ""})
	if status in ("REQUEST_FAILURE", "ISSUE_FAILED", "CANCEL_FAILED"):
		return _save(doc, {"status": "발행 완료" if cancelling else "발행 실패", "message": reason or result.get("message")})
	return _save(doc, {"status": "취소 중" if cancelling else "전송 중", "external_key": None if cancelling else result["issuanceKey"]})


def refresh_pending():
	for name in frappe.get_all(DOCTYPE, {"status": ("in", (*PENDING, "취소 중"))}, pluck="name"):
		try:
			_refresh(name)
		except Exception:
			frappe.db.rollback()
			frappe.log_error("현금영수증 상태 확인 실패", frappe.get_traceback(), reference_doctype=DOCTYPE, reference_name=name)


def block_cancel(doc, method=None):
	if existing := active_receipt(doc.name, test_mode=0, for_update=True):
		frappe.throw(f"현금영수증 {existing.name}을(를) 발행한 청구서입니다. 현금영수증을 먼저 취소하세요.")
