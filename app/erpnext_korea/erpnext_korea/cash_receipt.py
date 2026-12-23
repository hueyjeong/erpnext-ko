"""매출 청구서를 현금영수증으로 발행하고 취소합니다."""

import re

import frappe
from frappe.utils import cint, flt

from erpnext_korea import tax_invoice
from erpnext_korea.barobill import BarobillCash
from erpnext_korea.business_number import digits, is_valid, local_digits
from erpnext_korea.collect import _call, service_settings
from erpnext_korea.providers import ServiceError

DOCTYPE = "Korea Cash Receipt"
PENDING = ("발행 요청", "확인 필요", "전송 중")
CLOSED = ("발행 실패", "취소 완료")
SELF, DEDUCTION, PROOF_PHONE, PROOF_BUSINESS = "자진발급", "소득공제 (휴대폰)", "지출증빙 (휴대폰)", "지출증빙 (사업자등록번호)"
LIMIT = 999_999_999
ITEM_NAME_LENGTH = 20


class BoltaCash:
	STATES = {
		"ISSUED": "issued",
		"CANCELED": "cancelled",
		"EXTERNALLY_CANCELED": "cancelled",
		"REQUEST_FAILURE": "failed",
		"ISSUE_FAILED": "failed",
		"CANCEL_FAILED": "failed",
	}

	@staticmethod
	def _post(settings, path, reference, **kwargs):
		return _call(settings, "POST", path, headers={"Bolta-Client-Reference-Id": reference}, **kwargs)["issuanceKey"]

	@classmethod
	def issue(cls, settings, reference, receipt):
		amounts = receipt["amounts"]
		body = {
			"itemName": receipt["item_name"],
			"issuer": receipt["issuer"],
			"recipient": receipt["recipient"],
			"amount": {"supplyAmount": amounts["supply"], "vatAmount": amounts["tax"], "taxFreeAmount": amounts["exempt"]},
		}
		return cls._post(settings, "/cashReceipts", reference, json=body)

	@classmethod
	def cancel(cls, settings, doc, reference):
		return cls._post(settings, f"/cashReceipts/{doc.external_key}/cancellation", reference)

	@classmethod
	def status(cls, settings, reference, cancelling=False):
		try:
			result = _call(settings, "GET", "/cashReceipts/status", params={"clientReferenceId": reference})
		except ServiceError as e:
			if e.code != "INVALID_REQUEST":
				raise
			return {"state": "missing"}
		failure = result.get("failure") or {}
		return {
			"state": cls.STATES.get(result["status"], "pending"),
			"key": result["issuanceKey"],
			"approval_number": result.get("cashReceiptApprovalNumber"),
			"reason": f"{failure.get('message')} ({failure.get('code')})" if failure else result.get("message"),
		}


PROVIDERS = {"볼타": BoltaCash, "바로빌": BarobillCash}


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
		and settings.cash_provider
		and invoice.docstatus == 1
		and not (invoice.is_return or invoice.is_debit_note)
		and invoice.has_permission("submit")
		and not active_receipt(sales_invoice, settings.test_mode)
		and not tax_invoice._blocks_issue(sales_invoice, settings.test_mode)
	)
	return state


def _recipient(kind, number):
	"""서비스에 보낼 수취인 정보와, 기록에 남길 가린 번호입니다."""
	value = local_digits(number)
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
	"""이 청구서에 연결된 반품과 단가 조정을 반영한 금액입니다."""
	if invoice.docstatus != 1 or invoice.is_return or invoice.is_debit_note:
		frappe.throw("확정한 매출 청구서만 발행할 수 있습니다.")
	adjustments = frappe.get_all("Sales Invoice", {"return_against": invoice.name, "docstatus": 1}, pluck="name")
	parts = [_invoice_amounts(doc) for doc in (invoice, *(frappe.get_doc("Sales Invoice", name) for name in adjustments))]
	amounts = {key: sum(part[key] for part in parts) for key in ("supply", "tax", "exempt")}
	total = sum(amounts.values())
	if not 0 < total <= LIMIT or min(amounts.values()) < 0:
		frappe.throw(f"발행할 수 없는 금액입니다: {total:,}원. 청구서와 반품 금액을 확인하세요.")
	return {**amounts, "total": total, "adjusted": bool(adjustments)}


def _invoice_amounts(invoice):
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
	if sum(amounts.values()) != whole(invoice.grand_total, "합계금액"):
		frappe.throw(f"{invoice.name}의 품목 금액과 합계가 다릅니다. 청구서를 확인하세요.")
	return amounts


def _item_name(invoice):
	name, suffix = invoice.items[0].item_name, f" 외 {len(invoice.items) - 1}건" if len(invoice.items) > 1 else ""
	return name[: ITEM_NAME_LENGTH - len(suffix)] + suffix


def _issuer(company):
	issuer = {
		"businessRegistrationNumber": digits(company.tax_id),
		"organizationName": (company.company_name or "")[:20],
		"representativeName": (company.kr_ceo_name or "")[:10],
		"telephone": re.sub(r"^\+?82[-\s]*0?", "0", (company.phone_no or "").strip()),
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
		"test_mode": cint(service_settings(invoice.company, "cash_provider").test_mode),
		"outstanding": flt(invoice.outstanding_amount),
		"phone": invoice.contact_mobile or customer.mobile_no,
		"tax_id": customer.tax_id,
	}


@frappe.whitelist(methods=["POST"])
def issue(sales_invoice: str, test_mode: int, kind: str, number: str | None = None):
	frappe.form_dict.pop("number", None)  # 오류가 나도 고객 번호가 오류 기록에 남지 않게 합니다.
	invoice = frappe.get_doc("Sales Invoice", sales_invoice, for_update=True)
	invoice.check_permission("submit")
	settings = service_settings(invoice.company, "cash_provider")
	if cint(test_mode) != cint(settings.test_mode):
		frappe.throw("확인한 뒤에 테스트/운영 환경이 바뀌었습니다. 화면을 새로 고친 뒤 다시 발행하세요.")
	if existing := active_receipt(sales_invoice, settings.test_mode, for_update=True):
		frappe.throw(f"이미 발행한 현금영수증이 있습니다: {existing.name} ({existing.status})")
	if existing := tax_invoice._blocks_issue(sales_invoice, settings.test_mode, for_update=True):
		frappe.throw(f"전자세금계산서 {existing.name}을(를) 발행한 청구서에는 현금영수증을 발행할 수 없습니다.")

	if invoice.kr_tax_document not in (None, "", "현금영수증"):
		frappe.throw(f"증빙 종류가 '{invoice.kr_tax_document}'인 청구서입니다. 현금영수증을 발행하려면 증빙 종류를 먼저 비우세요.")

	recipient, masked = _recipient(kind, number)
	amounts = _amounts(invoice)
	company = frappe.get_doc("Company", invoice.company)
	address = frappe.utils.strip_html((invoice.company_address_display or "").replace("<br>", " "))
	if not (address := " ".join(address.split())[:512]):
		frappe.throw("청구서에 회사 주소가 없습니다. 회사 주소를 등록하고 청구서에 지정하세요.")
	receipt = {
		"item_name": _item_name(invoice),
		"issuer": {**_issuer(company), "address": address},
		"recipient": recipient,
		"amounts": amounts,
	}
	doc = frappe.get_doc(
		doctype=DOCTYPE,
		sales_invoice=invoice.name,
		company=invoice.company,
		customer=invoice.customer,
		status="발행 요청",
		provider=settings.cash_provider,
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
	return _save(doc, _send(doc, lambda api: api.issue(settings, doc.name, receipt)))


def _issued_status(doc):
	"""취소하지 못했을 때 되돌릴 상태입니다. 바로빌은 국세청 전송 전에도 취소를 받으므로 전송 결과를 다시 확인합니다."""
	return "전송 중" if doc.provider == "바로빌" else "발행 완료"


def _send(doc, request):
	"""발행이나 취소를 요청합니다. 접수됐는지 모르면 다시 보내지 않고 상태 확인에 맡깁니다."""
	cancelling = doc.status == "취소 중"
	try:
		key = request(PROVIDERS[doc.provider])
	except ServiceError as e:
		if e.status and e.status < 500:  # 서비스가 접수를 거절한 것이 확실합니다.
			return {"status": _issued_status(doc) if cancelling else "발행 실패", "message": str(e)}
		reason = str(e)
	except Exception as e:
		reason = f"서비스의 응답을 이해하지 못했습니다. ({type(e).__name__})"
	else:
		if cancelling:
			return {"message": "", "cancel_key": key}
		return {"status": "전송 중", "message": "", "external_key": key}
	return {"status": "취소 중" if cancelling else "확인 필요", "message": f"접수됐는지 확인하지 못했습니다. 10분 뒤 상태를 확인하세요. {reason}"}


def _save(doc, values):
	doc.db_set({k: v for k, v in values.items() if v is not None})
	current = frappe.db.get_value("Sales Invoice", doc.sales_invoice, "kr_tax_document") or ""
	document = {"발행 완료": "현금영수증", "취소 완료": ""}.get(doc.status, current)
	if not doc.is_test and current in ("", "현금영수증") and current != document:
		frappe.db.set_value("Sales Invoice", doc.sales_invoice, "kr_tax_document", document, update_modified=False)
	frappe.db.commit()
	return {"name": doc.name, "status": doc.status, "message": doc.message}


def _matches(settings, doc):
	return bool(settings) and settings.cash_provider == doc.provider and cint(settings.test_mode) == cint(doc.is_test)


def _get(name):
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	settings = tax_invoice._settings(doc.company)
	if not _matches(settings, doc):
		frappe.throw(f"{doc.name}을(를) 발행한 서비스({doc.provider})나 환경이 현재 설정과 다릅니다.")
	return doc, settings


@frappe.whitelist(methods=["POST"])
def cancel(name: str):
	"""전액을 취소합니다. 일부 반품이면 취소한 뒤 다시 발행합니다. 이때 반품 금액이 빠집니다."""
	doc, settings = _get(name)
	frappe.get_doc("Sales Invoice", doc.sales_invoice).check_permission("submit")
	if doc.status != "발행 완료" and not (doc.status == "전송 중" and doc.provider == "바로빌"):
		frappe.throw("발행이 끝난 현금영수증만 취소할 수 있습니다.")
	doc.db_set({"status": "취소 중", "cancel_count": cint(doc.cancel_count) + 1, "cancel_key": None})
	frappe.db.commit()
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	reference = f"{doc.name}-C{doc.cancel_count}"
	return _save(doc, _send(doc, lambda api: api.cancel(settings, doc, reference)))


@frappe.whitelist(methods=["POST"])
def refresh(name: str):
	frappe.get_doc("Sales Invoice", frappe.db.get_value(DOCTYPE, name, "sales_invoice")).check_permission("submit")
	return _refresh(name)


def _refresh(name):
	doc, settings = _get(name)
	if doc.status in CLOSED:
		return {"name": doc.name, "status": doc.status, "message": doc.message}
	api, cancelling = PROVIDERS[doc.provider], doc.status == "취소 중"
	before = _issued_status(doc) if cancelling else "발행 실패"  # 접수되지 않았거나 실패했을 때의 상태
	result = api.status(settings, f"{doc.name}-C{doc.cancel_count}" if cancelling else doc.name, cancelling)
	state = result["state"]
	if state in ("missing", "draft"):
		if doc.cancel_key if cancelling else doc.external_key:
			# 서비스가 접수한 요청입니다. 다른 계정의 키로 바꿨을 때도 이렇게 되므로 실패로 보지 않습니다.
			frappe.throw(f"{doc.provider}에 접수된 요청이지만 지금 설정한 API 키로는 찾을 수 없습니다. API 키를 확인하세요.")
		if frappe.utils.time_diff_in_seconds(frappe.utils.now(), doc.modified) < 600:
			frappe.throw("아직 접수 여부를 판단할 수 없습니다. 10분 뒤 다시 확인하세요.")
		if state == "draft":  # 저장만 되고 발급되지 않았습니다. 나중에 발급되지 않도록 지웁니다.
			api.discard(settings, f"{doc.name}-C{doc.cancel_count}" if cancelling else doc.name)
		return _save(doc, {"status": before, "message": f"{doc.provider}에 접수되지 않았습니다. 다시 요청할 수 있습니다."})
	if state == "failed":
		# 홈택스 등에서 먼저 취소했으면 원본 상태로 알 수 있습니다.
		original = api.status(settings, doc.name) if cancelling else {}
		if original.get("state") == "cancelled" and not original.get("by_amount"):
			state = "cancelled"
		else:
			hint = " 홈택스에서 먼저 취소했다면 잠시 뒤 상태를 확인하세요." if cancelling else ""
			return _save(doc, {"status": before, "message": f"{result['reason']}{hint}"})
	if state == "cancelled" and result.get("by_amount") and doc.cancel_count:
		# 실패한 취소거래 때문에 금액이 0일 수 있어, 원본이 유효한데 다시 발행하지 않도록 닫지 않습니다.
		return _save(doc, {"status": "발행 완료", "message": "취소 요청이 실패한 기록이 있습니다. 바로빌에서 취소됐는지 확인하세요."})
	if state == "cancelled":
		return _save(doc, {"status": "취소 완료", "message": ""})
	if cancelling:
		return _save(doc, {"cancel_key": result["key"]})
	if state == "issued":
		message = doc.message if doc.status == "발행 완료" else ""
		return _save(doc, {"status": "발행 완료", "approval_number": result["approval_number"], "external_key": result["key"], "message": message})
	return _save(doc, {"status": "전송 중", "external_key": result["key"], "approval_number": result["approval_number"]})


def refresh_pending():
	filters = {"status": ("in", (*PENDING, "취소 중"))}
	for doc in frappe.get_all(DOCTYPE, filters, ["name", "company", "provider", "is_test"]):
		if not _matches(tax_invoice._settings(doc.company), doc):
			continue
		try:
			_refresh(doc.name)
		except Exception:
			frappe.db.rollback()
			frappe.log_error("현금영수증 상태 확인 실패", frappe.get_traceback(), reference_doctype=DOCTYPE, reference_name=doc.name)


def block_cancel(doc, method=None):
	if existing := active_receipt(doc.name, test_mode=0, for_update=True):
		frappe.throw(f"현금영수증 {existing.name}을(를) 발행한 청구서입니다. 현금영수증을 먼저 취소하세요.")
