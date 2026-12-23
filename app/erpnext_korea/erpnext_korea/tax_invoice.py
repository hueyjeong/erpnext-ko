"""매출 청구서를 전자세금계산서로 발행하고 국세청 전송 결과를 확인합니다."""

import frappe
from frappe.utils import add_to_date, cint, flt, get_datetime, getdate, now_datetime, strip_html

from erpnext_korea import cash_receipt
from erpnext_korea.barobill import BarobillTaxInvoice
from erpnext_korea.business_number import digits, is_valid
from erpnext_korea.providers import Bolta, IssueRejected, Popbill

PROVIDERS = {"팝빌": Popbill, "볼타": Bolta, "바로빌": BarobillTaxInvoice}
PENDING = ("발행 요청", "확인 필요", "전송 중")
RETRYABLE = ("발행 실패", "전송 실패", "발행 취소")
AMEND_REASONS = ("환입", "계약의 해제", "공급가액 변동")
MAX_ITEMS = 16  # 볼타의 품목 수 한도. 넘으면 "외 N건"으로 묶습니다.


def _settings(company):
	name = frappe.db.exists("Korea Tax Invoice Settings", {"company": company})
	return frappe.get_doc("Korea Tax Invoice Settings", name) if name else None


def _latest(sales_invoice, for_update=False, **filters):
	return frappe.db.get_value(
		"Korea Tax Invoice",
		{"sales_invoice": sales_invoice, **filters},
		["name", "status", "is_test"],
		order_by="creation desc",
		as_dict=True,
		for_update=for_update,
	)


def _blocks_issue(sales_invoice, test_mode, for_update=False):
	"""같은 환경에서 이미 발행했거나 결과를 기다리는 기록이 있으면 돌려줍니다.

	발행이나 취소를 막는 판단에는 for_update를 씁니다. 일반 조회는 다른 요청이 방금 저장한 기록을 놓칠 수 있습니다.
	"""
	return _latest(sales_invoice, for_update, is_test=cint(test_mode), status=("not in", RETRYABLE))


def _original(invoice, settings):
	"""반품이나 단가 조정 청구서가 고치는 당초 세금계산서입니다. 국세청 전송이 끝난 것만 수정할 수 있습니다."""
	if not (invoice.is_return or invoice.is_debit_note) or not invoice.return_against:
		return None
	name = _latest(
		invoice.return_against,
		is_test=cint(settings.test_mode),
		provider=settings.provider,
		status="전송 성공",
		amend_reason=("is", "not set"),
		company=invoice.company,
		customer=invoice.customer,  # 수정세금계산서는 당초 거래처로만 나갑니다.
	)
	return frappe.get_doc("Korea Tax Invoice", name.name) if name else None


def _older_than(doc, **age):
	return get_datetime(doc.creation) < add_to_date(now_datetime(), **{k: -v for k, v in age.items()})


@frappe.whitelist()
def get_state(sales_invoice: str):
	invoice = frappe.get_doc("Sales Invoice", sales_invoice)
	invoice.check_permission("read")
	settings = _settings(invoice.company)
	state = _latest(sales_invoice) or frappe._dict()
	state.configured = bool(settings)
	state.test_mode = bool(settings and settings.test_mode)
	state.amends = bool(invoice.is_return or invoice.is_debit_note)
	state.can_issue = bool(
		settings
		and invoice.has_permission("submit")
		and not _blocks_issue(sales_invoice, settings.test_mode)
		and not cash_receipt.active_receipt(sales_invoice, settings.test_mode)
		and (not state.amends or _original(invoice, settings))
	)
	return state


def _party(doc, name, address, contact_name, email, label):
	party = {
		"number": digits(doc.tax_id),
		"name": name,
		"ceo": doc.kr_ceo_name,
		"address": " ".join(strip_html((address or "").replace("<br>", " ")).split())[:150],
		"business_type": doc.kr_business_type or "",
		"business_item": doc.kr_business_item or "",
		"contact_name": contact_name or "",
		"email": email or "",
	}
	if not is_valid(party["number"]):
		frappe.throw(f"{label}의 사업자등록번호를 확인하세요: {frappe.utils.escape_html(doc.tax_id or '없음')}")
	for key, field in (("ceo", "대표자명"), ("email", "이메일")):
		if not party[key]:
			frappe.throw(f"{label}의 {field}을(를) 입력하세요.")
	return party


def _whole(value, label):
	if flt(value) != cint(value):
		frappe.throw(f"{label}에 1원 미만 금액이 있습니다: {value}")
	return cint(value)


def _tax_kind(row, tax, invoice):
	if tax:
		return "과세"
	if row.item_tax_template:  # "면세 품목"처럼 품목에 지정한 세율이 0인 경우
		return "면세"
	if not invoice.taxes:
		return "면세"
	return "과세" if any(flt(t.rate) for t in invoice.taxes) else "영세"


def item_taxes(invoice):
	if not invoice.taxes and not invoice.taxes_and_charges:
		frappe.throw("세금 템플릿이 없습니다. 과세, 영세율, 면세 중 맞는 템플릿을 고른 청구서만 발행할 수 있습니다.")
	for row in invoice.taxes:
		if frappe.get_cached_value("Account", row.account_head, "account_type") != "Tax":
			frappe.throw(f"세금 표에 부가세가 아닌 항목이 있습니다: {row.description}. 품목으로 옮긴 뒤 발행하세요.")
	taxes = {}
	for row in invoice.item_wise_tax_details:
		taxes[row.item_row] = taxes.get(row.item_row, 0) + flt(row.amount)
	return taxes


def _check_amendment(reason, original, supply, tax, tax_type, for_update):
	if reason not in AMEND_REASONS:
		frappe.throw("수정 사유를 선택하세요.")
	if tax_type != original.tax_type:
		frappe.throw(f"당초 세금계산서의 과세 형태({original.tax_type})와 다릅니다: {tax_type}")
	previous = frappe.db.get_values(
		"Korea Tax Invoice",
		{"original": original.name, "status": ("not in", RETRYABLE)},
		["name", "amend_reason", "supply_amount", "tax_amount"],
		as_dict=True,
		for_update=for_update,
	)
	if cancelled := next((p.name for p in previous if p.amend_reason == "계약의 해제"), None):
		frappe.throw(f"이미 계약의 해제로 취소한 세금계산서입니다: {cancelled}")
	if reason == "계약의 해제" and previous:
		frappe.throw("이미 일부를 수정한 세금계산서입니다. 남은 금액은 환입이나 공급가액 변동으로 발행하세요.")
	for label, amount, field in (("공급가액", supply, "supply_amount"), ("세액", tax, "tax_amount")):
		remaining = cint(original.get(field)) + sum(cint(p[field]) for p in previous)
		if remaining + amount < 0:
			frappe.throw(f"당초 세금계산서에 남은 {label}({remaining:,}원)보다 많이 취소할 수 없습니다.")
	is_full = not previous and (supply, tax) == (-cint(original.supply_amount), -cint(original.tax_amount))
	if reason == "환입" and supply >= 0:
		frappe.throw("환입은 반품한 금액을 음수로 발행합니다. 반품 청구서에서 발행하세요.")
	if reason == "계약의 해제" and not is_full:
		frappe.throw("계약의 해제는 당초 금액 전체를 취소할 때만 씁니다. 일부 금액이면 환입이나 공급가액 변동을 선택하세요.")
	if reason == "공급가액 변동" and is_full:
		frappe.throw("당초 금액 전체를 취소할 때는 환입이나 계약의 해제를 선택하세요.")


def build(invoice, settings, reason=None, for_update=False):
	"""발행 서비스와 무관한 세금계산서 내용을 만듭니다."""
	if invoice.docstatus != 1:
		frappe.throw("확정한 매출 청구서만 발행할 수 있습니다.")
	amends = invoice.is_return or invoice.is_debit_note
	original = _original(invoice, settings)
	if amends and not original:
		frappe.throw("국세청에 전송된 당초 세금계산서를 찾을 수 없습니다. ERPNext 밖에서 발행했다면 그곳에서 수정세금계산서를 발행하세요.")
	if invoice.currency != "KRW":
		frappe.throw("원화 청구서만 발행할 수 있습니다.")
	taxes = item_taxes(invoice)
	items = [
		{
			"name": row.item_name[:100],
			"qty": flt(row.qty),
			"rate": flt(row.net_rate),
			"supply": _whole(row.net_amount, row.item_name),
			"tax": round(taxes.get(row.name, 0)),
		}
		for row in invoice.items
	]
	supply = _whole(invoice.net_total, "공급가액")
	tax = _whole(invoice.total_taxes_and_charges, "세액")
	kinds = {
		_tax_kind(row, item["tax"], invoice) for row, item in zip(invoice.items, items) if item["supply"]
	}
	if len(kinds) > 1:
		frappe.throw(f"{', '.join(sorted(kinds))} 품목은 한 장에 발행할 수 없습니다. 청구서를 나누세요.")
	if not kinds:
		frappe.throw("공급가액이 0원보다 커야 합니다.")
	tax_type = kinds.pop()
	difference = tax - sum(i["tax"] for i in items)  # 품목별 반올림 차이
	if abs(difference) > len(items) or (difference and tax_type != "과세"):
		frappe.throw("품목별 세액의 합이 청구서 세액과 다릅니다. 청구서 금액을 확인하세요.")
	[i for i in items if i["supply"]][-1]["tax"] += difference
	if sum(i["supply"] for i in items) != supply or supply + tax != _whole(invoice.grand_total, "합계금액"):
		frappe.throw("품목 금액의 합이 청구서 합계와 다릅니다. 청구서 금액을 확인하세요.")
	if not supply or (supply < 0 and not amends):
		frappe.throw("공급가액이 0원보다 커야 합니다.")

	if amends:
		_check_amendment(reason, original, supply, tax, tax_type, for_update)
	if len(items) > MAX_ITEMS:
		name = f"{items[0]['name'][:80]} 외 {len(items) - 1}건"
		items = [{"name": name, "qty": 1 if supply > 0 else -1, "rate": abs(supply), "supply": supply, "tax": tax}]

	company = frappe.get_doc("Company", invoice.company)
	customer = frappe.get_doc("Customer", invoice.customer)
	# 테스트 환경에서도 안내 메일은 실제로 나가므로 거래처 주소를 쓰지 않습니다.
	buyer_email = settings.contact_email if settings.test_mode else (invoice.contact_email or customer.email_id)
	return {
		"date": getdate(invoice.posting_date),
		"purpose": "청구" if amends or flt(invoice.outstanding_amount) > 0 else "영수",
		"reason": reason if amends else None,
		"original": original,
		"tax_type": tax_type,
		"supply": supply,
		"tax": tax,
		"items": items,
		"supplier": _party(
			company, company.company_name, invoice.company_address_display, settings.contact_name, settings.contact_email, "공급자"
		),
		"buyer": _party(
			customer, invoice.customer_name, invoice.address_display, invoice.contact_display, buyer_email, "공급받는자"
		),
	}


def _required_settings(company):
	return _settings(company) or frappe.throw("외부 서비스 설정을 먼저 등록하세요.")


@frappe.whitelist()
def preview(sales_invoice: str, reason: str | None = None):
	"""발행 전에 사용자가 확인할 내용입니다. 발행할 수 없는 청구서는 여기서 이유를 알립니다."""
	invoice = frappe.get_doc("Sales Invoice", sales_invoice)
	invoice.check_permission("submit")
	settings = _required_settings(invoice.company)
	data = build(invoice, settings, reason)
	return {
		"original": data["original"].nts_confirm_number if data["original"] else None,
		"test_mode": cint(settings.test_mode),
		"buyer": data["buyer"]["name"],
		**{k: data[k] for k in ("tax_type", "supply", "tax", "date", "reason")},
	}


@frappe.whitelist(methods=["POST"])
def issue(sales_invoice: str, test_mode: int, reason: str | None = None):
	# 두 사람이 동시에 눌러도 한 번만 발행되도록 청구서를 잠급니다.
	invoice = frappe.get_doc("Sales Invoice", sales_invoice, for_update=True)
	invoice.check_permission("submit")
	settings = _required_settings(invoice.company)
	if cint(test_mode) != cint(settings.test_mode):
		frappe.throw("확인한 뒤에 테스트/운영 환경이 바뀌었습니다. 화면을 새로 고친 뒤 다시 발행하세요.")
	if existing := _blocks_issue(sales_invoice, settings.test_mode, for_update=True):
		frappe.throw(f"이미 발행한 세금계산서가 있습니다: {existing.name} ({existing.status})")

	if original := _original(invoice, settings):
		# 같은 당초 세금계산서를 동시에 수정해 남은 금액보다 많이 취소하지 못하게 합니다.
		frappe.db.get_value("Korea Tax Invoice", original.name, "name", for_update=True)
	if receipt := cash_receipt.active_receipt(sales_invoice, settings.test_mode, for_update=True):
		frappe.throw(f"현금영수증 {receipt.name}을(를) 발행한 청구서입니다. 현금영수증을 취소한 뒤 발행하세요.")
	data = build(invoice, settings, reason, for_update=True)
	provider = PROVIDERS[settings.provider](settings)
	doc = frappe.get_doc(
		doctype="Korea Tax Invoice",
		sales_invoice=invoice.name,
		company=invoice.company,
		customer=invoice.customer,
		status="발행 요청",
		provider=settings.provider,
		is_test=settings.test_mode,
		write_date=data["date"],
		tax_type=data["tax_type"],
		amend_reason=data["reason"],
		original=data["original"].name if data["original"] else None,
		supply_amount=data["supply"],
		tax_amount=data["tax"],
		total_amount=data["supply"] + data["tax"],
	).insert(ignore_permissions=True)
	# 전송 중에 서버가 멈춰도 발행 여부를 추적할 수 있도록 기록을 먼저 저장합니다.
	frappe.db.commit()
	# 응답을 받을 때까지 기록을 잠가, 그사이 상태 확인이 "접수 안 됨"으로 판단하지 못하게 합니다.
	doc = frappe.get_doc("Korea Tax Invoice", doc.name, for_update=True)

	try:
		result = provider.issue(doc.name, data)
	except IssueRejected as e:
		result = {"status": "발행 실패", "message": str(e)}
	except Exception as e:
		_log_error("전자세금계산서 발행 결과 확인 필요", doc.name)
		result = {
			"status": "확인 필요",
			"message": f"발행됐는지 확인하지 못했습니다. 중복 발행을 막기 위해 다시 보내지 않았습니다. 10분 뒤 발행 내역에서 상태를 확인하세요. ({type(e).__name__})",
		}
	return _save(doc, result)


def _log_error(title, name):
	# 추적 내용을 직접 넘깁니다. 기본 동작은 개발자 모드에서 지역 변수(API 키)까지 기록합니다.
	frappe.log_error(title, frappe.get_traceback(), reference_doctype="Korea Tax Invoice", reference_name=name)


def _save(doc, result):
	doc.db_set({k: v for k, v in result.items() if v is not None})
	if doc.status == "전송 성공" and not doc.is_test:
		frappe.db.set_value("Sales Invoice", doc.sales_invoice, "kr_tax_document", "전자(세금)계산서", update_modified=False)
	frappe.db.commit()
	return {"name": doc.name, "status": doc.status, "message": doc.message}


@frappe.whitelist(methods=["POST"])
def refresh(name: str):
	invoice = frappe.db.get_value("Korea Tax Invoice", name, "sales_invoice")
	frappe.get_doc("Sales Invoice", invoice).check_permission("submit")
	return _refresh(name)


def _matching_settings(doc):
	"""이 기록을 발행한 서비스와 환경이 지금 설정과 같을 때만 설정을 돌려줍니다."""
	settings = _settings(doc.company)
	if settings and settings.provider == doc.provider and cint(settings.test_mode) == cint(doc.is_test):
		return settings


def _refresh(name):
	doc = frappe.get_doc("Korea Tax Invoice", name, for_update=True)
	settings = _matching_settings(doc)
	if not settings:
		frappe.throw(f"{doc.name}을(를) 발행한 서비스나 환경이 현재 설정과 다릅니다.")
	number = digits(frappe.db.get_value("Company", doc.company, "tax_id"))
	result = PROVIDERS[doc.provider](settings).status(doc, number)
	# 요청이 늦게 접수될 수 있으므로 바로 "접수 안 됨"으로 판단하지 않습니다.
	if result["status"] == "발행 실패" and not _older_than(doc, minutes=10):
		frappe.throw("아직 접수 여부를 판단할 수 없습니다. 발행을 요청하고 10분이 지난 뒤 다시 확인하세요.")
	if result["status"] == "전송 중" and _older_than(doc, days=3):
		result["status"] = "확인 필요"
	return _save(doc, result)


@frappe.whitelist(methods=["POST"])
def mark_failed(name: str):
	"""발행 서비스에서 실패를 직접 확인한 기록을 닫습니다. 볼타는 접수 후의 실패를 조회로 알려 주지 않습니다."""
	frappe.only_for("Accounts Manager")
	doc = frappe.get_doc("Korea Tax Invoice", name, for_update=True)
	if doc.status != "확인 필요" or not _older_than(doc, minutes=10):
		frappe.throw("발행한 지 10분이 지난 '확인 필요' 상태만 실패로 처리할 수 있습니다.")
	doc.add_comment("Info", "발행 서비스에서 실패를 확인하고 직접 실패로 처리했습니다.")
	return _save(doc, {"status": "발행 실패", "message": f"{frappe.session.user}이(가) 실패로 처리했습니다."})


def refresh_pending():
	"""한 시간마다 결과가 나오지 않은 세금계산서를 확인합니다."""
	fields = ["name", "company", "provider", "is_test", "creation"]
	for doc in frappe.get_all("Korea Tax Invoice", {"status": ("in", PENDING)}, fields):
		if not _matching_settings(doc) or not _older_than(doc, minutes=10):
			continue
		try:
			_refresh(doc.name)
		except Exception:
			frappe.db.rollback()
			_log_error("전자세금계산서 상태 확인 실패", doc.name)


def block_cancel(doc, method=None):
	if existing := _blocks_issue(doc.name, test_mode=0, for_update=True):
		frappe.throw(
			f"전자세금계산서 {existing.name}을(를) 발행한 청구서는 취소할 수 없습니다. 발행 서비스에서 수정세금계산서를 발행하세요."
		)
