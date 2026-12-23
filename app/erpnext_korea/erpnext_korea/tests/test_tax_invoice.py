"""한국 계정과목표로 만든 회사가 있는 사이트에서 실행합니다. 외부 통신은 가짜 응답으로 바꿉니다."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe
import requests

from erpnext_korea import tax_invoice

BOLTA, POPBILL = "볼타", "팝빌"


class Response(SimpleNamespace):
	def json(self):
		return self.body

	def raise_for_status(self):
		if self.status_code >= 400:
			raise requests.HTTPError(self.status_code)


def leaf(doctype):
	return frappe.db.get_value(doctype, {"is_group": 0})


class TestTaxInvoice(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.company = frappe.db.get_value("Company", {"chart_of_accounts": "한국 계정과목표"})
		company = frappe.get_doc("Company", cls.company)
		company.update({"tax_id": "1248100998", "kr_ceo_name": "김대표"})
		company.save()
		assert company.tax_id == "124-81-00998"
		cls.customer = frappe.get_doc(
			doctype="Customer", customer_name="시험 거래처", customer_type="Company", tax_id="220-81-62517", kr_ceo_name="이대표",
			customer_group=leaf("Customer Group"), territory=leaf("Territory"),
		).insert().name
		for code in ("TAX-1", "TAX-2"):
			frappe.get_doc(doctype="Item", item_code=code, item_name=f"품목 {code}", item_group=leaf("Item Group"), stock_uom="Nos", is_stock_item=0).insert()

	def settings(self, provider, test_mode=1):
		frappe.db.delete("Korea Tax Invoice Settings", {"company": self.company})
		return frappe.get_doc(
			doctype="Korea Tax Invoice Settings", company=self.company, provider=provider, test_mode=test_mode,
			contact_email="tax@example.com", popbill_link_id="LINK", popbill_secret_key="U0VDUkVU",
			bolta_api_key="test_abc" if test_mode else "live_abc",
		).insert()

	def invoice(self, items=((3, 12345),), template="과세 매출 (10%)", **values):
		doc = frappe.get_doc(
			doctype="Sales Invoice", company=self.company, customer=self.customer, currency="KRW",
			due_date=frappe.utils.add_days(None, 7), items=[{"item_code": "TAX-1", "qty": q, "rate": r} for q, r in items], **values,
		)
		doc.taxes_and_charges = frappe.db.get_value("Sales Taxes and Charges Template", {"company": self.company, "title": template})
		doc.append_taxes_from_master()
		doc.insert()
		doc.submit()
		return doc

	def issue(self, doc):
		return tax_invoice.issue(doc.name, tax_invoice._settings(doc.company).test_mode)

	def age(self, name, **age):
		frappe.db.set_value("Korea Tax Invoice", name, "creation", frappe.utils.add_to_date(None, **{k: -v for k, v in age.items()}), update_modified=False)

	def exempt(self):
		return frappe.db.get_value("Item Tax Template", {"company": self.company, "title": "면세 품목"})

	def bolta(self, *responses):
		return patch("erpnext_korea.providers.requests.request", side_effect=responses)

	def test_bolta_issue_and_result(self):
		self.settings(BOLTA)
		doc = self.invoice([(10, 50000), (3, 12345)])
		with self.bolta(Response(status_code=200, body={"issuanceKey": "KEY"})) as request:
			result = self.issue(doc)
		self.assertEqual(result["status"], "전송 중")
		sent = request.call_args.kwargs
		body = sent["json"]
		self.assertEqual(sent["headers"], {"Bolta-Client-Reference-Id": result["name"]})
		self.assertEqual((body["taxType"], body["purpose"]), ("TAXABLE", "CLAIM"))
		self.assertEqual([(i["supplyCost"], i["tax"]) for i in body["items"]], [(500000, 50000), (37035, 3704)])
		self.assertEqual(body["supplied"]["identificationNumber"], "2208162517")
		self.assertEqual(body["supplied"]["managers"][0]["email"], "tax@example.com")

		with self.bolta(Response(status_code=400, body={"code": "INVALID_REQUEST", "message": "처리 중"})):
			pending = tax_invoice.refresh(result["name"])
		self.assertEqual((pending["status"], pending["message"]), ("전송 중", "처리 중 (INVALID_REQUEST)"))
		with self.bolta(Response(status_code=200, body={"ntsTransactionId": "NTS1"})):
			self.assertEqual(tax_invoice.refresh(result["name"])["status"], "전송 성공")
		self.assertEqual(frappe.db.get_value("Korea Tax Invoice", result["name"], "nts_confirm_number"), "NTS1")

	def test_no_double_issue(self):
		self.settings(BOLTA)
		doc = self.invoice()
		with self.bolta(Response(status_code=200, body={"issuanceKey": "KEY"})) as request:
			self.issue(doc)
			with self.assertRaisesRegex(frappe.ValidationError, "이미 발행한"):
				self.issue(doc)
		self.assertEqual(request.call_count, 1)

	def test_lost_response_is_not_resent(self):
		self.settings(BOLTA)
		doc = self.invoice()
		with self.bolta(requests.Timeout()):
			result = self.issue(doc)
		self.assertEqual(result["status"], "확인 필요")
		with self.assertRaises(frappe.ValidationError):
			self.issue(doc)
		# 늦게 접수될 수 있으므로 10분 안에는 실패로 판단하지 않습니다.
		with self.bolta(Response(status_code=400, body={})), self.assertRaisesRegex(frappe.ValidationError, "10분"):
			tax_invoice.refresh(result["name"])
		self.age(result["name"], minutes=11)
		# 접수된 적이 없다고 확인되면 다시 발행할 수 있습니다.
		with self.bolta(Response(status_code=400, body={})):
			self.assertEqual(tax_invoice.refresh(result["name"])["status"], "발행 실패")
		with self.bolta(Response(status_code=200, body={"issuanceKey": "KEY2"})):
			self.assertEqual(self.issue(doc)["status"], "전송 중")

	def test_rejected_can_retry(self):
		self.settings(BOLTA)
		doc = self.invoice()
		with self.bolta(Response(status_code=400, body={"code": "NOT_FOUND_CERTIFICATE", "message": "인증서 없음"})):
			result = self.issue(doc)
		self.assertEqual((result["status"], result["message"]), ("발행 실패", "인증서 없음 (NOT_FOUND_CERTIFICATE)"))
		self.assertTrue(tax_invoice.get_state(doc.name).can_issue)

	def test_popbill(self):
		self.settings(POPBILL)
		doc = self.invoice()
		sent = {}

		def post(api, url, data, corp_num, user_id, action):
			sent.update(json.loads(data), url=url, corp_num=corp_num, action=action, test=api.IsTest)
			return SimpleNamespace(code=1, message="발행 완료", ntsConfirmNum="NTS2")

		with patch("popbill.TaxinvoiceService._httppost", post), self.popbill_in_use(False):
			result = self.issue(doc)
		self.assertEqual(result["status"], "전송 중", result)
		self.assertEqual((sent["corp_num"], sent["action"], sent["test"]), ("1248100998", "ISSUE", True))
		self.assertEqual((sent["supplyCostTotal"], sent["taxTotal"], sent["totalAmount"]), ("37035", "3704", "40739"))
		self.assertEqual((sent["invoicerMgtKey"], sent["taxType"], sent["invoiceeCorpNum"]), (result["name"], "과세", "2208162517"))
		self.assertLessEqual(len(result["name"]), 24)
		info = SimpleNamespace(stateCode=304, ntsconfirmNum="NTS2", ntssendErrCode="SUC001")
		with patch("popbill.TaxinvoiceService._httpget", return_value=info):
			self.assertEqual(tax_invoice.refresh(result["name"])["status"], "전송 성공")

	def popbill_in_use(self, *answers):
		return patch("popbill.TaxinvoiceService.checkMgtKeyInUse", side_effect=answers)

	def test_popbill_error_after_registration_is_not_a_rejection(self):
		from popbill import PopbillException

		self.settings(POPBILL)
		error = patch("popbill.TaxinvoiceService.registIssue", side_effect=PopbillException(-99999999, "서버 오류"))
		for in_use, expected in ((True, "확인 필요"), (False, "발행 실패")):
			with error, self.popbill_in_use(False, in_use):
				self.assertEqual(self.issue(self.invoice())["status"], expected)
		with error as issue, self.popbill_in_use(PopbillException(-1, "인증 실패")):
			self.assertEqual(self.issue(self.invoice())["status"], "발행 실패")
		issue.assert_not_called()

	def test_record_is_locked_while_sending(self):
		from frappe.database import get_db

		self.settings(BOLTA)
		conf, locked = frappe.conf, []
		other = get_db(host=conf.db_host, port=conf.db_port, user=conf.db_user or conf.db_name, password=conf.db_password, cur_db_name=conf.db_name)

		def send(*args, **kwargs):
			key = kwargs["headers"]["Bolta-Client-Reference-Id"]
			# issue가 예외를 잡으므로 결과를 밖에서 확인합니다.
			try:
				other.sql("select name from `tabKorea Tax Invoice` where name=%s for update nowait", key)
			except frappe.QueryTimeoutError:
				locked.append(key)
			return Response(status_code=200, body={"issuanceKey": "KEY"})

		with patch("erpnext_korea.providers.requests.request", side_effect=send):
			result = self.issue(self.invoice())
		other.close()
		self.assertEqual((result["status"], locked), ("전송 중", [result["name"]]))

	def test_environment_changed_after_confirmation(self):
		self.settings(BOLTA, test_mode=0)
		with self.bolta() as request, self.assertRaisesRegex(frappe.ValidationError, "환경이 바뀌었습니다"):
			tax_invoice.issue(self.invoice().name, 1)
		request.assert_not_called()

	def test_exempt_items_are_not_zero_rated(self):
		settings = self.settings(BOLTA)
		doc = self.invoice()
		doc.items[0].item_tax_template = self.exempt()
		for tax in doc.item_wise_tax_details:
			tax.amount = 0
		doc.total_taxes_and_charges, doc.grand_total = 0, doc.net_total
		self.assertEqual(tax_invoice.build(doc, settings)["tax_type"], "면세")

	def test_mixed_and_missing_tax_are_blocked(self):
		settings = self.settings(BOLTA)
		doc = self.invoice([(1, 1000), (1, 2000)])
		doc.items[1].item_tax_template = self.exempt()
		for tax in doc.item_wise_tax_details:
			if tax.item_row == doc.items[1].name:
				tax.amount = 0
		doc.total_taxes_and_charges, doc.grand_total = 100, 3100
		with self.assertRaisesRegex(frappe.ValidationError, "한 장에 발행할 수 없습니다"):
			tax_invoice.build(doc, settings)
		doc = self.invoice()
		doc.taxes, doc.taxes_and_charges = [], None
		with self.assertRaisesRegex(frappe.ValidationError, "세금 템플릿이 없습니다"):
			tax_invoice.build(doc, settings)

	def test_stuck_record_can_be_closed_by_hand(self):
		self.settings(BOLTA)
		doc = self.invoice()
		with self.bolta(Response(status_code=200, body={"issuanceKey": "KEY"})):
			name = self.issue(doc)["name"]
		with self.assertRaises(frappe.ValidationError):
			tax_invoice.mark_failed(name)
		self.age(name, days=4)
		with self.bolta(Response(status_code=400, body={"code": "X", "message": "처리 중"})):
			tax_invoice.refresh_pending()
		self.assertEqual(frappe.db.get_value("Korea Tax Invoice", name, "status"), "확인 필요")
		self.assertEqual(tax_invoice.mark_failed(name)["status"], "발행 실패")

	def test_popbill_uses_current_key_and_environment(self):
		from erpnext_korea.providers import Popbill

		first, second = Popbill(self.settings(POPBILL)), Popbill(self.settings(POPBILL, test_mode=0))
		self.assertIsNot(first.api, second.api)
		self.assertEqual((first.api.IsTest, second.api.IsTest), (True, False))

	def test_tax_types(self):
		settings = self.settings(BOLTA)
		for template, expected in (("영세율 매출 (0%)", "영세"), ("면세 매출", "면세")):
			data = tax_invoice.build(self.invoice(template=template), settings)
			self.assertEqual((data["tax_type"], data["tax"]), (expected, 0))
		data = tax_invoice.build(self.invoice([(1, 11000)], "과세 매출 (10%, 부가세 포함 단가)"), settings)
		self.assertEqual((data["supply"], data["tax"]), (10000, 1000))

	def test_many_items_are_grouped(self):
		data = tax_invoice.build(self.invoice([(1, 1005)] * 20), self.settings(BOLTA))
		self.assertEqual([i["name"] for i in data["items"]], ["품목 TAX-1 외 19건"])
		self.assertEqual((data["items"][0]["supply"], data["items"][0]["tax"]), (data["supply"], data["tax"]))

	def test_real_issue_blocks_cancel_and_delete(self):
		self.settings(BOLTA, test_mode=0)
		frappe.db.set_value("Customer", self.customer, "email_id", "buyer@example.com")
		doc = self.invoice()
		with self.bolta(Response(status_code=200, body={"issuanceKey": "REAL"})) as request:
			result = self.issue(doc)
		self.assertEqual(request.call_args.kwargs["json"]["supplied"]["managers"][0]["email"], "buyer@example.com")
		with self.assertRaisesRegex(frappe.ValidationError, "취소할 수 없습니다"):
			doc.reload().cancel()
		with self.assertRaisesRegex(frappe.ValidationError, "삭제할 수 없습니다"):
			frappe.delete_doc("Korea Tax Invoice", result["name"])

	def issued(self, provider=BOLTA, items=((10, 10000),)):
		self.settings(provider)
		doc = self.invoice(items)
		frappe.get_doc(
			doctype="Korea Tax Invoice", sales_invoice=doc.name, company=doc.company, customer=doc.customer, provider=provider, is_test=1,
			status="전송 성공", tax_type="과세", supply_amount=doc.net_total, tax_amount=doc.total_taxes_and_charges,
			nts_confirm_number="ORG-NTS", external_key="ORG-KEY",
		).insert()
		return doc

	def credit_note(self, doc, qty=None):
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

		back = make_sales_return(doc.name)
		if qty:
			back.items[0].qty = -qty
		back.insert()
		back.submit()
		return back

	def amend(self, doc, reason):
		with self.bolta(Response(status_code=200, body={"issuanceKey": "AMEND"})) as request:
			result = tax_invoice.issue(doc.name, 1, reason)
		self.assertEqual(result["status"], "전송 중", result)
		record = frappe.get_doc("Korea Tax Invoice", result["name"])
		self.assertEqual((record.amend_reason, frappe.db.get_value("Korea Tax Invoice", record.original, "nts_confirm_number")), (reason, "ORG-NTS"))
		return request.call_args.args[1].split("/taxInvoices")[1], request.call_args.kwargs["json"]

	def test_amend_partial_return(self):
		back = self.credit_note(self.issued(), qty=3)
		path, body = self.amend(back, "환입")
		self.assertEqual((path, set(body)), ("/ORG-KEY/amend/return", {"date", "items"}))
		item = body["items"][0]
		self.assertEqual((item["quantity"], item["supplyCost"], item["tax"]), (-3, -30000, -3000))

	def test_amend_cancelled_contract(self):
		doc = self.issued()
		path, body = self.amend(self.credit_note(doc), "계약의 해제")
		self.assertEqual((path, set(body)), ("/ORG-KEY/amend/termination", {"date"}))

	def test_amend_supply_change(self):
		path, body = self.amend(self.credit_note(self.issued(), qty=1), "공급가액 변동")
		self.assertEqual((path, body["taxType"]), ("/ORG-KEY/amend/changeSupplyCost", "TAXABLE"))
		item = body["items"][0]
		self.assertEqual((item["quantity"], item["unitPrice"], item["supplyCost"]), (None, None, -10000))

	def test_amend_reason_must_match_amount(self):
		partial, full = self.credit_note(self.issued(), qty=1), self.credit_note(self.issued())
		for doc, reason, message in (
			(partial, "계약의 해제", "전체를 취소할 때만"), (full, "공급가액 변동", "환입이나 계약의 해제"), (full, None, "수정 사유"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, message):
				tax_invoice.preview(doc.name, reason)

	def test_amend_cannot_exceed_original(self):
		doc = self.issued()
		self.amend(self.credit_note(doc, qty=7), "환입")
		second = self.credit_note(doc, qty=3)
		with self.assertRaisesRegex(frappe.ValidationError, "이미 일부를 수정"):
			tax_invoice.preview(second.name, "계약의 해제")
		self.amend(second, "환입")
		original = frappe.db.get_value("Korea Tax Invoice", {"sales_invoice": doc.name, "original": ("is", "not set")})
		with self.assertRaisesRegex(frappe.ValidationError, "남은 공급가액\\(0원\\)"):
			tax_invoice._check_amendment("환입", frappe.get_doc("Korea Tax Invoice", original), -1, 0, "과세", False)

	def test_amend_after_cancelled_contract(self):
		doc = self.issued()
		self.amend(self.credit_note(doc), "계약의 해제")
		original = frappe.db.get_value("Korea Tax Invoice", {"sales_invoice": doc.name, "original": ("is", "not set")})
		with self.assertRaisesRegex(frappe.ValidationError, "이미 계약의 해제"):
			tax_invoice._check_amendment("공급가액 변동", frappe.get_doc("Korea Tax Invoice", original), 5000, 500, "과세", False)

	def test_amend_needs_original(self):
		self.settings(BOLTA)
		back = self.credit_note(self.invoice())
		self.assertFalse(tax_invoice.get_state(back.name).can_issue)
		with self.assertRaisesRegex(frappe.ValidationError, "당초 세금계산서를 찾을 수 없습니다"):
			tax_invoice.preview(back.name, "환입")

	def test_amend_popbill(self):
		back, sent = self.credit_note(self.issued(POPBILL), qty=2), {}

		def post(api, url, data, *args):
			sent.update(json.loads(data))
			return SimpleNamespace(code=1, message="발행 완료", ntsConfirmNum="NTS3")

		with patch("popbill.TaxinvoiceService._httppost", post), self.popbill_in_use(False):
			tax_invoice.issue(back.name, 1, "환입")
		self.assertEqual((sent["modifyCode"], sent["orgNTSConfirmNum"], sent["supplyCostTotal"], sent["taxTotal"]), (3, "ORG-NTS", "-20000", "-2000"))
		self.assertIn("당초 작성일자", sent["remark1"])

	def test_wrong_key_for_environment(self):
		settings = self.settings(BOLTA)
		settings.test_mode = 0
		with self.assertRaisesRegex(frappe.ValidationError, "live_"):
			settings.save()
