"""test_tax_invoice 다음에 실행합니다. 같은 거래처와 품목을 씁니다."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe
import requests

from erpnext_korea import cash_receipt, tax_invoice
from erpnext_korea.tests import test_tax_invoice as base


def response(http=202, /, **body):
	return SimpleNamespace(ok=http < 400, status_code=http, json=lambda: body)


class TestCashReceipt(unittest.TestCase):
	settings = base.TestTaxInvoice.settings
	invoice = base.TestTaxInvoice.invoice
	exempt = base.TestTaxInvoice.exempt

	@classmethod
	def setUpClass(cls):
		cls.company = frappe.db.get_value("Company", {"chart_of_accounts": "한국 계정과목표"})
		cls.customer = frappe.db.get_value("Customer", {"customer_name": "시험 거래처"})
		frappe.db.set_value("Company", cls.company, "phone_no", "02-1234-5678")
		frappe.clear_document_cache("Company", cls.company)
		if not frappe.db.exists("Address", {"address_title": "본사"}):
			frappe.get_doc(
				doctype="Address", address_title="본사", address_type="Billing", address_line1="테헤란로 100", city="강남구", state="서울특별시",
				country="Korea, Republic of", is_your_company_address=1, links=[{"link_doctype": "Company", "link_name": cls.company}],
			).insert()

	def setUp(self):
		self.settings(base.BOLTA)

	def bolta(self, *responses):
		return patch("requests.request", side_effect=responses)

	def issue(self, doc, kind=cash_receipt.DEDUCTION, number="010-1234-5678", reply=None):
		mode = tax_invoice._settings(self.company).test_mode
		with self.bolta(reply or response(issuanceKey="KEY")) as request:
			result = cash_receipt.issue(doc.name, mode, kind, number)
		self.request = request.call_args
		return frappe.get_doc(cash_receipt.DOCTYPE, result["name"])

	def refresh(self, doc, *replies):
		with self.bolta(*replies) as request:
			cash_receipt.refresh(doc.name)
		self.request = request.call_args
		doc.reload()
		return doc.status

	def with_address(self, *args, **kwargs):
		doc = self.invoice(*args, **kwargs)
		if not doc.company_address_display:
			frappe.db.set_value("Sales Invoice", doc.name, "company_address_display", "서울특별시 강남구<br>테헤란로 100")
		return doc

	def test_issue_and_cancel(self):
		invoice = self.with_address([(3, 12345)])
		doc = self.issue(invoice)
		body = self.request.kwargs["json"]
		self.assertEqual(body["amount"], {"supplyAmount": 37035, "vatAmount": 3704, "taxFreeAmount": 0})
		self.assertEqual(body["recipient"], {"type": "PHONE", "value": "01012345678", "purpose": "INCOME_DEDUCTION"})
		self.assertEqual((doc.status, doc.recipient), ("전송 중", "010-****-5678"))
		self.assertEqual(self.refresh(doc, response(200, status="REQUEST_SUCCESS", issuanceKey="KEY")), "전송 중")
		self.assertEqual(self.refresh(doc, response(200, status="ISSUED", issuanceKey="KEY", cashReceiptApprovalNumber="A1")), "발행 완료")
		self.assertEqual(doc.approval_number, "A1")

		with self.bolta(response(409, code="ORIGINAL_ISSUANCE_PENDING", message="처리 중")):
			cash_receipt.cancel(doc.name)
		doc.reload()
		self.assertEqual(doc.status, "발행 완료")
		with self.bolta(response(issuanceKey="CANCEL")) as request:
			cash_receipt.cancel(doc.name)
		self.assertEqual(request.call_args.kwargs["headers"], {"Bolta-Client-Reference-Id": f"{doc.name}-C2"})
		doc.reload()
		self.assertEqual((doc.status, doc.external_key), ("취소 중", "KEY"))
		self.assertEqual(self.refresh(doc, response(200, status="CANCELED", issuanceKey="CANCEL")), "취소 완료")
		self.assertEqual(self.issue(invoice).status, "전송 중")  # 취소한 뒤에는 다시 발행할 수 있습니다.

	def test_exempt_items_and_types(self):
		mixed = frappe.get_doc(
			doctype="Sales Invoice", company=self.company, customer=self.customer, currency="KRW", due_date=frappe.utils.add_days(None, 7),
			items=[{"item_code": "TAX-1", "qty": 1, "rate": 10000}, {"item_code": "TAX-2", "qty": 1, "rate": 5000, "item_tax_template": self.exempt()}],
		)
		mixed.taxes_and_charges = frappe.db.get_value("Sales Taxes and Charges Template", {"company": self.company, "title": "과세 매출 (10%)"})
		mixed.append_taxes_from_master()
		mixed.insert()
		mixed.submit()
		self.assertEqual(cash_receipt._amounts(mixed), {"supply": 10000, "tax": 1000, "exempt": 5000, "total": 16000, "adjusted": False})
		self.assertEqual(cash_receipt._recipient(cash_receipt.SELF, "010-1234-5678"), ({"type": "SELF"}, None))
		self.assertEqual(cash_receipt._recipient(cash_receipt.PROOF_BUSINESS, "124-81-00998")[0]["value"], "1248100998")
		for kind, number in ((cash_receipt.DEDUCTION, "02-123-4567"), (cash_receipt.PROOF_BUSINESS, "1234567890"), ("", "")):
			with self.assertRaises(frappe.ValidationError):
				cash_receipt._recipient(kind, number)

	def test_accepted_request_is_never_reopened(self):
		"""접수된 요청을 찾지 못해도(예: 다른 계정의 키로 교체) 실패로 바꾸지 않습니다."""
		missing = response(400, code="INVALID_REQUEST", message="없는 요청")
		doc = self.issue(self.with_address())
		frappe.db.set_value(doc.doctype, doc.name, "modified", "2026-01-01", update_modified=False)
		with self.assertRaisesRegex(frappe.ValidationError, "API 키를 확인"):
			self.refresh(doc, missing)
		self.refresh(doc, response(200, status="ISSUED", issuanceKey="KEY"))
		with self.bolta(response(issuanceKey="CANCEL")):
			cash_receipt.cancel(doc.name)
		frappe.db.set_value(doc.doctype, doc.name, "modified", "2026-01-01", update_modified=False)
		with self.assertRaisesRegex(frappe.ValidationError, "API 키를 확인"):
			self.refresh(doc, missing)
		doc.reload()
		self.assertEqual(doc.status, "취소 중")

	def test_cancelled_outside(self):
		failed = response(200, status="CANCEL_FAILED", issuanceKey="C", failure={"code": "CANCELLATION_TARGET_NOT_FOUND", "message": "x"})
		issued, gone = (response(200, status=s, issuanceKey="KEY") for s in ("ISSUED", "EXTERNALLY_CANCELED"))
		for replies, status in (((failed, gone), "취소 완료"), ((failed, issued), "발행 완료")):
			doc = self.issue(self.with_address())
			self.refresh(doc, issued)
			with self.bolta(response(issuanceKey="C")):
				cash_receipt.cancel(doc.name)
			self.assertEqual(self.refresh(doc, *replies), status)
		self.assertEqual(self.refresh(doc, gone), "취소 완료")  # 발행 완료 상태에서도 다시 확인할 수 있습니다.

	def test_long_names_returns_and_missing_template(self):
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

		invoice = self.with_address([(10, 10000), (1, 5000)])
		invoice.items[0].item_name = "사무용 복합기 정기 유지보수 서비스 이용료"
		self.assertEqual((len(cash_receipt._item_name(invoice)), cash_receipt._item_name(invoice)[-5:]), (20, " 외 1건"))
		back = make_sales_return(invoice.name)
		back.items = back.items[:1]
		back.items[0].qty = -4
		back.insert()
		back.submit()
		self.issue(invoice)
		self.assertEqual(self.request.kwargs["json"]["amount"], {"supplyAmount": 65000, "vatAmount": 6500, "taxFreeAmount": 0})

		invoice.taxes, invoice.taxes_and_charges = [], None
		with self.assertRaisesRegex(frappe.ValidationError, "세금 템플릿이 없습니다"):
			cash_receipt._invoice_amounts(invoice)

	def test_other_document_is_kept(self):
		invoice = self.with_address()
		frappe.db.set_value("Sales Invoice", invoice.name, "kr_tax_document", "신용카드")
		with self.assertRaisesRegex(frappe.ValidationError, "신용카드"):
			self.issue(invoice)

	def test_broken_reply_and_phone_format(self):
		frappe.form_dict.number = "010-1234-5678"
		self.assertEqual(self.issue(self.with_address(), number="+82 10-1234-5678", reply=response(202)).status, "확인 필요")
		self.assertNotIn("number", frappe.form_dict)
		self.assertEqual(self.request.kwargs["json"]["recipient"]["value"], "01012345678")
		company = frappe._dict(tax_id="1248100998", company_name="a", kr_ceo_name="b", phone_no="+82-2-1234-5678")
		self.assertEqual(cash_receipt._issuer(company)["telephone"], "02-1234-5678")

	def test_not_with_tax_invoice(self):
		doc = self.with_address()
		receipt = self.issue(doc)
		with self.assertRaisesRegex(frappe.ValidationError, "이미 발행한"):
			self.issue(doc)
		with self.assertRaisesRegex(frappe.ValidationError, receipt.name):
			tax_invoice.issue(doc.name, 1)
		self.assertFalse(tax_invoice.get_state(doc.name).can_issue)

		other = self.with_address()
		with patch("erpnext_korea.providers.requests.request", return_value=base.Response(status_code=200, body={"issuanceKey": "T"})):
			tax_invoice.issue(other.name, 1)
		with self.assertRaisesRegex(frappe.ValidationError, "전자세금계산서"):
			self.issue(other)

	def test_rejected_and_unknown(self):
		self.assertEqual(self.issue(self.with_address(), reply=response(400, code="INVALID_REQUEST", message="x")).status, "발행 실패")
		self.assertEqual(self.issue(self.with_address(), reply=response(401)).status, "발행 실패")
		for reply in (requests.Timeout(), response(503, code="SERVICE_UNAVAILABLE", message="x")):
			doc = self.issue(self.with_address(), reply=reply)
			self.assertEqual(doc.status, "확인 필요")
			missing = response(400, code="INVALID_REQUEST", message="없는 요청")
			with self.assertRaisesRegex(frappe.ValidationError, "10분"):
				self.refresh(doc, missing)
			frappe.db.set_value(doc.doctype, doc.name, "modified", frappe.utils.add_to_date(None, minutes=-11), update_modified=False)
			self.assertEqual(self.refresh(doc, missing), "발행 실패")

	def test_real_receipt_marks_and_locks_invoice(self):
		self.settings(base.BOLTA, test_mode=0)
		invoice = self.with_address()
		doc = self.issue(invoice)
		self.refresh(doc, response(200, status="ISSUED", issuanceKey="KEY", cashReceiptApprovalNumber="A1"))
		invoice.reload()
		self.assertEqual(invoice.kr_tax_document, "현금영수증")
		with self.assertRaisesRegex(frappe.ValidationError, "현금영수증을 먼저 취소"):
			invoice.cancel()
		with self.assertRaisesRegex(frappe.ValidationError, "삭제할 수 없습니다"):
			frappe.delete_doc(doc.doctype, doc.name)
