"""바로빌 SOAP API입니다. 조회 결과는 볼타와 같은 모양으로 바꿔 수집 코드를 함께 씁니다."""

import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

import frappe
import requests
from frappe.utils import add_days, flt, getdate, now, time_diff_in_seconds

from erpnext_korea.business_number import digits
from erpnext_korea.providers import IssueRejected, ServiceError

HOSTS = {True: "https://testws.baroservice.com", False: "https://ws.baroservice.com"}
NAMESPACE = "http://ws.baroservice.com/"
SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
PAGE_SIZE = 100
AMEND_CODES = {"공급가액 변동": "2", "환입": "3", "계약의 해제": "4"}
AMEND_REASONS = {
	"1": "MISSPELLED",
	"2": "CHANGE_SUPPLY_COST",
	"3": "RETURNED",
	"4": "TERMINATION",
	"5": "LOCAL_LETTER_OF_CREDIT",
	"6": "DOUBLE_ISSUANCE",
}
CORP_STATES = {"1": "ACTIVE", "2": "SUSPENDED", "3": "CLOSED"}
TAX_TYPES = {
	"1": "GENERAL",
	"2": "SIMPLIFIED_RECEIPT_ISSUER",
	"4": "TAX_FREE",
	"5": "SPECIAL_TAXPAYER",
	"6": "NONPROFIT",
	"7": "SIMPLIFIED_TAX_INVOICE_ISSUER",
	"8": "UNIQUE_NUMBER_ORGANIZATION",
}


def _append(parent, tag, value):
	if value is None:
		return
	for item in value if isinstance(value, list) else [value]:
		element = ET.SubElement(parent, tag)
		if isinstance(item, dict):
			for key, child in item.items():
				_append(element, key, child)
		else:
			element.text = str(item).lower() if isinstance(item, bool) else str(item)


def record(element):
	return {child.tag: (child.text or "").strip() for child in element}


class Client:
	def __init__(self, settings, company_number):
		self.key = settings.get_password("barobill_cert_key")
		self.user = settings.barobill_user_id
		self.host = HOSTS[bool(settings.test_mode)]
		self.number = company_number

	def call(self, service, method, **params):
		"""결과 요소를 돌려줍니다. 응답을 받지 못하면 status가 빈 ServiceError입니다."""
		envelope = ET.Element("soap:Envelope", {"xmlns:soap": SOAP})
		request = ET.SubElement(ET.SubElement(envelope, "soap:Body"), method, {"xmlns": NAMESPACE})
		_append(request, "CERTKEY", self.key)
		for key, value in params.items():
			_append(request, key, value)
		try:
			response = requests.post(
				f"{self.host}/{service}.asmx",
				data=ET.tostring(envelope, encoding="utf-8", xml_declaration=True),
				headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{NAMESPACE}{method}"'},
				timeout=60,
			)
			response.raise_for_status()
			root = ET.fromstring(response.content)
		except (requests.RequestException, ET.ParseError) as e:
			raise ServiceError(f"바로빌의 응답을 받지 못했습니다. 잠시 후 다시 시도하세요. ({type(e).__name__})") from None
		for element in root.iter():
			element.tag = element.tag.split("}")[-1]
		result = root.find(f".//{method}Result")
		if result is None:
			raise ServiceError(f"바로빌의 응답에 결과가 없습니다. ({method})")
		return result

	def check(self, code, service):
		"""음수는 오류 번호입니다."""
		code = (code or "").strip()
		if not code.startswith("-"):
			return code
		if code in ("-10001", "-10002"):  # 인증키가 틀리면 오류 문구도 조회할 수 없습니다.
			message = "연동인증키가 올바르지 않습니다. 테스트 환경과 운영 환경의 인증키가 다릅니다."
		else:
			try:
				message = self.call(service, "GetErrString", ErrCode=code).text
			except ServiceError:
				message = "요청을 처리하지 못했습니다."
		error = ServiceError(f"바로빌: {message} ({code})")
		error.code = code
		# -10000은 바로빌 서버 오류라 처리됐는지 알 수 없습니다. 나머지는 요청을 거절한 것입니다.
		error.status = None if code == "-10000" else 400
		raise error

	def accept(self, service, method, **params):
		"""발행, 취소, 삭제 요청입니다. 1이나 2를 받아야 접수된 것입니다."""
		code = self.check(self.call(service, method, **params).text, service)
		if code not in ("1", "2"):
			raise ServiceError(f"바로빌이 알 수 없는 값을 돌려줬습니다. ({method}: {code})")

	def pages(self, service, method, list_tag, **params):
		page = 1
		while True:
			result = self.call(service, method, CorpNum=self.number, **params, CountPerPage=PAGE_SIZE, CurrentPage=page, **self._order(method))
			self.check(result.findtext("CurrentPage"), service)
			yield [record(row) for row in result.findall(f"{list_tag}/*")]
			if page >= int(result.findtext("MaxPageNum") or 0):
				return
			page += 1

	@staticmethod
	def _order(method):
		return {} if "TaxInvoice" in method else {"OrderDirection": 1}

	def url(self, service, method, user_field):
		"""60초 동안만 열리는 바로빌 관리 화면 주소입니다."""
		result = self.call(service, method, CorpNum=self.number, **{user_field: self.user}, PWD="")
		return self.check(result.text, service)


def client(settings):
	return Client(settings, digits(frappe.get_cached_value("Company", settings.company, "tax_id")))


# 전자세금계산서


class BarobillTaxInvoice:
	TAX_TYPES = {"과세": 1, "영세": 2, "면세": 3}

	def __init__(self, settings):
		self.settings = settings

	def issue(self, key, data):
		s, b, original = data["supplier"], data["buyer"], data["original"]
		api = Client(self.settings, s["number"])

		def party(p, user=None, key=None):
			return {
				"ContactID": user,
				"CorpNum": p["number"],
				"MgtNum": key,
				"CorpName": p["name"].replace("㈜", "(주)"),
				"CEOName": p["ceo"],
				"Addr": p["address"],
				"BizClass": p["business_item"],
				"BizType": p["business_type"],
				"ContactName": p["contact_name"] or p["ceo"],
				"Email": p["email"],
			}

		date = data["date"].strftime("%Y%m%d")
		invoice = {
			"InvoicerParty": party(s, api.user, key),
			"InvoiceeParty": party(b),
			"IssueDirection": 1,
			"TaxInvoiceType": 2 if data["tax_type"] == "면세" else 1,
			"TaxType": self.TAX_TYPES[data["tax_type"]],
			"TaxCalcType": 1,
			"PurposeType": 1 if data["purpose"] == "영수" else 2,
			"ModifyCode": AMEND_CODES[data["reason"]] if data["reason"] else None,
			"WriteDate": date,
			"AmountTotal": data["supply"],
			"TaxTotal": data["tax"],
			"TotalAmount": data["supply"] + data["tax"],
			"Remark1": original.nts_confirm_number if data["reason"] else None,
			"TaxInvoiceTradeLineItems": {
				"TaxInvoiceTradeLineItem": [
					{
						"PurchaseExpiry": date,
						"Name": item["name"],
						# 금액만 바꾸는 수정은 수량과 단가를 비웁니다.
						"ChargeableUnit": None if data["reason"] == "공급가액 변동" else f"{item['qty']:.2f}",
						"UnitPrice": None if data["reason"] == "공급가액 변동" else f"{item['rate']:.2f}",
						"Amount": item["supply"],
						"Tax": item["tax"],
					}
					for item in data["items"]
				]
			},
		}
		try:
			api.accept("TI", "RegistAndIssueTaxInvoice", CorpNum=s["number"], Invoice=invoice, SendSMS=False, ForceIssue=False, MailTitle="")
		except ServiceError as e:
			if e.status:
				raise IssueRejected(str(e)) from e
			raise
		return {"status": "전송 중", "external_key": key, "message": ""}

	def status(self, doc, supplier_number):
		api = Client(self.settings, supplier_number)
		state = record(api.call("TI", "GetTaxInvoiceStateEX", CorpNum=supplier_number, MgtKey=doc.name))
		if state.get("BarobillState", "").startswith("-"):
			exists = api.check(api.call("TI", "CheckMgtNumIsExists", CorpNum=supplier_number, MgtKey=doc.name).text, "TI")
			if exists == "2" and not doc.external_key:
				return {"status": "발행 실패", "message": "발행 서비스에 접수되지 않았습니다. 다시 발행할 수 있습니다."}
			api.check(state["BarobillState"], "TI")
		if state["BarobillState"] == "1000":
			return self._discard_draft(api, doc, supplier_number)
		result, sent, message = state.get("NTSSendResult"), state.get("NTSSendState"), ""
		if state["BarobillState"] in ("5013", "5023", "5031"):
			status = "발행 취소"
		elif sent == "5":
			# 바로빌에는 발급된 채로 남아 나중에 전송될 수 있으므로 다시 발행하지 못하게 합니다.
			status, message = "확인 필요", "국세청에 전송하지 못했습니다. 바로빌에서 다시 전송하거나 발급을 취소한 뒤 상태를 확인하세요."
		elif sent == "4" and result and result != "SUC001":
			status, message = "전송 실패", f"국세청 전송 결과: {result}"
		else:
			status = "전송 성공" if sent == "4" and result else "전송 중"
		return {"status": status, "external_key": doc.name, "nts_confirm_number": state.get("NTSSendKey") or None, "message": message}

	@staticmethod
	def _discard_draft(api, doc, number):
		"""저장만 되고 발급되지 않은 문서입니다. 바로빌에서 나중에 발급되지 않도록 지우고 다시 발행하게 합니다."""
		if doc.external_key or time_diff_in_seconds(now(), doc.creation) < 600:
			return {"status": "확인 필요", "message": "바로빌에 저장만 되고 발급되지 않았습니다. 10분 뒤 상태를 확인하세요."}
		api.accept("TI", "DeleteTaxInvoice", CorpNum=number, MgtKey=doc.name)
		return {"status": "발행 실패", "message": "바로빌에 저장만 되고 발급되지 않아 지웠습니다. 다시 발행할 수 있습니다."}


# 수집


def _windows(start, end):
	"""한 번에 200일까지만 조회할 수 있습니다."""
	while start <= end:
		last = min(add_days(start, 180), end)
		yield {"StartDate": start.strftime("%Y%m%d"), "EndDate": last.strftime("%Y%m%d")}
		start = add_days(last, 1)


def purchases(settings, start, end):
	"""홈택스에서 수집한 매입 세금계산서입니다. 바로빌은 첫 품목만 알려 줍니다."""
	api = client(settings)
	for window in _windows(start, end):
		for tax_type in (1, 3):
			params = {"UserID": api.user, "TaxType": tax_type, "DateType": 3, **window}
			for rows in api.pages("TI", "GetPeriodTaxInvoicePurchaseListEx", "SimpleTaxInvoiceEx2List", **params):
				yield [_purchase(row) for row in rows]


def _purchase(row):
	number = row["InvoicerCorpNum"]
	supply, tax = flt(row["AmountTotal"]), flt(row["TaxTotal"])
	name, item_supply = row.get("ItemName"), flt(row.get("ItemAmount"))
	whole = item_supply == supply  # 품목이 하나뿐인 경우
	kind = {"2": "ZERO_RATED_TAX_INVOICE", "3": "INVOICE"}.get(row["TaxType"], "TAX_INVOICE")
	if kind == "TAX_INVOICE" and number[3:5] == "83" and "세관" in row["InvoicerCorpName"]:  # 83은 국가기관 번호입니다.
		kind = "IMPORT_TAX_INVOICE"

	def party(prefix):
		value = row[f"{prefix}CorpNum"]
		return {
			"identificationNumberType": "BUSINESS" if len(value) == 10 else "RESIDENT",
			"identificationNumber": value,
			"organizationName": row.get(f"{prefix}CorpName"),
			"representativeName": row.get(f"{prefix}CEOName"),
			"address": row.get(f"{prefix}Addr"),
			"businessType": row.get(f"{prefix}BizType"),
			"businessItem": row.get(f"{prefix}BizClass"),
		}

	date = _date(row["WriteDate"])
	return {
		"status": "ACTIVE",
		"id": f"barobill-{row['NTSSendKey']}",
		"type": "HOMETAX_TAX_INVOICE",
		"taxInvoice": {
			"ntsTransactionId": row["NTSSendKey"],
			"invoiceType": kind,
			"writtenDate": date,
			"supplier": party("Invoicer"),
			"supplied": party("Invoicee"),
			"totalSupplyCost": supply,
			"totalTax": tax,
			"totalAmount": flt(row["TotalAmount"]),
			"description": row.get("Remark1"),
			"amendReason": AMEND_REASONS.get(row.get("ModifyCode")),
			"items": [
				{
					"date": _date(row.get("ItemPurchaseExpiry")),
					"name": name if whole or not name else f"{name} 등",
					"specification": row.get("ItemInformation"),
					"quantity": flt(row.get("ItemChargeableUnit")) if whole else None,
					"unitPrice": flt(row.get("ItemUnitPrice")) if whole else None,
					"supplyCost": supply,
					"tax": tax,
				}
			],
		},
	}


def _date(value):
	return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if value and len(value) >= 8 else None


def bank_transactions(settings, start, end, accounts, unknown, errors):
	"""ERPNext에 등록한 계좌의 입출금입니다. 등록하지 않은 계좌번호는 unknown에 넣습니다."""
	api = client(settings)
	rows = [record(row) for row in api.call("BANKACCOUNT", "GetBankAccountEx2", CorpNum=api.number, AvailOnly=1)]
	if rows:
		api.check(rows[0]["BankAccountNum"], "BANKACCOUNT")
	for number in dict.fromkeys(row["BankAccountNum"] for row in rows):
		if digits(number) not in accounts:
			unknown.add(number)
			continue
		# 나중에 추가한 계좌는 시작일부터 받습니다.
		received = {"bank_account": accounts[digits(number)], "transaction_id": ("like", "barobill-%")}
		since = start if frappe.db.exists("Bank Transaction", received) else getdate(settings.collect_from)
		try:
			for window in _windows(since, end):
				params = {"ID": api.user, "BankAccountNum": number, **window, "TransDirection": 1}
				for page in api.pages("BANKACCOUNT", "GetPeriodBankAccountTransLog", "BankAccountLogList", **params):
					yield [_bank_transaction(row) for row in page]
		except ServiceError as e:  # 한 계좌를 조회하지 못해도 다른 계좌는 받습니다.
			errors.append(f"계좌 {number}: {e}")


def _bank_transaction(row):
	deposit, withdrawal = flt(row["Deposit"]), flt(row["Withdraw"])
	at = datetime.strptime(row["TransDT"].ljust(14, "0"), "%Y%m%d%H%M%S") - timedelta(hours=9)  # 볼타처럼 UTC로 맞춥니다.
	return {
		"status": "ACTIVE",
		"id": f"{digits(row['BankAccountNum'])}-{row['TransRefKey']}",
		"accountNumber": row["BankAccountNum"],
		"transactionAt": at.isoformat(),
		"transactionType": "DEPOSIT" if deposit else "WITHDRAW",
		"amount": deposit or withdrawal,
		"description": " ".join(filter(None, [row.get("TransRemark1"), row.get("TransRemark2")])) or row.get("TransType"),
		"currencyCode": row.get("CurrencyCode") or "KRW",
	}


def business_status(settings, number):
	api = client(settings)
	state = record(api.call("CORPSTATE", "GetCorpStateEx", CorpNum=api.number, CheckCorpNum=number))
	api.check(state["State"], "CORPSTATE")
	closed = _date(state.get("StateDate")) if state["State"] == "3" else None
	return {
		"registration": {"status": CORP_STATES.get(state["State"], "NONE"), "closedOn": closed},
		"taxation": {"type": TAX_TYPES[state["TaxType"]]} if state.get("TaxType") in TAX_TYPES else None,
	}


# 현금영수증


class BarobillCash:
	"""볼타와 달리 발행 전에 받은 번호가 없어, 접수되면 관리번호를 발행 키로 저장합니다."""

	STATES = {"1000": "draft", "3000": "issued", "4000": "failed", "7000": "cancelled"}

	@staticmethod
	def issue(settings, reference, receipt):
		api = client(settings)
		kind = receipt["recipient"]["type"]
		issuer, amounts = receipt["issuer"], receipt["amounts"]
		bill = {
			"MgtKey": reference,
			"FranchiseCorpNum": issuer["businessRegistrationNumber"],
			"FranchiseMemberID": api.user,
			"FranchiseCorpName": issuer["organizationName"].replace("㈜", "(주)"),
			"FranchiseCEOName": issuer["representativeName"],
			"FranchiseAddr": issuer["address"],
			"FranchiseTel": issuer["telephone"],
			"IdentityNum": receipt["recipient"].get("value") or "0100001234",  # 자진발급용 번호
			"ItemName": receipt["item_name"],
			"TradeType": "N",
			"TradeUsage": "2" if kind == "BUSINESS_REGISTRATION_NUMBER" or receipt["recipient"].get("purpose") == "EXPENSE_PROOF" else "1",
			"TradeMethod": "4" if kind == "BUSINESS_REGISTRATION_NUMBER" else "5",
			"Amount": amounts["supply"] + amounts["exempt"],  # 면세금액 칸이 따로 없습니다.
			"Tax": amounts["tax"],
			"ServiceCharge": 0,
		}
		api.accept("CASHBILL", "RegistAndIssueCashBill", CorpNum=api.number, UserID=api.user, Invoice=bill, SMSSendYN=False, MailTitle="")
		return reference

	@staticmethod
	def cancel(settings, doc, reference):
		api = client(settings)
		api.accept(
			"CASHBILL", "CancelCashBillEx", CorpNum=api.number, UserID=api.user, MgtKey=doc.name, CancelMgtKey=reference, SMSSendYN=False, MailTitle=""
		)
		return reference

	@staticmethod
	def discard(settings, reference):
		api = client(settings)
		api.accept("CASHBILL", "DeleteCashBill", CorpNum=api.number, UserID=api.user, MgtKey=reference)

	@classmethod
	def status(cls, settings, reference, cancelling=False):
		api = client(settings)
		params = {"CorpNum": api.number, "UserID": api.user, "MgtKey": reference}
		bill = record(api.call("CASHBILL", "GetCashBillState", **params))
		if bill["BarobillState"].startswith("-"):
			if api.check(api.call("CASHBILL", "CheckMgtKeyIsExists", **params).text, "CASHBILL") == "2":
				return {"state": "missing"}
			api.check(bill["BarobillState"], "CASHBILL")
		state, by_amount = cls.STATES.get(bill["BarobillState"], "pending"), False
		if cancelling:  # 취소는 새 "취소거래"가 전송되면 끝나고, 취소거래가 취소되면 원본이 그대로 남습니다.
			state = {"issued": "cancelled", "cancelled": "failed"}.get(state, state)
		elif state == "issued":  # 바로빌 사이트에서 취소해도 원본의 상태는 바뀌지 않습니다.
			left = record(api.call("CASHBILL", "GetCancelableAmount", **params))
			if left.get("Amount") and not any(flt(left.get(f)) for f in ("Amount", "Tax", "ServiceCharge")):
				state, by_amount = "cancelled", True
		return {"state": state, "by_amount": by_amount, "key": reference, "approval_number": bill.get("NTSConfirmNum"), "reason": bill.get("NTSConfirmMessage")}


URLS = {
	"card": ("CARD", "GetCardManagementURL", "ID"),
	"bank": ("BANKACCOUNT", "GetBankAccountManagementURL", "ID"),
	"hometax": ("TI", "GetTaxInvoiceScrapRequestURL", "UserID"),
	"certificate": ("TI", "GetCertificateRegistURL", "ID"),
}


def period(cursor, collect_from):
	"""다시 받을 기간입니다.

	홈택스나 은행 연결이 끊겼다가 복구되면 지난 자료가 한꺼번에 올라옵니다. 그날 처음 받을 때는 90일 전부터 다시 확인합니다.
	"""
	start = getdate(collect_from)
	if cursor:
		start = max(start, add_days(getdate(cursor), -7 if cursor == str(getdate()) else -90))
	return start, getdate()


# 법인카드


def cards(settings):
	"""등록한 카드 목록입니다. 전체 카드번호는 조회할 때만 쓰고 저장하지 않습니다."""
	api = client(settings)
	rows = [record(row) for row in api.call("CARD", "GetCards", CorpNum=api.number, CollectTarget="ALL", AvailOnly=1)]
	if rows:
		api.check(rows[0]["CardNum"], "CARD")
	chosen = {}
	for row in rows:  # 같은 카드를 두 방식으로 수집하면 원화로 확정된 매입내역을 씁니다.
		if row["CardNum"] not in chosen or row["CollectTarget"] == "PURCHASE":
			chosen[row["CardNum"]] = row
	return list(chosen.values())


def card_transactions(settings, card, start, end):
	api = client(settings)
	method = "GetPurchaseHistories" if card["CollectTarget"] == "PURCHASE" else "GetApprovalHistories"
	for window in _windows(start, end):
		yield from api.pages("CARD", method, "Histories", ID=api.user, CardNum=card["CardNum"], **window)
