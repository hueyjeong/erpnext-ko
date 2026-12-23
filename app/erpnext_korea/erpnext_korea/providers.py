"""발행 서비스별 전송 코드. 서비스를 추가할 때는 issue와 status를 가진 클래스를 만들어 tax_invoice.PROVIDERS에 넣습니다."""

import frappe
import requests


class ServiceError(frappe.ValidationError):
	code = None
	status = None  # 응답을 받지 못했으면 비어 있습니다. 400번대이면 서비스가 요청을 거절한 것이 확실합니다.


class IssueRejected(Exception):
	"""서비스가 발행을 거절했습니다. 세금계산서가 만들어지지 않은 것이 확실한 경우에만 씁니다."""


class Popbill:
	STATES = {300: "전송 중", 301: "전송 중", 302: "전송 중", 303: "전송 중", 304: "전송 성공", 305: "전송 실패", 600: "발행 취소"}

	AMEND_CODES = {"공급가액 변동": 2, "환입": 3, "계약의 해제": 4}

	def __init__(self, settings):
		from popbill import TaxinvoiceService

		# SDK의 싱글턴을 쓰면 다른 회사의 키나 이전 환경(테스트/운영)이 재사용되므로 매번 새로 만듭니다.
		self.api = type.__call__(
			TaxinvoiceService, settings.popbill_link_id, settings.get_password("popbill_secret_key")
		)
		self.api.IsTest = bool(settings.test_mode)
		self.user_id = settings.popbill_user_id or None

	def issue(self, key, data):
		from popbill import PopbillException, Taxinvoice, TaxinvoiceDetail

		s, b = data["supplier"], data["buyer"]
		date = data["date"].strftime("%Y%m%d")
		invoice = Taxinvoice(
			writeDate=date,
			chargeDirection="정과금",
			issueType="정발행",
			purposeType=data["purpose"],
			taxType=data["tax_type"],
			invoicerCorpNum=s["number"],
			invoicerMgtKey=key,
			invoicerCorpName=s["name"],
			invoicerCEOName=s["ceo"],
			invoicerAddr=s["address"],
			invoicerBizType=s["business_type"],
			invoicerBizClass=s["business_item"],
			invoicerContactName=s["contact_name"],
			invoicerEmail=s["email"],
			invoiceeType="사업자",
			invoiceeCorpNum=b["number"],
			invoiceeCorpName=b["name"],
			invoiceeCEOName=b["ceo"],
			invoiceeAddr=b["address"],
			invoiceeBizType=b["business_type"],
			invoiceeBizClass=b["business_item"],
			invoiceeContactName1=b["contact_name"],
			invoiceeEmail1=b["email"],
			supplyCostTotal=str(data["supply"]),
			taxTotal=str(data["tax"]),
			totalAmount=str(data["supply"] + data["tax"]),
			detailList=[
				TaxinvoiceDetail(
					serialNum=i,
					purchaseDT=date,
					itemName=item["name"],
					qty=item["qty"],
					unitCost=item["rate"],
					supplyCost=str(item["supply"]),
					tax=str(item["tax"]),
				)
				for i, item in enumerate(data["items"], 1)
			],
		)
		if data["reason"]:
			invoice.modifyCode = self.AMEND_CODES[data["reason"]]
			invoice.orgNTSConfirmNum = data["original"].nts_confirm_number
			invoice.remark1 = f"당초 작성일자: {data['original'].write_date}"
		try:  # 보내기 전에 인증을 확인합니다. 여기서 난 오류는 발행되지 않은 것이 확실합니다.
			self.api.checkMgtKeyInUse(s["number"], "SELL", key)
		except PopbillException as e:
			raise IssueRejected(f"{e.message} ({e.code})") from e
		try:
			result = self.api.registIssue(s["number"], invoice, UserID=self.user_id)
		except PopbillException as e:
			# SDK는 서버 장애도 같은 예외로 바꾸므로, 문서가 없다고 확인될 때만 거절로 봅니다.
			if self.api.checkMgtKeyInUse(s["number"], "SELL", key):
				raise
			raise IssueRejected(f"{e.message} ({e.code})") from e
		return {"status": "전송 중", "nts_confirm_number": getattr(result, "ntsConfirmNum", None), "message": result.message}

	def status(self, doc, supplier_number):
		if doc.status in ("발행 요청", "확인 필요") and not self.api.checkMgtKeyInUse(supplier_number, "SELL", doc.name):
			return {"status": "발행 실패", "message": "발행 서비스에 접수되지 않았습니다. 다시 발행할 수 있습니다."}
		info = self.api.getInfo(supplier_number, "SELL", doc.name)
		return {
			"status": self.STATES.get(info.stateCode, doc.status),
			"nts_confirm_number": info.ntsconfirmNum or doc.nts_confirm_number,
			"message": getattr(info, "ntssendErrCode", None) or doc.message,
		}


class Bolta:
	URL = "https://xapi.bolta.io/v1/taxInvoices"
	PURPOSE = {"영수": "RECEIPT", "청구": "CLAIM"}
	AMEND_PATHS = {"환입": "return", "계약의 해제": "termination", "공급가액 변동": "changeSupplyCost"}
	TAX_TYPE = {"과세": "TAXABLE", "영세": "ZERO_RATE", "면세": "TAX_FREE"}

	def __init__(self, settings):
		self.auth = (settings.get_password("bolta_api_key"), "")

	def _request(self, method, path, **kwargs):
		return requests.request(method, self.URL + path, auth=self.auth, timeout=30, **kwargs)

	@staticmethod
	def _error(response):
		if response.status_code == 401:
			return "API 키가 올바르지 않습니다. (401)"
		body = response.json()
		return f"{body.get('message')} ({body.get('code')})"

	@staticmethod
	def _party(party):
		return {
			"identificationNumber": party["number"],
			"organizationName": party["name"],
			"representativeName": party["ceo"],
			"address": party["address"] or None,
			"businessType": party["business_type"] or None,
			"businessItem": party["business_item"] or None,
		}

	def issue(self, key, data):
		def manager(party):
			return {"email": party["email"], **({"name": party["contact_name"]} if party["contact_name"] else {})}

		date = data["date"].isoformat()
		body = {
			"date": date,
			"purpose": self.PURPOSE[data["purpose"]],
			"taxType": self.TAX_TYPE[data["tax_type"]],
			"supplier": {**self._party(data["supplier"]), "manager": manager(data["supplier"])},
			"supplied": {**self._party(data["buyer"]), "managers": [manager(data["buyer"])]},
			"items": [
				{
					"date": date,
					"name": item["name"],
					"quantity": item["qty"],
					"unitPrice": item["rate"],
					"supplyCost": item["supply"],
					"tax": None if data["tax_type"] == "면세" else item["tax"],
				}
				for item in data["items"]
			],
		}
		path = "/issue"
		if reason := data["reason"]:
			path = f"/{data['original'].external_key}/amend/{self.AMEND_PATHS[reason]}"
			if reason == "계약의 해제":  # 볼타가 당초 내용을 그대로 상계합니다.
				body = {"date": date}
			elif reason == "환입":
				body = {"date": date, "items": body["items"]}
			else:
				# 이 유형은 음수 수량을 받지 않습니다. 변동 금액만 보냅니다.
				items = [{**item, "quantity": None, "unitPrice": None} for item in body["items"]]
				body = {"date": date, "taxType": body["taxType"], "items": items}
		response = self._request("POST", path, json=body, headers={"Bolta-Client-Reference-Id": key})
		if response.status_code in (400, 401, 403, 404):
			raise IssueRejected(self._error(response))
		response.raise_for_status()
		return {"status": "전송 중", "external_key": response.json()["issuanceKey"], "message": None}

	def status(self, doc, supplier_number):
		external_key = doc.external_key
		if not external_key:
			response = self._request("GET", "/issue/status", params={"clientReferenceId": doc.name})
			if response.status_code == 400:
				return {"status": "발행 실패", "message": "발행 서비스에 접수되지 않았습니다. 다시 발행할 수 있습니다."}
			response.raise_for_status()
			external_key = response.json()["issuanceKey"]
		response = self._request("GET", f"/{external_key}")
		if response.status_code in (400, 404):
			# 처리 중이거나 실패한 문서입니다. 둘을 구분하는 값이 없어 볼타의 안내를 그대로 보여 줍니다.
			return {"status": "전송 중", "external_key": external_key, "message": self._error(response)}
		response.raise_for_status()
		number = response.json().get("ntsTransactionId")
		return {"status": "전송 성공" if number else "전송 중", "external_key": external_key, "nts_confirm_number": number}

