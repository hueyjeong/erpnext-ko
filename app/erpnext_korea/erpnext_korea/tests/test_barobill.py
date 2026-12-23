"""test_cash_receipt 다음에 실행합니다. 바로빌 응답은 문서의 필드로 만든 가짜 값입니다."""

import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest.mock import patch

import frappe
import requests
from frappe.utils import getdate

from erpnext_korea import barobill, card, cash_receipt, collect, tax_invoice
from erpnext_korea.tests import test_cash_receipt, test_collect
from erpnext_korea.tests import test_tax_invoice as base

SETTINGS = "Korea Tax Invoice Settings"
CARD_NUMBER = "1234567812345678"


class Barobill:
	"""메서드마다 정한 결과를 SOAP 응답으로 돌려주고, 받은 요청을 기록합니다."""

	def __init__(self, **results):
		self.results, self.sent = results, {}

	def __call__(self, url, data, headers, timeout):
		body = ET.fromstring(data)[0][0]
		method = body.tag.split("}")[1]
		self.sent[method] = body
		result = self.results.get(method, "오류 설명" if method == "GetErrString" else None)
		if isinstance(result, Exception):
			raise result
		if callable(result):
			result = result(self.value(method, "StartDate"))
		root = ET.Element("Envelope")
		barobill._append(root, f"{method}Result", result)
		return SimpleNamespace(content=ET.tostring(root), raise_for_status=lambda: None)

	def value(self, method, tag):
		return next((e.text for e in self.sent[method].iter() if e.tag.endswith("}" + tag)), None)


def page(tag, *rows, item="Row"):
	return {"CurrentPage": 1, "MaxPageNum": 1, tag: {item: list(rows)}}


def history(key, amount=11000, kind="승인", **values):
	return {
		"HistoryKey": key, "ApprovalType": kind, "ApprovalNum": f"A{key}", "ApprovalDT": "20260901123000", "ApprovalAmount": amount, "Tax": 1000,
		"ServiceCharge": 0, "CurrencyCode": "KRW", "StoreName": "문구점", "StoreCorpNum": "2208162517", "StoreTaxType": 1, **values,
	}


class TestBarobill(unittest.TestCase):
	invoice = base.TestTaxInvoice.invoice
	exempt = base.TestTaxInvoice.exempt
	issue_tax_invoice = base.TestTaxInvoice.issue
	with_address = test_cash_receipt.TestCashReceipt.with_address

	@classmethod
	def setUpClass(cls):
		cls.company = frappe.db.get_value("Company", {"chart_of_accounts": "한국 계정과목표"})
		cls.customer = frappe.db.get_value("Customer", {"customer_name": "시험 거래처"})
		frappe.defaults.set_user_default("Company", cls.company)
		cls.expense = frappe.db.get_value("Account", {"company": cls.company, "account_name": "소모품비"})

	def setUp(self):
		self.errors = []
		self.use(test_mode=1)

	def use(self, service="바로빌", **values):
		for name in frappe.get_all(SETTINGS, pluck="name"):
			frappe.delete_doc(SETTINGS, name, force=True)
		self.settings = frappe.get_doc(
			doctype=SETTINGS, company=self.company, contact_name="담당", contact_email="tax@example.com", collect_from="2026-08-25",
			bolta_api_key="test_x" if values.get("test_mode") else "live_x", barobill_cert_key="CERT", barobill_user_id="user", card_provider="바로빌",
			**{k: service for k in ("provider", "cash_provider", "purchase_provider", "bank_provider", "status_provider")}, **values,
		).insert()

	def server(self, **results):
		self.fake = Barobill(**results)
		return patch("erpnext_korea.barobill.requests.post", self.fake)

	def test_settings(self):
		self.settings.collect_from = None
		with self.assertRaisesRegex(frappe.ValidationError, "시작일"):
			self.settings.save()
		self.settings.reload()
		self.settings.test_mode = 0
		with self.assertRaisesRegex(frappe.ValidationError, "인증키가 다릅니다"):
			self.settings.save()
		self.settings.reload()
		self.settings.db_set({"expense_cursor": "2026-09-01", "bank_cursor": "2026-09-01"})
		self.settings.update({"bank_provider": "볼타"})
		self.settings.save()  # 바꾼 기능만 처음부터 다시 받습니다.
		self.assertEqual((self.settings.expense_cursor, self.settings.bank_cursor), ("2026-09-01", None))

	def test_tax_invoice(self):
		doc = self.invoice([(3, 12345)])
		with self.server(RegistAndIssueTaxInvoice=1):
			result = self.issue_tax_invoice(doc)
		self.assertEqual(result["status"], "전송 중")
		sent = {tag: self.fake.value("RegistAndIssueTaxInvoice", tag) for tag in ("CERTKEY", "MgtNum", "ContactID", "AmountTotal", "TaxTotal", "TaxType", "ModifyCode")}
		self.assertEqual(sent, {"CERTKEY": "CERT", "MgtNum": result["name"], "ContactID": "user", "AmountTotal": "37035", "TaxTotal": "3704", "TaxType": "1", "ModifyCode": None})
		for state, expected in (
			({"BarobillState": 3014, "NTSSendState": 2}, "전송 중"),
			({"BarobillState": 3014, "NTSSendState": 4, "NTSSendKey": "K"}, "전송 중"),  # 국세청 결과를 받기 전
			({"BarobillState": 3014, "NTSSendState": 5}, "확인 필요"),  # 바로빌에 남아 있어 다시 발행하면 안 됩니다.
			({"BarobillState": 3014, "NTSSendState": 4, "NTSSendResult": "ERR002"}, "전송 실패"),
			({"BarobillState": 3014, "NTSSendState": 4, "NTSSendResult": "SUC001", "NTSSendKey": "K"}, "전송 성공"),
		):
			with self.server(GetTaxInvoiceStateEX=state):
				self.assertEqual(tax_invoice.refresh(result["name"])["status"], expected)

	def test_tax_invoice_errors(self):
		for reply, expected in (("-26001", "발행 실패"), ("-10000", "확인 필요"), (requests.Timeout(), "확인 필요")):
			with self.server(RegistAndIssueTaxInvoice=reply):
				result = self.issue_tax_invoice(self.invoice())
			self.assertEqual(result["status"], expected)
		base.TestTaxInvoice.age(self, result["name"], minutes=11)
		with self.server(GetTaxInvoiceStateEX={"BarobillState": -25102}, CheckMgtNumIsExists=1), self.assertRaises(frappe.ValidationError):
			tax_invoice.refresh(result["name"])
		with self.server(GetTaxInvoiceStateEX={"BarobillState": -25102}, CheckMgtNumIsExists=2):
			self.assertEqual(tax_invoice.refresh(result["name"])["status"], "발행 실패")

	def test_amended_tax_invoice(self):
		"""바로빌 규격: 수정사유 2 공급가액 변동, 3 환입, 4 계약의 해제. 비고1에 당초 승인번호를 넣고 금액은 음수입니다."""
		make = base.TestTaxInvoice
		for reason, code, qty, count in (("환입", "3", 3, "-3.00"), ("계약의 해제", "4", None, "-10.00"), ("공급가액 변동", "2", 1, None)):
			helper = SimpleNamespace(settings=lambda provider: self.use(test_mode=1), invoice=self.invoice)
			back = make.credit_note(self, make.issued(helper, "바로빌"), qty)
			with self.server(RegistAndIssueTaxInvoice=1):
				result = tax_invoice.issue(back.name, 1, reason)
			self.assertEqual(result["status"], "전송 중", result)
			sent = [self.fake.value("RegistAndIssueTaxInvoice", tag) for tag in ("ModifyCode", "Remark1", "ChargeableUnit", "AmountTotal", "TaxTotal")]
			supply = -10000 * (qty or 10)
			self.assertEqual(sent, [code, "ORG-NTS", count, str(supply), str(supply // 10)])

	def test_tax_free_and_zero_rated(self):
		for template, kind, tax_type in (("영세율 매출 (0%)", "1", "2"), ("면세 매출", "2", "3")):
			with self.server(RegistAndIssueTaxInvoice=1):
				self.assertEqual(self.issue_tax_invoice(self.invoice(template=template))["status"], "전송 중")
			sent = [self.fake.value("RegistAndIssueTaxInvoice", tag) for tag in ("TaxInvoiceType", "TaxType", "TaxTotal")]
			self.assertEqual(sent, [kind, tax_type, "0"])

	def test_drafts_left_at_barobill_are_deleted(self):
		draft = {"BarobillState": 1000}
		with self.server(RegistAndIssueTaxInvoice="-10000"):
			name = self.issue_tax_invoice(self.invoice())["name"]
		with self.server(GetTaxInvoiceStateEX=draft):
			self.assertEqual(tax_invoice.refresh(name)["status"], "확인 필요")
		base.TestTaxInvoice.age(self, name, minutes=11)
		with self.server(GetTaxInvoiceStateEX=draft, DeleteTaxInvoice=1):
			self.assertEqual(tax_invoice.refresh(name)["status"], "발행 실패")
		self.assertEqual(self.fake.value("DeleteTaxInvoice", "MgtKey"), name)
		with self.server(RegistAndIssueCashBill="-10000"):
			name = cash_receipt.issue(self.with_address().name, 1, cash_receipt.SELF)["name"]
		with self.server(GetCashBillState=draft), self.assertRaisesRegex(frappe.ValidationError, "10분 뒤"):
			cash_receipt.refresh(name)
		frappe.db.set_value(cash_receipt.DOCTYPE, name, "modified", "2026-01-01", update_modified=False)
		with self.server(GetCashBillState=draft, DeleteCashBill=1):
			self.assertEqual(cash_receipt.refresh(name)["status"], "발행 실패")

	def test_cash_receipt_cancelled_at_barobill(self):
		with self.server(RegistAndIssueCashBill=1):
			name = cash_receipt.issue(self.with_address().name, 1, cash_receipt.SELF)["name"]
		issued = {"BarobillState": 3000, "NTSConfirmNum": "N"}
		with self.server(GetCashBillState=issued, GetCancelableAmount={"Amount": 100, "Tax": 10, "ServiceCharge": 0}):
			self.assertEqual(cash_receipt.refresh(name)["status"], "발행 완료")
		with self.server(CancelCashBillEx=1):
			cash_receipt.cancel(name)
		with self.server(GetCashBillState={"BarobillState": 7000}):  # 취소거래가 취소됐으면 원본은 유효합니다.
			with patch.object(cash_receipt.BarobillCash, "status", side_effect=[{"state": "failed", "reason": "x"}, {"state": "issued"}]):
				self.assertEqual(cash_receipt.refresh(name)["status"], "전송 중")  # 원본의 전송 결과를 다시 확인합니다.
			self.assertEqual(barobill.BarobillCash.status(self.settings, "x", True)["state"], "failed")
		cancelled = {"Amount": 0, "Tax": 0, "ServiceCharge": 0}
		with self.server(GetCashBillState=issued, GetCancelableAmount=cancelled):  # 실패한 취소가 있으면 직접 확인합니다.
			self.assertEqual(cash_receipt.refresh(name)["status"], "발행 완료")
		with self.server(RegistAndIssueCashBill=1):
			name = cash_receipt.issue(self.with_address().name, 1, cash_receipt.SELF)["name"]
		with self.server(GetCashBillState=issued, GetCancelableAmount=cancelled):
			self.assertEqual(cash_receipt.refresh(name)["status"], "취소 완료")

	def test_cancel_cash_receipt_on_the_same_day(self):
		"""실제 서버는 발행 직후 승인번호를 주고, 국세청에 전송하기 전에도 취소를 받습니다."""
		with self.server(RegistAndIssueCashBill=1):
			name = cash_receipt.issue(self.with_address().name, 1, cash_receipt.SELF)["name"]
		with self.server(GetCashBillState={"BarobillState": 2000, "NTSConfirmNum": "TS1"}):
			self.assertEqual(cash_receipt.refresh(name)["status"], "전송 중")
		self.assertEqual(frappe.db.get_value(cash_receipt.DOCTYPE, name, "approval_number"), "TS1")
		with self.server(CancelCashBillEx="-26001"):
			self.assertEqual(cash_receipt.cancel(name)["status"], "전송 중")
		with self.server(CancelCashBillEx=1):
			self.assertEqual(cash_receipt.cancel(name)["status"], "취소 중")
		with self.server(GetCashBillState={"BarobillState": 3000, "NTSConfirmNum": "TS2"}):
			self.assertEqual(cash_receipt.refresh(name)["status"], "취소 완료")

	def test_cash_receipt(self):
		with self.server(RegistAndIssueCashBill=1):
			result = cash_receipt.issue(self.with_address([(3, 12345)]).name, 1, cash_receipt.PROOF_PHONE, "010-1234-5678")
		sent = [self.fake.value("RegistAndIssueCashBill", tag) for tag in ("IdentityNum", "TradeUsage", "TradeMethod", "Amount", "Tax")]
		self.assertEqual((result["status"], sent), ("전송 중", ["01012345678", "2", "5", "37035", "3704"]))
		name = result["name"]
		with self.server(GetCashBillState={"BarobillState": 3000, "NTSConfirmNum": "N1"}, GetCancelableAmount={"Amount": 37035}):
			cash_receipt.refresh(name)
		self.assertEqual(frappe.db.get_value(cash_receipt.DOCTYPE, name, ["status", "approval_number", "provider"]), ("발행 완료", "N1", "바로빌"))
		with self.server(CancelCashBillEx=1):
			self.assertEqual(cash_receipt.cancel(name)["status"], "취소 중")
		self.assertEqual(self.fake.value("CancelCashBillEx", "CancelMgtKey"), f"{name}-C1")
		with self.server(GetCashBillState={"BarobillState": 3000}):
			self.assertEqual(cash_receipt.refresh(name)["status"], "취소 완료")
		with self.server(RegistAndIssueCashBill="-10000"):
			self.assertEqual(cash_receipt.issue(self.with_address().name, 1, cash_receipt.SELF)["status"], "확인 필요")

	def test_business_status(self):
		customer = self.customer
		with self.server(GetCorpStateEx={"State": 3, "StateDate": "20260101", "TaxType": 1}):
			self.assertFalse(collect.check_business_status("Customer", customer)["active"])
		with self.assertRaisesRegex(frappe.ValidationError, "볼타"):
			collect.fill_business_profile("Customer", customer)

	def purchase(self, key, supply=50000, **values):
		return {
			"NTSSendKey": key, "WriteDate": "20260901", "ModifyCode": 0, "TaxType": 1, "InvoicerCorpNum": "2208162517", "InvoicerCorpName": "공급사",
			"InvoicerCEOName": "이공급", "InvoiceeCorpNum": "1248100998", "InvoiceeCorpName": "우리", "AmountTotal": supply, "TaxTotal": supply // 10,
			"TotalAmount": supply + supply // 10, "ItemName": "종이", "ItemAmount": supply, "ItemChargeableUnit": 2, "ItemUnitPrice": supply / 2, **values,
		}

	def test_purchases(self):
		frappe.db.set_value("Company", self.company, "tax_id", "124-81-00998")
		frappe.clear_document_cache("Company", self.company)
		self.use(test_mode=0)
		rows = [self.purchase("P1"), self.purchase("P2", 90000, ItemAmount=30000), self.purchase("P3", InvoicerCorpNum="1098300000", InvoicerCorpName="인천세관")]
		once = lambda start: page("SimpleTaxInvoiceEx2List", *(rows if self.fake.value("GetPeriodTaxInvoicePurchaseListEx", "TaxType") == "1" else []))  # noqa: E731
		with self.server(GetPeriodTaxInvoicePurchaseListEx=once):
			self.assertEqual(collect.collect_purchases(self.settings, self.errors), 3)
			self.assertEqual(collect.collect_purchases(self.settings, self.errors), 0)
		self.assertEqual(self.errors, [])
		docs = {n: frappe.get_doc(collect.DOCTYPE, {"nts_confirm_number": n}) for n in ("P1", "P2", "P3")}
		self.assertEqual((docs["P1"].items[0].item_name, docs["P2"].items[0].item_name, docs["P2"].items[0].supply_amount), ("종이", "종이 등", 90000))
		self.assertEqual(docs["P3"].invoice_type, collect.INVOICE_TYPES["IMPORT_TAX_INVOICE"])
		self.assertEqual(frappe.db.get_value(SETTINGS, self.settings.name, "expense_cursor"), str(getdate()))
		invoice = frappe.get_doc("Purchase Invoice", collect.make_purchase_invoice(docs["P2"].name, create_supplier=1))
		self.assertEqual((invoice.net_total, invoice.total_taxes_and_charges), (90000, 9000))

	def test_bank_after_changing_service(self):
		"""볼타로 받던 계좌를 바로빌로 바꿔도 같은 거래가 두 번 생기지 않습니다."""
		number = "99900011122233"
		if not frappe.db.exists("Bank", "신한은행"):
			frappe.get_doc(doctype="Bank", bank_name="신한은행").insert()
		account = frappe.db.get_value("Account", {"company": self.company, "account_name": "당좌예금"})
		bank_account = frappe.get_doc(doctype="Bank Account", account_name="바로빌", bank="신한은행", is_company_account=1, company=self.company, account=account, bank_account_no=number).insert().name
		self.use("볼타", test_mode=0)
		items = [test_collect.bank(i, amount=7000, account=number, at="2026-09-01T03:00:00Z") for i in (901, 902)]
		with patch("requests.request", return_value=test_collect.response({"items": items, "nextCursor": "1", "hasMore": False})):
			self.assertEqual(collect.collect_bank(self.settings, self.errors)[0], 2)
		self.use(test_mode=0)
		log = lambda key, amount: {"BankAccountNum": number, "Deposit": amount, "Withdraw": 0, "TransDT": "20260901120000", "TransRefKey": key, "CurrencyCode": "KRW"}  # noqa: E731
		logs = page("BankAccountLogList", log("1", 7000), log("2", 7000), log("3", 7000))
		accounts = {"BankAccountEx": [{"BankAccountNum": number}, {"BankAccountNum": "555"}]}
		for expected in (1, 0):
			with self.server(GetBankAccountEx2=accounts, GetPeriodBankAccountTransLog=logs):
				self.assertEqual(collect.collect_bank(self.settings, self.errors), (expected, {"555"}))
			self.settings.reload()
		self.assertEqual(self.errors, [])
		self.assertEqual(frappe.db.count("Bank Transaction", {"bank_account": bank_account, "deposit": 7000, "docstatus": 1}), 3)
		frappe.db.delete("Bank Transaction", {"bank_account": bank_account})
		with self.server(GetBankAccountEx2=accounts, GetPeriodBankAccountTransLog=logs):  # 받은 적 없는 계좌는 시작일부터
			collect.collect_bank(self.settings, self.errors)
		self.assertEqual(self.fake.value("GetPeriodBankAccountTransLog", "StartDate"), "20260825")

	# 카드

	def collect_cards(self, *rows, target="PURCHASE", number=CARD_NUMBER, company="KB"):
		info = {"CardInfo": [{"CardNum": number, "CollectTarget": target, "CardCompanyCode": company, "CardCompanyName": "KB카드"}]}
		method = "GetPurchaseHistories" if target == "PURCHASE" else "GetApprovalHistories"
		frappe.db.commit()  # 수집은 저장하지 않은 변경을 되돌리고 시작합니다.
		with self.server(GetCards=info, **{method: page("Histories", *rows)}):
			self.settings.reload()
			return card._collect(self.settings)

	def get(self, key):
		return frappe.get_doc(card.TRANSACTION, {"external_id": ("like", f"%-{key}")})

	def test_cards_to_journal_entry(self):
		self.use(test_mode=0)
		new_store = {"StoreName": "처음 간 가게", "StoreCorpNum": "1098300001"}
		rows = [history("1", **new_store), history("2", kind="취소", ApprovalNum="A1", **new_store), history("3", kind="거절"), history("4", kind="취소", ApprovalNum="없음")]
		self.assertEqual(self.collect_cards(*rows), (3, []))
		self.assertEqual(self.collect_cards(*rows), (0, []))
		first, cancelled = self.get("1"), self.get("2")
		self.assertNotIn(CARD_NUMBER, frappe.as_json(frappe.get_doc(card.CARD, first.card).as_dict()))
		self.assertEqual((first.supply_amount, first.deductible, cancelled.total_amount, cancelled.tax_amount), (10000, 1, -11000, -1000))
		self.assertEqual((first.status, cancelled.status, self.get("4").status), ("미처리", "미처리", "확인 필요"))
		self.assertEqual(card.make_journal_entries([first.name])["made"], 0)  # 계정과목이 없습니다.
		card.set_account([first.name, cancelled.name], self.expense)
		self.assertEqual(card.make_journal_entries([first.name, cancelled.name]), {"made": 2, "errors": []})
		first.reload()
		entry = frappe.get_doc("Journal Entry", first.journal_entry)
		rows = [(r.account.split(" - ")[1], r.debit, r.credit) for r in entry.accounts]
		self.assertEqual(rows, [("소모품비", 10000, 0), ("부가세대급금", 1000, 0), ("미지급금", 0, 11000)])
		self.assertEqual((entry.docstatus, entry.posting_date), (1, getdate("2026-09-01")))

		from erpnext_korea.erpnext_korea.report.korea_card_vat_summary.korea_card_vat_summary import execute

		_, data, _ = execute({"company": self.company, "from_date": "2026-09-01", "to_date": "2026-09-30"})
		row = next(r for r in data if r.get("store_name") == "처음 간 가게")
		self.assertEqual((row["count"], row["supply"], row["tax"]), (2, 0, 0))
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc(card.TRANSACTION, first.name)
		entry.cancel()
		first.reload()
		self.assertEqual((first.status, first.journal_entry), ("미처리", None))
		self.assertEqual(self.collect_cards(history("5", **new_store))[0], 1)
		self.assertEqual(self.get("5").expense_account, self.expense)  # 같은 가맹점에 쓴 계정

	def test_card_changes_are_reported_once(self):
		self.use(test_mode=0)
		self.collect_cards(history("11"))
		self.collect_cards(history("11", 9900, Tax=900))
		doc = self.get("11")
		self.assertEqual((doc.status, doc.total_amount), ("확인 필요", 11000))
		card.set_status([doc.name], "미처리")
		self.collect_cards(history("11", 9900, Tax=900))
		self.assertEqual(self.get("11").status, "미처리")

	def test_amended_entry_is_linked_again(self):
		self.use(test_mode=0)
		self.collect_cards(history("61"))
		name = self.get("61").name
		card.set_account([name], self.expense)
		card.make_journal_entries([name])
		entry = frappe.get_doc("Journal Entry", self.get("61").journal_entry)
		doc = self.get("61")
		doc.deductible = 0
		with self.assertRaisesRegex(frappe.ValidationError, "전표를 먼저 취소"):
			doc.save()
		entry.cancel()
		amended = frappe.copy_doc(entry)
		amended.amended_from = entry.name
		amended.insert()
		self.assertIn("초안이 있습니다", card.make_journal_entries([name])["errors"][0])
		wrong = frappe.copy_doc(entry)
		wrong.amended_from = entry.name
		wrong.accounts[0].debit_in_account_currency = 11000
		wrong.accounts = [wrong.accounts[0], wrong.accounts[2]]
		wrong.insert(set_name="WRONG-JV")
		frappe.db.savepoint("wrong")
		with self.assertRaisesRegex(frappe.ValidationError, "부가세가 카드 내역"):
			wrong.submit()
		frappe.db.rollback(save_point="wrong")
		amended.submit()
		self.assertEqual((self.get("61").journal_entry, self.get("61").status), (amended.name, "전표 완료"))
		doc = self.get("61")
		doc.approval_type = "취소"
		with self.assertRaisesRegex(frappe.ValidationError, "전표를 먼저 취소"):
			doc.save()

	def test_old_transactions_are_not_missed(self):
		self.use(test_mode=0)
		self.collect_cards(number="5555000000006666")
		name = frappe.db.get_value(card.CARD, {"card_number": "5555-****-****-6666"})
		self.assertFalse(frappe.db.get_value(card.CARD, name, "collected_to"))  # 아직 받은 내역이 없습니다.
		self.collect_cards(history("71"), number="5555000000006666")
		self.assertEqual(frappe.db.get_value(card.CARD, name, "collected_to"), getdate())
		doc = frappe.get_doc(card.CARD, name)
		doc.disabled = 1
		doc.save()
		doc.disabled = 0
		doc.save()
		self.assertFalse(doc.collected_to)
		today = getdate()
		self.assertEqual(barobill.period(None, "2025-01-01")[0], getdate("2025-01-01"))
		self.assertEqual(barobill.period(str(today), "2025-01-01")[0], frappe.utils.add_days(today, -7))
		self.assertEqual(barobill.period("2026-06-30", "2025-01-01")[0], getdate("2026-04-01"))

	def test_same_payment_from_the_other_target(self):
		self.use(test_mode=0)
		self.assertEqual(self.collect_cards(history("81"), target="APPROVAL")[0], 1)
		self.assertEqual(self.collect_cards(history("82", ApprovalNum="A81"))[0], 0)
		self.assertEqual(self.get("82").external_id, "purchase-82")
		usd = {"CurrencyCode": "USD", "Tax": 0, "ApprovalNum": "A83"}
		self.collect_cards(history("83", 12.5, **usd), target="APPROVAL")
		doc = self.get("83")
		doc.total_amount = 17000
		doc.save()
		self.assertEqual(self.collect_cards(history("84", 17120, ForeignApprovalAmount=12.5, **usd))[0], 0)
		self.assertEqual((self.get("84").name, self.get("84").status), (doc.name, "확인 필요"))

	def test_signs_and_unknown_types(self):
		self.use(test_mode=0)
		self.collect_cards(history("91"), history("92", kind="승인취소", ApprovalNum="A91"), history("93", -5000, Tax=0), history("94", kind="보류"))
		self.assertEqual([self.get(k).total_amount for k in ("92", "93")], [-11000, -5000])
		self.assertEqual([self.get(k).status for k in ("92", "93", "94")], ["미처리", "확인 필요", "확인 필요"])
		doc = self.get("92")
		doc.total_amount, doc.tax_amount = 11000, 1000  # 취소에 양수를 넣은 경우
		doc.save()
		self.assertEqual((doc.total_amount, doc.tax_amount), (-11000, -1000))

	def test_deductible_follows_the_last_choice(self):
		self.use(test_mode=0)
		gas = {"StoreName": "주유소", "StoreCorpNum": "1248100998"}
		self.collect_cards(history("1001", **gas))
		card.set_account([self.get("1001").name], self.expense, "불공제")
		self.collect_cards(history("1002", ApprovalDT="20260905100000", **gas), history("1003", kind="취소", ApprovalNum="A1001", Tax=0, **gas))
		self.assertEqual((self.get("1002").expense_account, self.get("1002").deductible), (self.expense, 0))
		card.set_account([self.get("1002").name], self.expense, "공제")
		self.collect_cards(history("1006", ApprovalDT="20260910100000", **{**gas, "StoreTaxType": 2}))  # 간이과세자로 바뀐 가맹점
		self.assertEqual(self.get("1006").deductible, 0)
		self.collect_cards(history("1004", Tax=0, StoreTaxType=0, StoreName="늦은 세액", StoreCorpNum=""))
		self.collect_cards(history("1004", StoreName="늦은 세액", StoreCorpNum=""))
		self.assertEqual((self.get("1004").tax_amount, self.get("1004").supply_amount, self.get("1004").deductible), (1000, 10000, 1))
		self.collect_cards(history("1005", kind="취소", ApprovalNum="A1004", Tax=0))
		card.set_account([self.get("1005").name], self.expense)
		self.assertIn("공제 여부가 다릅니다", card.make_journal_entries([self.get("1005").name])["errors"][0])

	def test_one_failing_card_does_not_stop_the_rest(self):
		self.use(test_mode=0)
		cards = {"CardInfo": [{"CardNum": n, "CollectTarget": "PURCHASE", "CardCompanyCode": "KB", "CardCompanyName": "KB카드"} for n in ("1111000000002222", "3333000000004444")]}
		def histories(_):
			bad = self.fake.value("GetPurchaseHistories", "CardNum").startswith("1111")
			return {"CurrentPage": -50102} if bad else page("Histories", history("1101"))
		frappe.db.commit()
		with self.server(GetCards=cards, GetPurchaseHistories=histories):
			count, errors = card._collect(self.settings)
		self.assertEqual((count, len(errors)), (1, 1))
		self.assertNotIn("1111000000002222", errors[0])

	def test_foreign_card_payment(self):
		self.use(test_mode=0)
		usd = {"CurrencyCode": "USD", "Tax": 0}
		self.collect_cards(history("21", 12.5, **usd), target="APPROVAL")
		doc = self.get("21")
		self.assertEqual((doc.status, doc.foreign_amount, doc.total_amount), ("확인 필요", 12.5, 0))
		self.collect_cards(history("22", 12.5, ForeignApprovalAmount=17000, **usd), target="APPROVAL", company="BC", number="9999000011112222")
		self.assertEqual((self.get("22").total_amount, self.get("22").foreign_amount), (17000, 12.5))

	def test_cards_with_same_visible_digits(self):
		self.use(test_mode=0)
		self.collect_cards(history("31"), number="4444000000005555")
		self.collect_cards(history("31"), number="4444999999995555")
		self.assertEqual(frappe.db.count(card.TRANSACTION, {"external_id": "purchase-31"}), 2)

	def test_uploaded_transactions(self):
		self.use(test_mode=0)
		payment = frappe.db.get_value("Account", {"company": self.company, "account_name": "미지급금"})
		own = frappe.get_doc(doctype=card.CARD, company=self.company, card_name="엑셀 카드", card_number="7777-0000-0000-8888", payment_account=payment).insert()
		self.assertEqual(own.card_number, "7777-****-****-8888")
		new = lambda **v: frappe.get_doc(  # noqa: E731
			{"doctype": card.TRANSACTION, "card": own.name, "used_at": "2026-09-01 12:30:00", "store_name": "식당", "approval_number": "A41", "total_amount": 11000, "tax_amount": 1000, "deductible": 1, **v}
		)
		doc = new().insert()
		self.assertEqual((doc.company, doc.deductible), (self.company, 1))
		with self.assertRaisesRegex(frappe.ValidationError, "이미 있는"):
			new().insert()
		self.assertEqual(self.collect_cards(history("41"), number="7777000000008888")[0], 0)
		self.assertEqual(self.get("41").name, doc.name)
		doc.reload()
		doc.expense_account = frappe.db.get_value("Account", {"company": self.company, "account_name": ("in", card.ENTERTAINMENT)})
		doc.save()
		self.assertFalse(doc.deductible)

	def test_test_cards_cannot_reach_the_ledger(self):
		self.collect_cards(history("51"))
		name = self.get("51").name
		card.set_account([name], self.expense)
		self.assertIn("테스트 환경", card.make_journal_entries([name])["errors"][0])

	def test_card_error_is_kept(self):
		frappe.db.commit()
		with self.server(GetCards={"CardInfo": [{"CardNum": "-10002"}]}):
			_, errors = card._collect(self.settings)
		self.assertRegex(errors[0], "인증키가 올바르지.*-10002")
		self.assertIn("-10002", frappe.db.get_value(SETTINGS, self.settings.name, "card_error"))
