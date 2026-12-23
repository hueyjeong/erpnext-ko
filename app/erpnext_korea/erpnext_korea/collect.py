"""볼타나 바로빌에 쌓인 매입 세금계산서와 은행 입출금을 가져오고, 거래처의 사업자등록 상태를 조회합니다."""

import re

import frappe
import requests
from frappe.utils import cint, convert_utc_to_timezone, flt, get_datetime, getdate, today
from frappe.utils.synchronization import filelock

from erpnext_korea import barobill
from erpnext_korea.business_number import digits, is_valid
from erpnext_korea.providers import ServiceError
from erpnext_korea.vat import KOREA

URL = "https://xapi.bolta.io/v1"
INVOICE_TYPES = {
	"TAX_INVOICE": "세금계산서",
	"ZERO_RATED_TAX_INVOICE": "영세율 세금계산서",
	"INVOICE": "계산서",
	"IMPORT_TAX_INVOICE": "수입세금계산서",
}
TEMPLATES = {"세금계산서": "과세 매입 (10%)", "영세율 세금계산서": "영세율 매입 (0%)", "계산서": "면세 매입"}
AMEND_REASONS = {
	"MISSPELLED": "기재사항 착오 정정",
	"CHANGE_SUPPLY_COST": "공급가액 변동",
	"RETURNED": "환입",
	"TERMINATION": "계약의 해제",
	"LOCAL_LETTER_OF_CREDIT": "내국신용장 사후 개설",
	"DOUBLE_ISSUANCE": "착오에 의한 이중발급",
}
BUSINESS_STATUS = {"ACTIVE": "계속사업자", "SUSPENDED": "휴업자", "CLOSED": "폐업자"}
TAXATION = {
	"GENERAL": "일반과세자",
	"SIMPLIFIED_RECEIPT_ISSUER": "간이과세자 (세금계산서 발행 불가)",
	"SIMPLIFIED_TAX_INVOICE_ISSUER": "간이과세자 (세금계산서 발행 가능)",
	"SPECIAL_TAXPAYER": "과세특례자",
	"TAX_FREE": "면세사업자",
	"NONPROFIT": "비영리법인, 고유번호 단체",
	"UNIQUE_NUMBER_ORGANIZATION": "고유번호 단체",
}
DOCTYPE = "Korea Purchase Tax Invoice"
SETTINGS = "Korea Tax Invoice Settings"


def _call(settings, method, path, **kwargs):
	auth = (settings.get_password("bolta_api_key"), "")
	try:
		response = requests.request(method, URL + path, auth=auth, timeout=30, **kwargs)
	except requests.RequestException as e:
		raise ServiceError(f"볼타에 연결하지 못했습니다. 잠시 후 다시 시도하세요. ({type(e).__name__})") from None
	try:
		body = response.json()
	except ValueError:
		body = {}
	if response.ok:
		return body
	message = "API 키가 올바르지 않습니다." if response.status_code == 401 else body.get("message") or "요청을 처리하지 못했습니다."
	error = ServiceError(f"볼타: {message} ({body.get('code') or response.status_code})")
	error.code, error.status = body.get("code"), response.status_code
	raise error


def service_settings(company, field, provider=None):
	"""기능마다 고른 서비스가 있는 설정입니다. provider를 주면 그 서비스를 골랐는지도 확인합니다."""
	company = company or frappe.defaults.get_user_default("Company")
	name = frappe.db.exists(SETTINGS, {"company": company}) if company else None
	settings = frappe.get_doc(SETTINGS, name) if name else None
	if not settings or not settings.get(field) or (provider and settings.get(field) != provider):
		label = frappe.get_meta(SETTINGS).get_label(field)
		choice = f"를 {provider}(으)로" if provider else " 서비스를 먼저"
		frappe.throw(f"외부 서비스 설정에서 {company or '회사'}의 '{label}'{choice} 고르세요.")
	return settings


# 수집


def _changes(settings, path, cursor_field, limit, save, errors):
	"""바뀐 내역을 한 쪽씩 받아 저장하고 새로 저장한 건수를 돌려줍니다.

	한 쪽을 저장한 뒤에 위치를 기록하므로 중간에 멈춰도 이어서 받습니다. 저장하지 못한 항목이 있으면
	나머지는 계속 받되 위치를 그 앞에 남겨, 다음 수집 때 그 항목부터 다시 시도합니다.
	"""
	saved = cursor = settings.get(cursor_field) or None
	count, failed, restarted = 0, False, False
	while True:
		params = {"limit": limit, "cursor": cursor, "from": str(settings.collect_from) if settings.collect_from else None}
		try:
			page = _call(settings, "GET", path, params=params)
		except ServiceError as e:
			if e.code != "INVALID_CURSOR" or restarted:
				raise
			cursor, restarted = None, True
			continue
		added, ok = _save_items(page["items"], save, errors)
		count, failed = count + added, failed or not ok
		following = page["nextCursor"]
		if not failed:
			if not _advance(settings, cursor_field, saved, following):
				return count
			saved = following
		frappe.db.commit()
		if not page["hasMore"] or following == cursor:
			return count
		cursor = following


def _save_items(items, save, errors):
	"""항목마다 따로 저장합니다. 한 건이 잘못돼도 나머지는 저장합니다."""
	count, ok = 0, True
	for item in items:
		frappe.db.savepoint("korea_collect")
		try:
			count += save(item)
		except ServiceError:  # 설정이 잘못된 경우라 더 받지 않습니다.
			raise
		except Exception as e:
			frappe.db.rollback(save_point="korea_collect")
			frappe.clear_last_message()
			errors.append(f"내역 {item.get('id')}: {frappe.utils.strip_html(str(e))[:200] or type(e).__name__}")
			ok = False
	return count, ok


def _advance(settings, field, saved, value):
	"""다음에 받을 위치를 저장합니다.

	수집하는 동안 은행 계좌를 등록하면 위치가 초기화됩니다. 그 값을 덮어쓰지 않고 다음 수집에 맡깁니다.
	"""
	unchanged = (frappe.db.get_value(SETTINGS, settings.name, field, for_update=True) or None) == saved
	if unchanged:
		frappe.db.set_value(SETTINGS, settings.name, field, value, update_modified=False)
	frappe.db.commit()
	return unchanged


def _dated_changes(settings, cursor_field, fetch, save, errors):
	"""바로빌처럼 날짜로 조회하는 서비스입니다. 어디까지 받았는지 날짜로 기록합니다."""
	saved = settings.get(cursor_field) or None
	start, end = barobill.period(saved, settings.collect_from)
	count, received, before = 0, False, len(errors)
	for items in fetch(start, end):
		count, received = count + _save_items(items, save, errors)[0], received or bool(items)
		frappe.db.commit()
	# 처음 한 건이라도 받기 전에는 홈택스나 계좌가 아직 연결되지 않은 것일 수 있어 시작일부터 다시 받습니다.
	if len(errors) == before and (received or saved):
		_advance(settings, cursor_field, saved, str(end))
	return count


def _comment_once(doc, text):
	filters = {"reference_doctype": doc.doctype, "reference_name": doc.name, "comment_type": "Info", "content": text}
	if frappe.db.exists("Comment", filters):
		return False
	doc.add_comment("Info", text)
	return True


def collect_purchases(settings, errors):
	if settings.purchase_provider == "바로빌":
		fetch = lambda start, end: barobill.purchases(settings, start, end)  # noqa: E731
		return _dated_changes(settings, "expense_cursor", fetch, lambda item: _save_purchase(settings, item), errors)
	return _changes(settings, "/expenses", "expense_cursor", 200, lambda item: _save_purchase(settings, item), errors)


def _linked_invoice(name):
	return frappe.db.exists("Purchase Invoice", {"kr_purchase_tax_invoice": name, "docstatus": ("<", 2)})


def _save_purchase(settings, item):
	key = {"company": settings.company, "external_id": item["id"], "is_test": cint(settings.test_mode)}
	name = frappe.db.exists(DOCTYPE, key)
	if item["status"] == "REMOVED":
		if name and _linked_invoice(name):
			_comment_once(frappe.get_doc(DOCTYPE, name), "수집 서비스에서 삭제된 내역입니다. 연결된 매입 청구서를 확인하세요.")
		elif name:
			frappe.delete_doc(DOCTYPE, name, ignore_permissions=True)
		return 0
	if item["status"] != "ACTIVE" or item["type"] != "HOMETAX_TAX_INVOICE":
		return 0

	source, supplier = item["taxInvoice"], item["taxInvoice"]["supplier"]
	# 서비스를 바꾸면 내역 번호가 달라지므로 국세청 승인번호로도 찾습니다.
	same = {"company": settings.company, "nts_confirm_number": source["ntsTransactionId"], "is_test": key["is_test"]}
	name = name or frappe.db.exists(DOCTYPE, same)
	buyer = source["supplied"]
	if (
		not settings.test_mode
		and buyer["identificationNumberType"] == "BUSINESS"
		and buyer["identificationNumber"] != digits(frappe.get_cached_value("Company", settings.company, "tax_id"))
	):
		frappe.throw("외부 서비스에 등록한 사업자와 회사의 사업자등록번호가 다릅니다. 설정을 확인하세요.", ServiceError)
	doc = frappe.get_doc(DOCTYPE, name) if name else frappe.get_doc(doctype=DOCTYPE, status="미처리", **key)
	before = (flt(doc.supply_amount), flt(doc.tax_amount))
	if name and settings.purchase_provider == "바로빌" and before == (flt(source["totalSupplyCost"]), flt(source["totalTax"])):
		doc.db_set("external_id", item["id"], update_modified=False)
		return 0  # 같은 기간을 다시 조회한 것입니다. 볼타로 받은 품목 내역을 요약으로 덮어쓰지 않습니다.
	number = supplier["identificationNumber"] or ""
	# 개인의 주민등록번호는 저장하지 않습니다.
	is_business = supplier["identificationNumberType"] == "BUSINESS"
	doc.update(
		{
			"external_id": item["id"],
			"nts_confirm_number": source["ntsTransactionId"],
			"invoice_type": INVOICE_TYPES.get(source["invoiceType"], source["invoiceType"]),
			"write_date": source["writtenDate"],
			"amend_reason": AMEND_REASONS.get(source["amendReason"], source["amendReason"]),
			"supplier_name": supplier["organizationName"] or supplier["representativeName"] or "상호 없음",
			"supplier_tax_id": f"{number[:3]}-{number[3:5]}-{number[5:]}" if is_business else None,
			"supplier_ceo": supplier["representativeName"],
			"supplier_business_type": supplier["businessType"],
			"supplier_business_item": supplier["businessItem"],
			"supplier_address": supplier["address"],
			"supply_amount": source["totalSupplyCost"] or 0,
			"tax_amount": source["totalTax"] or 0,
			"total_amount": source["totalAmount"] or 0,
			"remarks": source["description"],
			"items": [
				{
					"supply_date": row["date"],
					"item_name": row["name"],
					"specification": row["specification"],
					"qty": row["quantity"],
					"rate": row["unitPrice"],
					"supply_amount": row["supplyCost"],
					"tax_amount": row["tax"],
				}
				for row in source["items"]
			],
		}
	)
	if name and doc.purchase_invoice and before != (flt(doc.supply_amount), flt(doc.tax_amount)):
		doc.status = "확인 필요"
		doc.add_comment("Info", f"청구서와 연결한 뒤 금액이 바뀌었습니다. 이전 공급가액 {before[0]:,.0f}원, 세액 {before[1]:,.0f}원. 청구서를 취소하고 다시 만드세요.")
	doc.save(ignore_permissions=True)
	if doc.status == "미처리" and not doc.is_test:
		_match(doc)
	return 0 if name else 1


def _bank_accounts(company):
	accounts = frappe.get_all(
		"Bank Account",
		{"company": company, "is_company_account": 1, "disabled": 0, "account": ("is", "set")},
		["name", "bank_account_no"],
	)
	return {digits(a.bank_account_no): a.name for a in accounts if digits(a.bank_account_no)}


def collect_bank(settings, errors):
	"""ERPNext의 은행 거래로 저장합니다. 은행 대사 화면에서 바로 쓸 수 있습니다."""
	accounts, unknown = _bank_accounts(settings.company), set()
	save = lambda item: _save_bank_transaction(settings, item, accounts, unknown)  # noqa: E731
	if settings.bank_provider == "바로빌":
		fetch = lambda start, end: barobill.bank_transactions(settings, start, end, accounts, unknown, errors)  # noqa: E731
		return _dated_changes(settings, "bank_cursor", fetch, save, errors), unknown
	return _changes(settings, "/bankAccounts/transactions", "bank_cursor", 500, save, errors), unknown


def _save_bank_transaction(settings, item, accounts, unknown):
	prefix = ("barobill-" if settings.bank_provider == "바로빌" else "bolta-") + ("test-" if settings.test_mode else "")
	transaction_id = prefix + item["id"]
	# 사용자가 취소한 거래도 찾아 다시 만들지 않습니다. 서비스의 변경으로 취소한 거래는 번호를 바꿔 구분합니다.
	name = frappe.db.exists("Bank Transaction", {"transaction_id": transaction_id, "company": settings.company})
	doc = frappe.get_doc("Bank Transaction", name) if name else None
	if doc and doc.docstatus != 1:
		return 0
	if item["status"] == "REMOVED":
		if doc:
			_withdraw(doc, "은행 조회 서비스에서 삭제된 거래입니다. 대사 내용을 확인하세요.")
		return 0
	if not flt(item["amount"]):
		return 0
	if not (account := accounts.get(digits(item["accountNumber"]))):
		unknown.add(item["accountNumber"])
		return 0
	values = {
		"date": getdate(convert_utc_to_timezone(get_datetime(item["transactionAt"]).replace(tzinfo=None), "Asia/Seoul")),
		"deposit": flt(item["amount"]) if item["transactionType"] == "DEPOSIT" else 0,
		"withdrawal": flt(item["amount"]) if item["transactionType"] == "WITHDRAW" else 0,
	}
	if not doc and (received := _received_elsewhere(settings, account, values)):
		frappe.db.set_value("Bank Transaction", received, "transaction_id", transaction_id, update_modified=False)
		return 0
	if doc:
		if all(doc.get(k) == v for k, v in values.items()):
			return 0
		if not _withdraw(doc, "은행 조회 서비스에서 거래일이나 금액이 바뀐 거래입니다. 대사 내용을 확인하세요."):
			return 0
	new = frappe.get_doc(
		doctype="Bank Transaction",
		bank_account=account,
		company=settings.company,
		currency=item["currencyCode"],
		description=item["description"],
		bank_party_name=item["description"],
		transaction_id=transaction_id,
		**values,
	)
	new.flags.ignore_permissions = True
	new.insert()
	new.submit()
	return 0 if doc else 1


def _received_elsewhere(settings, account, values):
	"""수집 서비스를 바꾸면 같은 거래가 다른 번호로 다시 옵니다. 이전 서비스로 받은 거래를 찾습니다."""
	other = ("bolta-" if settings.bank_provider == "바로빌" else "barobill-") + ("test-" if settings.test_mode else "")
	filters = {"bank_account": account, **values, "docstatus": (">", 0), "transaction_id": ("like", f"{other}%")}
	for row in frappe.get_all("Bank Transaction", filters, ["name", "transaction_id"], order_by="creation"):
		replaced = row.transaction_id.endswith(f"-{row.name}")
		if not replaced and (settings.test_mode or not row.transaction_id.startswith(f"{other}test-")):
			return row.name


def _withdraw(doc, message):
	if doc.payment_entries:  # 이미 대사한 거래는 사람이 판단합니다.
		_comment_once(doc, message)
		return False
	doc.flags.ignore_permissions = True
	doc.cancel()
	doc.db_set("transaction_id", f"{doc.transaction_id}-{doc.name}")
	return True


def _collect(settings):
	with filelock(f"korea_collect_{frappe.scrub(settings.name)}", timeout=5):
		# 잠금을 기다리는 동안 다른 작업이 저장한 내용이 보이도록 조회 시점을 새로 잡습니다.
		frappe.db.rollback()
		settings.reload()
		messages, errors = [], []

		def run(label, collect):
			try:
				return collect(settings, errors)
			except Exception as e:  # 한쪽이 실패해도 다른 자료는 가져옵니다.
				frappe.db.rollback()
				frappe.log_error("외부 자료 수집 실패", frappe.get_traceback(), reference_doctype=SETTINGS, reference_name=settings.name)
				errors.append(f"{label}: {frappe.utils.strip_html(str(e))[:300] or type(e).__name__}")

		if settings.purchase_provider and (count := run("매입 세금계산서", collect_purchases)) is not None:
			messages.append(f"매입 세금계산서 {count}건을 새로 가져왔습니다.")
		if settings.bank_provider and (result := run("은행 입출금", collect_bank)):
			messages.append(f"은행 거래 {result[0]}건을 새로 가져왔습니다.")
			if result[1]:
				messages.append(
					f"은행 계좌로 등록하지 않은 계좌는 제외했습니다: {', '.join(sorted(result[1]))}. "
					"계좌번호와 회사 계정을 넣어 등록하면 다음 수집 때 지난 내역까지 가져옵니다."
				)
		if errors:
			messages.append(f"가져오지 못한 자료가 {len(errors)}건 있습니다. 다음 수집 때 다시 시도합니다.")
			messages += errors[:10]
		frappe.db.set_value(SETTINGS, settings.name, "collect_error", "\n".join(errors[:20]) or None, update_modified=False)
		frappe.db.commit()
		return messages


@frappe.whitelist(methods=["POST"])
def collect_now(company: str | None = None):
	company = company or frappe.defaults.get_user_default("Company")
	name = frappe.db.exists(SETTINGS, {"company": company})
	settings = frappe.get_doc(SETTINGS, name) if name else None
	if not settings or not (settings.purchase_provider or settings.bank_provider):
		frappe.throw("외부 서비스 설정에서 매입 세금계산서나 은행 입출금을 가져올 서비스를 먼저 고르세요.")
	frappe.has_permission("Purchase Invoice", "create", throw=True)
	frappe.has_permission("Company", "read", settings.company, throw=True)
	messages, requested = _collect(settings), False
	for path, provider in (("/expenses:sync", settings.purchase_provider), ("/bankAccounts:sync", settings.bank_provider)):
		if provider != "볼타":
			continue
		requested = True
		try:
			_call(settings, "POST", path)
		except ServiceError as e:
			if e.code not in ("SYNC_IN_PROGRESS", "RATE_LIMITED"):
				messages.append(str(e))
	if requested:
		messages.append("볼타에 최신 내역 수집을 요청했습니다. 몇 분 뒤 다시 누르면 새 내역이 들어옵니다.")
	frappe.msgprint("<br>".join(frappe.utils.escape_html(m) for m in messages), title="자료 수집", indicator="green")


def collect_all():
	"""운영 환경으로 설정한 회사의 내역을 한 시간마다 가져옵니다. 오류는 설정 화면에 남습니다."""
	for name in frappe.get_all(SETTINGS, {"test_mode": 0}, pluck="name"):
		settings = frappe.get_doc(SETTINGS, name)
		if not (settings.purchase_provider or settings.bank_provider):
			continue
		try:
			_collect(settings)
		except Exception:
			frappe.db.rollback()
			frappe.log_error("외부 자료 수집 실패", frappe.get_traceback(), reference_doctype=SETTINGS, reference_name=name)


@frappe.whitelist(methods=["POST"])
def barobill_url(company: str, kind: str):
	"""카드, 계좌, 홈택스, 공동인증서를 등록하는 바로빌 화면 주소입니다. 비밀번호는 바로빌에만 입력합니다."""
	settings = frappe.get_doc(SETTINGS, {"company": company})
	settings.check_permission("write")
	return barobill.client(settings).url(*barobill.URLS[kind])


def reset_bank_cursor(doc, method=None):
	"""계좌를 새로 등록하면 지난 내역까지 다시 받습니다. 이미 있는 거래는 건너뜁니다."""
	if doc.company and any(doc.has_value_changed(f) for f in ("bank_account_no", "company", "disabled", "account", "is_company_account")):
		frappe.db.set_value(SETTINGS, {"company": doc.company}, "bank_cursor", None, update_modified=False)


# 매입 청구서 연결


def _verify(doc, invoice):
	"""세금계산서와 청구서가 같은 거래인지 확인합니다. 세액은 품목별 반올림 차이만 허용합니다."""
	if doc.is_test:
		frappe.throw("테스트 환경에서 받은 예시 자료입니다. 이 자료로 만든 청구서는 확정하거나 연결할 수 없습니다.")
	number = digits(doc.supplier_tax_id)
	if invoice.company != doc.company:
		frappe.throw("세금계산서와 청구서의 회사가 다릅니다.")
	if number and digits(frappe.db.get_value("Supplier", invoice.supplier, "tax_id")) != number:
		frappe.throw(f"청구서 공급업체의 사업자등록번호가 세금계산서({doc.supplier_tax_id})와 다릅니다.")
	if flt(invoice.base_net_total) != flt(doc.supply_amount) or abs(
		flt(invoice.base_total_taxes_and_charges) - flt(doc.tax_amount)
	) > len(invoice.items):
		frappe.throw(
			f"청구서 금액이 세금계산서와 다릅니다. 세금계산서 공급가액 {flt(doc.supply_amount):,.0f}원, 세액 {flt(doc.tax_amount):,.0f}원."
		)


def _link(doc, invoice):
	doc.db_set({"purchase_invoice": invoice, "status": "처리 완료"})
	values = {"kr_purchase_tax_invoice": doc.name, "kr_tax_document": "전자(세금)계산서"}
	# 수정 시각이 바뀌면 열어 둔 화면에서 취소나 저장이 막힙니다.
	frappe.db.set_value("Purchase Invoice", invoice, values, update_modified=False)
	return values


def _candidates(doc):
	"""거래처, 작성일자, 금액이 모두 같고 아직 연결하지 않은 확정 청구서입니다."""
	invoices = frappe.get_all(
		"Purchase Invoice",
		{
			"company": doc.company,
			"docstatus": 1,
			"base_net_total": doc.supply_amount,
			"base_total_taxes_and_charges": doc.tax_amount,
			"kr_purchase_tax_invoice": ("is", "not set"),
		},
		["name", "supplier", "bill_date", "posting_date"],
	)
	number = digits(doc.supplier_tax_id)
	if not number:
		return []
	return [
		i.name
		for i in invoices
		if (i.bill_date or i.posting_date) == getdate(doc.write_date)
		and digits(frappe.get_cached_value("Supplier", i.supplier, "tax_id")) == number
	]


def _match(doc):
	if len(found := _candidates(doc)) == 1:
		_link(doc, found[0])


def check_purchase_invoice(doc, method=None):
	name = doc.get("kr_purchase_tax_invoice")
	if not name:
		return
	filters = {"kr_purchase_tax_invoice": name, "docstatus": ("<", 2), "name": ("!=", doc.name)}
	if other := frappe.db.exists("Purchase Invoice", filters):
		frappe.throw(f"세금계산서 {name}(으)로 만든 매입 청구서가 이미 있습니다: {other}")


def on_submit_purchase_invoice(doc, method=None):
	if doc.get("kr_purchase_tax_invoice"):
		_verify(frappe.get_doc(DOCTYPE, doc.kr_purchase_tax_invoice), doc)
		doc.update(_link(frappe.get_doc(DOCTYPE, doc.kr_purchase_tax_invoice), doc.name))
		return
	filters = {
		"company": doc.company,
		"status": "미처리",
		"is_test": 0,
		"write_date": doc.bill_date or doc.posting_date,
		"supply_amount": doc.base_net_total,
		"tax_amount": doc.base_total_taxes_and_charges,
	}
	number = digits(frappe.get_cached_value("Supplier", doc.supplier, "tax_id"))
	found = [r for r in frappe.get_all(DOCTYPE, filters, ["name", "supplier_tax_id"]) if digits(r.supplier_tax_id) == number]
	if number and len(found) == 1:
		doc.update(_link(frappe.get_doc(DOCTYPE, found[0].name), doc.name))


def on_cancel_purchase_invoice(doc, method=None):
	if name := frappe.db.exists(DOCTYPE, {"purchase_invoice": doc.name}):
		frappe.db.set_value(DOCTYPE, name, {"purchase_invoice": None, "status": "미처리"})


def _get_collected(name):
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	doc.check_permission("read")
	frappe.has_permission("Purchase Invoice", "create", throw=True)
	return doc


@frappe.whitelist(methods=["POST"])
def link_purchase_invoice(name: str, purchase_invoice: str):
	doc = _get_collected(name)
	invoice = frappe.get_doc("Purchase Invoice", purchase_invoice)
	invoice.check_permission("submit")
	if doc.purchase_invoice or invoice.get("kr_purchase_tax_invoice"):
		frappe.throw("이미 연결된 문서입니다.")
	if invoice.docstatus != 1:
		frappe.throw("확정한 매입 청구서만 연결할 수 있습니다.")
	_verify(doc, invoice)
	_link(doc, invoice.name)
	if invoice.bill_date != doc.write_date:  # 합계표는 작성일자를 기준으로 집계합니다.
		frappe.db.set_value("Purchase Invoice", invoice.name, "bill_date", doc.write_date, update_modified=False)
		invoice.add_comment("Info", f"세금계산서 {doc.name}을(를) 연결하면서 공급업체 청구일을 {invoice.bill_date or '빈 값'}에서 {doc.write_date}(으)로 바꿨습니다.")


@frappe.whitelist(methods=["POST"])
def set_excluded(name: str, excluded: int):
	doc = _get_collected(name)
	if invoice := _linked_invoice(doc.name):
		frappe.throw(f"매입 청구서 {invoice}와(과) 연결된 세금계산서입니다. 초안이면 먼저 삭제하세요.")
	doc.db_set("status", "제외" if cint(excluded) else "미처리")


@frappe.whitelist()
def find_supplier(name: str):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	if not (number := digits(doc.supplier_tax_id)):
		return None
	return frappe.db.get_value("Supplier", {"tax_id": ("in", (doc.supplier_tax_id, number)), "disabled": 0})


def _lines(doc):
	"""품목 금액을 그대로 옮길 수 없으면 한 줄로 합칩니다."""
	sign = 1 if doc.supply_amount > 0 else -1
	rows = [r for r in doc.items if flt(r.supply_amount)]
	if not rows or sum(r.supply_amount for r in rows) != doc.supply_amount or any(r.supply_amount * sign < 0 for r in rows):
		first = next((r.item_name for r in doc.items if r.item_name), None) or "세금계산서 합계"
		name = f"{first} 외 {len(doc.items) - 1}건" if len(doc.items) > 1 else first
		return [{"item_name": name[:140], "qty": sign, "rate": abs(doc.supply_amount)}]
	lines = []
	for row in rows:
		line = {"item_name": (row.item_name or "품목명 없음")[:140], "description": row.specification or row.item_name}
		# ERPNext는 원화 단가를 원 단위로 반올림하므로 소수 단가는 금액만 옮깁니다.
		if flt(row.qty) * sign > 0 and flt(row.rate) == cint(row.rate) and flt(row.qty) * flt(row.rate) == row.supply_amount:
			lines.append({**line, "qty": row.qty, "rate": row.rate})
		else:
			lines.append({**line, "qty": sign, "rate": abs(row.supply_amount)})
	return lines


@frappe.whitelist(methods=["POST"])
def make_purchase_invoice(name: str, create_supplier: int = 0):
	doc = _get_collected(name)
	if existing := _linked_invoice(doc.name):
		return existing
	if doc.invoice_type not in TEMPLATES:
		frappe.throw("수입세금계산서의 공급가액은 관세 과세가격이라 매입 금액과 다릅니다. 통관 비용은 분개 전표로 입력하고 이 문서는 제외하세요.")
	if not flt(doc.supply_amount):
		frappe.throw("공급가액이 0원입니다. 내용을 확인하고 필요하면 제외하세요.")
	supplier = find_supplier(name)
	if not supplier:
		if not cint(create_supplier):
			frappe.throw(f"사업자등록번호 {doc.supplier_tax_id or '없음'}인 공급업체가 없습니다.")
		supplier = (
			frappe.get_doc(
				doctype="Supplier",
				supplier_name=doc.supplier_name,
				tax_id=doc.supplier_tax_id,
				country=KOREA,
				kr_ceo_name=doc.supplier_ceo,
				kr_business_type=doc.supplier_business_type,
				kr_business_item=doc.supplier_business_item,
			)
			.insert()
			.name
		)
	template = frappe.db.get_value(
		"Purchase Taxes and Charges Template", {"company": doc.company, "title": TEMPLATES[doc.invoice_type], "disabled": 0}
	) or frappe.throw(f"세금 템플릿 '{TEMPLATES[doc.invoice_type]}'이(가) 없습니다.")
	invoice = frappe.get_doc(
		doctype="Purchase Invoice",
		company=doc.company,
		supplier=supplier,
		currency="KRW",
		set_posting_time=1,
		posting_date=doc.write_date,
		bill_no=doc.nts_confirm_number,
		bill_date=doc.write_date,
		due_date=max(getdate(doc.write_date), getdate(today())),
		is_return=1 if doc.supply_amount < 0 else 0,
		remarks=doc.remarks,
		kr_purchase_tax_invoice=doc.name,
		kr_tax_document="전자(세금)계산서",
		taxes_and_charges=template,
		ignore_pricing_rule=1,
	)
	uom = frappe.db.get_single_value("Stock Settings", "stock_uom") or "Nos"
	expense = frappe.get_cached_value("Company", doc.company, "default_expense_account")
	for line in _lines(doc):
		invoice.append("items", {**line, "uom": uom, "stock_uom": uom, "conversion_factor": 1, "expense_account": expense})
	invoice.append_taxes_from_master()
	if flt(doc.tax_amount):  # 세액을 다시 계산하면 1원이 달라질 수 있어 국세청 금액을 그대로 씁니다.
		invoice.taxes[0].update({"charge_type": "Actual", "rate": 0, "tax_amount": doc.tax_amount})
	invoice.insert()
	if (flt(invoice.base_net_total), flt(invoice.base_total_taxes_and_charges)) != (flt(doc.supply_amount), flt(doc.tax_amount)):
		frappe.throw("만든 청구서의 금액이 세금계산서와 다릅니다. 매입 청구서를 직접 입력한 뒤 연결하세요.")
	return invoice.name


# 거래처 조회


def _party_with_number(doctype, name):
	if doctype not in ("Customer", "Supplier"):
		frappe.throw("고객과 공급업체만 조회할 수 있습니다.")
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("write")
	if not is_valid(doc.tax_id):
		frappe.throw("올바른 사업자등록번호를 먼저 입력하고 저장하세요.")
	return doc


@frappe.whitelist(methods=["POST"])
def check_business_status(doctype: str, name: str):
	doc = _party_with_number(doctype, name)
	settings = service_settings(None, "status_provider")
	if settings.status_provider == "바로빌":
		result = barobill.business_status(settings, digits(doc.tax_id))
	else:
		body = {"businessRegistrationNumber": digits(doc.tax_id)}
		result = _call(settings, "POST", "/businessRegistrationStatuses:check", json=body)
	registration, taxation = result["registration"], result.get("taxation") or {}
	status = BUSINESS_STATUS.get(registration["status"], "국세청에 등록되지 않은 번호")
	parts = [status]
	if registration.get("closedOn"):
		parts.append(f"폐업일 {registration['closedOn']}")
	if taxation.get("type"):
		parts.append(TAXATION.get(taxation["type"], "기타 과세유형"))
	text = ", ".join(parts)
	doc.db_set({"kr_business_status": text, "kr_business_status_date": today()})
	return {"status": text, "active": registration["status"] == "ACTIVE"}


def split_address(address):
	"""도로명주소를 시/도, 시/군/구, 나머지로 나눕니다. 세종시는 시/군/구가 없습니다."""
	words = address.split()
	state = [words.pop(0)] if len(words) > 1 and re.search(r"(시|도)$", words[0]) else []
	city = []
	while len(words) > 1 and re.search(r"(시|군|구)$", words[0]) and len(city) < 2:
		city.append(words.pop(0))
	if not city:
		state, city = [], state
	return " ".join(state), " ".join(city), " ".join(words)


@frappe.whitelist(methods=["POST"])
def fill_business_profile(doctype: str, name: str):
	"""비어 있는 칸만 채웁니다. 볼타만 제공하는 기능입니다."""
	doc = _party_with_number(doctype, name)
	settings = service_settings(None, "status_provider", "볼타")
	profile = _call(settings, "GET", f"/businessProfiles/{digits(doc.tax_id)}")
	industry, contact = profile.get("industry") or {}, profile.get("contact") or {}
	filled, masked = [], []
	for field, label, value in (
		("kr_ceo_name", "대표자명", profile.get("representativeName")),
		("kr_business_type", "업태", industry.get("businessType")),
		("kr_business_item", "종목", industry.get("businessItem")),
	):
		if value and "*" in value:  # 개인정보라서 볼타가 일부를 가린 값입니다.
			masked.append(label)
		elif value and not doc.get(field):
			doc.set(field, value)
			filled.append(label)
	doc.save()

	address = profile.get("address") or {}
	linked = {"link_doctype": doctype, "link_name": name, "parenttype": "Address"}
	if address.get("roadAddress") and not frappe.db.exists("Dynamic Link", linked):
		state, city, line = split_address(address["roadAddress"])
		frappe.get_doc(
			doctype="Address",
			address_title=doc.get("customer_name") or doc.get("supplier_name"),
			address_type="Billing",
			address_line1=line,
			city=city or "-",
			state=state,
			pincode=address.get("postalCode"),
			country=KOREA,
			phone=contact.get("phone"),
			links=[{"link_doctype": doctype, "link_name": name}],
		).insert()
		filled.append("주소")
	return {"organization": profile.get("organizationName"), "filled": filled, "masked": masked}
