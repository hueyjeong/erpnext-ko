"""법인카드 사용 내역을 모아 계정과목을 정하고 회계 전표로 만듭니다."""

import hashlib
import hmac

import frappe
from frappe.utils import cint, flt, get_datetime, getdate
from frappe.utils.password import get_encryption_key
from frappe.utils.synchronization import filelock

from erpnext_korea import barobill
from erpnext_korea.business_number import digits
from erpnext_korea.collect import SETTINGS, _comment_once, _save_items, service_settings
from erpnext_korea.providers import ServiceError

CARD, TRANSACTION = "Korea Company Card", "Korea Card Transaction"
STORE_TAX_TYPES = {
	"1": "일반과세자",
	"2": "간이과세자",
	"4": "면세사업자",
	"5": "과세특례자",
	"6": "비영리",
	"7": "간이과세자 (세금계산서 발급)",
	"8": "고유번호",
}
DEDUCTIBLE_STORES = ("일반과세자", "간이과세자 (세금계산서 발급)")
ENTERTAINMENT = ("기업업무추진비", "접대비")
NO_STORE = "가맹점 정보 없음"


def mask(number):
	number = digits(number)
	return f"{number[:4]}-****-****-{number[-4:]}"


def fingerprint(number):
	"""앞뒤 4자리가 같은 카드를 구분하는 값입니다. 사이트의 암호화 키로 만들어 카드번호를 되돌릴 수 없습니다."""
	return hmac.new(get_encryption_key().encode(), digits(number).encode(), hashlib.sha256).hexdigest()


def is_cancelled(approval_type):
	return any(word in (approval_type or "") for word in ("취소", "환불"))


# 수집


def _sync_card(settings, row):
	masked, key = mask(row["CardNum"]), fingerprint(row["CardNum"])
	if name := frappe.db.exists(CARD, {"company": settings.company, "card_key": key}):
		return name
	# 가린 번호로 직접 등록해 둔 카드
	if name := frappe.db.exists(CARD, {"company": settings.company, "card_number": masked, "card_key": ("is", "not set")}):
		frappe.db.set_value(CARD, name, "card_key", key, update_modified=False)
		return name
	payment_account = frappe.db.get_value("Account", {"company": settings.company, "account_name": "미지급금", "is_group": 0})
	if not payment_account:
		raise ServiceError("미지급금 계정이 없습니다. 법인카드에서 카드를 먼저 등록하고 결제 계정을 정하세요.")
	return (
		frappe.get_doc(
			doctype=CARD,
			company=settings.company,
			card_name=row.get("Alias") or f"{row['CardCompanyName']} {masked[-4:]}",
			issuer=row["CardCompanyName"],
			card_number=row["CardNum"],  # 저장할 때 가립니다.
			payment_account=payment_account,
		)
		.insert(ignore_permissions=True)
		.name
	)


def _collect(settings):
	errors, count = [], 0
	with filelock(f"korea_collect_{frappe.scrub(settings.name)}", timeout=5):
		frappe.db.rollback()
		settings.reload()

		def run(label, collect):
			try:
				return collect()
			except Exception as e:  # 카드 하나가 실패해도 다른 카드는 가져옵니다.
				frappe.db.rollback()
				frappe.log_error("카드 내역 수집 실패", frappe.get_traceback(), reference_doctype=SETTINGS, reference_name=settings.name)
				errors.append(f"{label}: {frappe.utils.strip_html(str(e))[:300] or type(e).__name__}")

		for row in run("카드 목록", lambda: barobill.cards(settings)) or []:
			label = f"{row['CardCompanyName']} {mask(row['CardNum'])}"
			count += run(label, lambda row=row: _collect_card(settings, row, errors)) or 0
		frappe.db.set_value(SETTINGS, settings.name, "card_error", "\n".join(errors[:20]) or None, update_modified=False)
		frappe.db.commit()
	return count, errors


def _collect_card(settings, row, errors):
	card = _sync_card(settings, row)
	frappe.db.commit()
	doc = frappe.db.get_value(CARD, card, ["disabled", "collected_to"], as_dict=True)
	if doc.disabled:
		return 0
	start, end = barobill.period(doc.collected_to and str(doc.collected_to), settings.collect_from)
	count, received, before = 0, False, len(errors)
	for page in barobill.card_transactions(settings, row, start, end):
		items = [{**item, "id": item["HistoryKey"]} for item in page]
		count += _save_items(items, lambda item: _save(settings, card, row, item), errors)[0]
		received = received or bool(items)
		frappe.db.commit()
	if len(errors) == before and (received or doc.collected_to):
		frappe.db.set_value(CARD, card, "collected_to", end, update_modified=False)
		frappe.db.commit()
	return count


def _values(row, item):
	"""바로빌 내역을 원화 금액으로 정리합니다. 승인내역의 해외 결제는 원화 금액이 없을 수 있습니다."""
	currency = item.get("CurrencyCode") or "KRW"
	total, foreign = flt(item["ApprovalAmount"]), flt(item.get("ForeignApprovalAmount"))
	if row["CollectTarget"] == "APPROVAL" and currency != "KRW":
		total, foreign = (foreign, total) if row["CardCompanyCode"] == "BC" else (0, total)
	sign = -1 if is_cancelled(item["ApprovalType"]) or total < 0 or foreign < 0 else 1
	used_at = item.get("ApprovalDT") or item["UseDate"]
	return {
		"used_at": get_datetime(f"{used_at[:8]} {used_at[8:].ljust(6, '0')}"),
		"approval_type": item["ApprovalType"],
		"approval_number": item.get("ApprovalNum"),
		"store_name": item.get("StoreName") or NO_STORE,
		"store_tax_id": item.get("StoreCorpNum"),
		"store_tax_type": STORE_TAX_TYPES.get(item.get("StoreTaxType"), ""),
		"store_business_type": item.get("StoreBizType"),
		"store_address": item.get("StoreAddr"),
		"installment": item.get("InstallmentMonths"),
		"currency": currency,
		"foreign_amount": abs(foreign) * sign,
		"total_amount": abs(total) * sign,
		"tax_amount": abs(flt(item.get("Tax"))) * sign,
		"service_charge": abs(flt(item.get("ServiceCharge"))) * sign,
	}


def _save(settings, card, row, item):
	if item["ApprovalType"] == "거절":
		return 0
	values = _values(row, item)
	# 내역 번호는 승인과 매입, 테스트와 운영에서 서로 겹칠 수 있습니다.
	prefix = ("test-" if settings.test_mode else "") + row["CollectTarget"].lower()
	external_id = f"{prefix}-{item['HistoryKey']}"
	name = frappe.db.exists(TRANSACTION, {"card": card, "external_id": external_id}) or _same_transaction(settings, card, values, prefix)
	if name:
		return _update(frappe.get_doc(TRANSACTION, name), external_id, values)
	doc = frappe.get_doc(
		doctype=TRANSACTION, company=settings.company, source="바로빌", is_test=settings.test_mode, card=card, external_id=external_id, **values
	)
	doc.status, doc.note = "확인 필요", None
	if not doc.total_amount:
		doc.note = "해외 결제입니다. 카드사가 청구한 원화 금액을 입력하세요."
	elif doc.currency == "KRW" and "해외" in (item.get("UseLocation") or "") and not item.get("CurrencyCode"):
		doc.note = "통화를 알 수 없는 해외 결제입니다. 원화 금액이 맞는지 확인하세요."
	elif doc.total_amount < 0 and not _original(doc):
		doc.note = "취소 내역인데 원래 승인 내역이 없습니다. 이미 처리한 결제인지 확인하세요."
	elif doc.approval_type != "승인" and not is_cancelled(doc.approval_type):
		doc.note = f"처음 보는 승인 구분입니다: {doc.approval_type}. 결제인지 취소인지 확인하세요."
	else:
		doc.status = "미처리"
	doc.insert(ignore_permissions=True)
	return 1


def _same_transaction(settings, card, values, prefix):
	"""엑셀로 먼저 올렸거나, 승인내역과 매입내역 중 다른 쪽으로 이미 받은 같은 결제입니다."""
	if not values["approval_number"]:
		return None
	filters = {
		"card": card,
		"approval_number": values["approval_number"],
		"used_date": getdate(values["used_at"]),
		"is_test": cint(settings.test_mode),
	}
	if values["currency"] != "KRW" and values["foreign_amount"]:  # 원화 금액은 매입할 때 환율로 달라집니다.
		filters.update({"currency": values["currency"], "foreign_amount": values["foreign_amount"]})
	else:
		filters["total_amount"] = values["total_amount"]
	for row in frappe.get_all(TRANSACTION, filters, ["name", "external_id"], order_by="creation"):
		if not (row.external_id or "").startswith(f"{prefix}-"):
			return row.name


def _original(doc):
	if flt(doc.total_amount) >= 0 or not doc.approval_number:
		return None
	filters = {"card": doc.card, "approval_number": doc.approval_number, "total_amount": (">", 0), "is_test": cint(doc.is_test)}
	return frappe.db.get_value(TRANSACTION, filters, ["name", "expense_account", "deductible"], as_dict=True, order_by="used_at desc")


def _update(doc, external_id, values):
	if doc.external_id != external_id:
		doc.db_set("external_id", external_id, update_modified=False)
	if not doc.journal_entry:
		# 세액과 가맹점 정보는 카드사가 나중에 채우기도 합니다.
		fields = ("tax_amount", "store_tax_id", "store_tax_type", "store_business_type", "store_address")
		late = {k: values[k] for k in fields if values[k] and not doc.get(k)}
		if flt(doc.total_amount) != values["total_amount"]:
			late.pop("tax_amount", None)
		if late:
			doc.update(late)
			if "tax_amount" in late or "store_tax_type" in late:
				set_defaults(doc)
			doc.save(ignore_permissions=True)
	if flt(doc.total_amount) == values["total_amount"] or not values["total_amount"]:
		return 0
	change = f"카드사 내역이 바뀌었습니다: {doc.approval_type} {flt(doc.total_amount):,.0f}원 → {values['approval_type']} {values['total_amount']:,.0f}원."
	# 사용자가 확인하고 금액을 고친 내역을 수집할 때마다 다시 막지 않도록 한 번만 알립니다.
	if _comment_once(doc, change):
		if doc.journal_entry:
			doc.db_set("note", f"{change} 이미 만든 전표를 확인하고 이 메모를 지우세요.")
		else:
			doc.db_set({"status": "확인 필요", "note": f"{change} 금액을 확인해 고치거나 제외하세요."})
	return 0


@frappe.whitelist(methods=["POST"])
def collect_now(company: str | None = None):
	settings = service_settings(company, "card_provider")
	frappe.has_permission(TRANSACTION, "create", throw=True)
	frappe.has_permission("Company", "read", settings.company, throw=True)
	count, errors = _collect(settings)
	lines = [f"카드 내역 {count}건을 새로 가져왔습니다.", *errors[:10]]
	changed = frappe.db.count(TRANSACTION, {"company": settings.company, "status": "전표 완료", "note": ("is", "set")})
	if changed:
		lines.append(f"전표를 만든 뒤 카드사 내역이 바뀐 결제가 {changed}건 있습니다. '확인할 내용'이 있는 내역을 확인하세요.")
	frappe.msgprint("<br>".join(frappe.utils.escape_html(m) for m in lines), title="카드 내역", indicator="orange" if errors else "green")


def collect_all():
	"""바로빌은 새벽에 한 번 수집하므로 아침에 한 번 가져옵니다."""
	for name in frappe.get_all(SETTINGS, {"test_mode": 0, "card_provider": ("is", "set")}, pluck="name"):
		try:
			_collect(frappe.get_doc(SETTINGS, name))
		except Exception:
			frappe.db.rollback()
			frappe.log_error("카드 내역 수집 실패", frappe.get_traceback(), reference_doctype=SETTINGS, reference_name=name)


# 정리와 전표


def set_defaults(doc):
	"""취소는 원래 결제를, 나머지는 같은 가맹점의 지난 내역을 따라 계정과목과 공제 여부를 정합니다."""
	original = _original(doc)
	previous = original or _last_at_store(doc)
	if not doc.expense_account:
		doc.expense_account = previous and previous.expense_account
	if doc.deductible or not flt(doc.tax_amount):
		return
	eligible = doc.store_tax_type in DEDUCTIBLE_STORES
	if previous and (original or eligible or not doc.store_tax_type):
		doc.deductible = cint(previous.deductible)
	else:
		doc.deductible = cint(eligible)


def _last_at_store(doc):
	if not doc.store_tax_id and doc.store_name in (None, "", NO_STORE):
		return None
	filters = {"company": doc.company, "expense_account": ("is", "set"), "name": ("!=", doc.name or ""), "tax_amount": (">", 0)}
	filters.update({"store_tax_id": doc.store_tax_id} if doc.store_tax_id else {"store_name": doc.store_name})
	fields = ["expense_account", "deductible"]
	if last := frappe.db.get_value(TRANSACTION, filters, fields, as_dict=True, order_by="used_at desc"):
		return last
	# 세액이 있던 결제가 없으면 공제 여부는 참고할 수 없어 계정만 따릅니다.
	del filters["tax_amount"]
	last = frappe.db.get_value(TRANSACTION, filters, fields, as_dict=True, order_by="used_at desc")
	if last:
		last.deductible = doc.store_tax_type in DEDUCTIBLE_STORES
	return last


def _get_all(names):
	names = frappe.parse_json(names) if isinstance(names, str) else names
	docs = [frappe.get_doc(TRANSACTION, name, for_update=True) for name in names]
	for doc in docs:
		doc.check_permission("write")
	return docs


@frappe.whitelist(methods=["POST"])
def set_account(names: str | list, expense_account: str, deductible: str | None = None):
	without_tax = []
	for doc in _get_all(names):
		if doc.journal_entry:
			frappe.throw(f"{doc.name}은(는) 이미 전표를 만들었습니다. 전표를 취소한 뒤 바꾸세요.")
		doc.expense_account = expense_account
		if deductible:
			doc.deductible = cint(deductible == "공제")
		doc.save()
		if deductible == "공제" and not doc.deductible:
			without_tax.append(doc.store_name)
	if without_tax:
		names = frappe.utils.escape_html(", ".join(without_tax))
		frappe.msgprint(f"부가세가 없거나 공제받을 수 없는 계정이라 공제로 바꾸지 않은 내역: {names}", indicator="orange")


@frappe.whitelist(methods=["POST"])
def set_status(names: str | list, status: str):
	if status not in ("미처리", "제외"):
		frappe.throw("바꿀 수 없는 상태입니다.")
	for doc in _get_all(names):
		if doc.journal_entry:
			frappe.throw(f"{doc.name}은(는) 이미 전표를 만들었습니다.")
		doc.db_set({"status": status, "note": None})


@frappe.whitelist(methods=["POST"])
def make_journal_entries(names: str | list):
	"""내역마다 전표를 하나씩 만들어 확정합니다. 잘못된 내역은 건너뛰고 이유를 알려 줍니다."""
	frappe.has_permission("Journal Entry", "submit", throw=True)
	made, errors = 0, []
	for doc in _get_all(names):
		if doc.status == "전표 완료":
			continue
		frappe.db.savepoint("korea_card")
		try:
			_make_journal_entry(doc)
			made += 1
		except frappe.ValidationError as e:
			frappe.db.rollback(save_point="korea_card")
			frappe.clear_last_message()
			errors.append(f"{doc.name} {doc.store_name}: {frappe.utils.strip_html(str(e))}")
	return {"made": made, "errors": [frappe.utils.escape_html(e) for e in errors]}


def _make_journal_entry(doc):
	if doc.is_test:
		frappe.throw("테스트 환경에서 받은 내역은 전표로 만들 수 없습니다.")
	if doc.status != "미처리":
		frappe.throw(f"'{doc.status}' 상태입니다. 내용을 확인하고 미처리로 바꾼 뒤 만드세요.")
	if not doc.expense_account:
		frappe.throw("계정과목을 정하세요.")
	if doc.cancelled_entry and frappe.db.exists("Journal Entry", {"amended_from": doc.cancelled_entry, "docstatus": 0}):
		frappe.throw(f"취소한 전표 {doc.cancelled_entry}을(를) 고친 초안이 있습니다. 초안을 확정하면 이 내역과 연결됩니다.")
	if (original := _original(doc)) and cint(original.deductible) != cint(doc.deductible):
		frappe.throw(f"원래 결제 {original.name}과(와) 부가세 공제 여부가 다릅니다. 부가세와 공제 여부를 원래 결제에 맞추세요.")
	payment_account, card_name = frappe.db.get_value(CARD, doc.card, ["payment_account", "card_name"])
	if not payment_account:
		frappe.throw(f"카드 {card_name}의 결제 계정을 정하세요.")
	total = flt(doc.total_amount)
	tax = flt(doc.tax_amount) if doc.deductible else 0
	cost_center = doc.cost_center or frappe.get_cached_value("Company", doc.company, "cost_center")
	remark = " ".join(filter(None, [doc.store_name, doc.remarks]))
	rows = [(doc.expense_account, total - tax), (payment_account, -total)]
	if tax:
		rows.insert(1, (_vat_account(doc.company), tax))
	entry = frappe.get_doc(
		doctype="Journal Entry",
		voucher_type="Credit Card Entry",
		company=doc.company,
		posting_date=getdate(doc.used_at),
		cheque_no=doc.approval_number or doc.name,
		cheque_date=getdate(doc.used_at),
		user_remark=f"{card_name} {remark}",
		accounts=[
			{
				"account": account,
				"debit_in_account_currency": max(amount, 0),
				"credit_in_account_currency": max(-amount, 0),
				"cost_center": cost_center,
				"user_remark": remark,
			}
			for account, amount in rows
		],
	)
	entry.insert()
	entry.submit()
	doc.db_set({"journal_entry": entry.name, "status": "전표 완료", "note": None})


def _vat_account(company):
	return frappe.db.get_value("Account", {"company": company, "account_name": "부가세대급금", "is_group": 0}) or frappe.throw(
		"부가세대급금 계정이 없습니다. 공제를 끄거나 계정을 만드세요."
	)


def on_cancel_journal_entry(doc, method=None):
	if name := frappe.db.exists(TRANSACTION, {"journal_entry": doc.name}):
		note = f"전표 {doc.name}을(를) 취소했습니다."
		frappe.db.set_value(TRANSACTION, name, {"journal_entry": None, "cancelled_entry": doc.name, "status": "미처리", "note": note})


def on_submit_journal_entry(doc, method=None):
	"""취소한 카드 전표를 고쳐 확정하면 카드 내역을 새 전표에 연결합니다."""
	if not doc.amended_from:
		return
	row = frappe.db.get_value(TRANSACTION, {"cancelled_entry": doc.amended_from}, ["name", "journal_entry", "company", "total_amount", "tax_amount", "deductible"], as_dict=True, for_update=True)
	if not row:
		return
	if row.journal_entry:
		frappe.throw(f"카드 내역 {row.name}은(는) 이미 전표 {row.journal_entry}을(를) 만들었습니다.")
	vat_account = frappe.db.get_value("Account", {"company": row.company, "account_name": "부가세대급금", "is_group": 0})
	vat = sum(flt(r.debit) - flt(r.credit) for r in doc.accounts if r.account == vat_account)
	if flt(doc.total_debit) != abs(flt(row.total_amount)) or vat != (flt(row.tax_amount) if row.deductible else 0):
		frappe.throw(f"금액이나 부가세가 카드 내역 {row.name}과(와) 다릅니다. 이 초안을 삭제하고, 카드 내역을 고친 뒤 전표를 새로 만드세요.")
	frappe.db.set_value(TRANSACTION, row.name, {"journal_entry": doc.name, "status": "전표 완료", "note": None})
