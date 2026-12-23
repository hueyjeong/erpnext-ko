"""한국 계정과목표로 만든 회사가 있는 사이트에서 실행합니다. 볼타 응답은 문서의 예시와 같은 형식의 가짜 값입니다."""

import copy
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from erpnext_korea import collect, korea

NUMBER = "2208162517"


def expense(id, supply=100000, tax=10000, **values):
	party = {
		"identificationNumberType": "BUSINESS", "identificationNumber": "1248100998", "organizationName": "수집 공급업체", "representativeName": "이공급",
		"address": "경기도 수원시 영통구 삼성로 129", "businessType": "도매", "businessItem": "사무용품", "manager": None, "taxRegistrationId": None,
	}
	invoice = {
		"ntsTransactionId": f"20260901-20000000-0000{id}", "invoiceType": "TAX_INVOICE", "purpose": "CLAIM", "writtenDate": "2026-09-01",
		"issuedAt": "2026-09-01T02:00:00Z", "supplier": party, "supplied": {**party, "identificationNumber": NUMBER}, "trustee": None,
		"totalSupplyCost": supply, "totalTax": tax, "totalAmount": supply + tax, "description": None, "amendReason": None, "importDeclaration": None,
		"items": [{"date": "2026-09-01", "name": "사무용품", "specification": None, "quantity": 5, "unitPrice": supply / 5, "supplyCost": supply, "tax": tax, "description": None}],
	}
	return {"status": "ACTIVE", "id": str(id), "type": "HOMETAX_TAX_INVOICE", "taxInvoice": {**invoice, **values}}


def bank(id, kind="DEPOSIT", amount=1100000, account="123456-01-234567", at="2026-09-01T16:30:00Z"):
	return {
		"status": "ACTIVE", "id": str(id), "bankAccountId": "1", "bankCode": "004", "accountNumber": account, "transactionAt": at,
		"transactionType": kind, "amount": amount, "balanceAfterTransaction": 1, "description": "주식회사볼타", "currencyCode": "KRW",
	}


def response(body, status=200):
	return SimpleNamespace(ok=status < 400, status_code=status, json=lambda: copy.deepcopy(body))


class TestCollect(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.company = frappe.db.get_value("Company", {"chart_of_accounts": "한국 계정과목표"})
		frappe.db.set_value("Company", cls.company, "tax_id", "220-81-62517")
		frappe.clear_document_cache("Company", cls.company)
		frappe.defaults.set_user_default("Company", cls.company)

	def collect_bank(self):
		self.settings.reload()
		return collect.collect_bank(self.settings, self.errors)

	def setUp(self):
		self.errors = []
		for name in frappe.get_all("Korea Tax Invoice Settings", pluck="name"):
			frappe.delete_doc("Korea Tax Invoice Settings", name, force=True)
		self.settings = frappe.get_doc(
			doctype="Korea Tax Invoice Settings", company=self.company, provider="볼타", test_mode=0, bolta_api_key="live_x", contact_name="담당",
			contact_email="tax@example.com", purchase_provider="볼타", bank_provider="볼타", collect_from="2026-01-01",
		).insert()

	def pages(self, *pages):
		"""앞 쪽의 nextCursor를 보내야 다음 쪽을 돌려줍니다."""
		self.cursors = []

		def request(method, url, params=None, **kwargs):
			self.cursors.append(params["cursor"])
			i = int(params["cursor"] or 0)
			if i >= len(pages):
				return response({"items": [], "nextCursor": str(i), "hasMore": False})
			return response({"items": pages[i], "nextCursor": str(i + 1), "hasMore": i + 1 < len(pages)})

		return patch("requests.request", request)

	def collect(self, *pages):
		with self.pages(*pages):
			return collect.collect_purchases(self.settings, self.errors)

	def get(self, id):
		return frappe.get_doc(collect.DOCTYPE, {"external_id": str(id), "company": self.company})

	def test_collect_resumes_and_updates(self):
		self.assertEqual(self.collect([expense(101)], [expense(102, 5000, 500), {"status": "PENDING", "id": "103"}]), 2)
		self.assertEqual(self.cursors, [None, "1"])
		self.settings.reload()
		self.assertEqual(self.settings.expense_cursor, "2")
		self.assertEqual(self.collect([], [], [expense(101, 200000, 20000), {"status": "REMOVED", "id": "102"}]), 0)
		self.assertEqual(self.cursors, ["2"])
		self.assertEqual((self.get(101).supply_amount, len(self.get(101).items)), (200000, 1))
		self.assertFalse(frappe.db.exists(collect.DOCTYPE, {"external_id": "102"}))

	def test_make_purchase_invoice(self):
		self.collect([expense(201, 33335, 3334), expense(202, -50000, -5000, amendReason="RETURNED"), expense(203, 7000, 0, invoiceType="INVOICE"), expense(204, 8000, 0, invoiceType="ZERO_RATED_TAX_INVOICE")])
		if not collect.find_supplier(self.get(201).name):
			with self.assertRaisesRegex(frappe.ValidationError, "공급업체가 없습니다"):
				collect.make_purchase_invoice(self.get(201).name)
		for id in (201, 202, 203, 204):
			doc = self.get(id)
			name = collect.make_purchase_invoice(doc.name, create_supplier=1)
			self.assertEqual(collect.make_purchase_invoice(doc.name), name)
			invoice = frappe.get_doc("Purchase Invoice", name)
			self.assertEqual((invoice.net_total, invoice.total_taxes_and_charges, invoice.bill_no), (doc.supply_amount, doc.tax_amount, doc.nts_confirm_number))
			invoice.submit()
			self.assertEqual((self.get(id).status, self.get(id).purchase_invoice), ("처리 완료", name))
			invoice.cancel()
			self.assertEqual((self.get(id).status, self.get(id).purchase_invoice), ("미처리", None))

	def test_import_invoice_is_not_a_purchase(self):
		self.collect([expense(301, invoiceType="IMPORT_TAX_INVOICE")])
		with self.assertRaisesRegex(frappe.ValidationError, "수입세금계산서"):
			collect.make_purchase_invoice(self.get(301).name, create_supplier=1)

	def test_matches_invoice_entered_by_hand(self):
		self.collect([expense(401, 41000, 4100)])
		name = collect.make_purchase_invoice(self.get(401).name, create_supplier=1)
		frappe.db.set_value("Purchase Invoice", name, "kr_purchase_tax_invoice", None)
		frappe.get_doc("Purchase Invoice", name).submit()  # 직접 입력한 청구서를 나중에 확정한 경우
		self.assertEqual(self.get(401).purchase_invoice, name)
		self.get(401).db_set({"purchase_invoice": None, "status": "미처리"})
		frappe.db.set_value("Purchase Invoice", name, "kr_purchase_tax_invoice", None)
		self.settings.db_set("expense_cursor", None)
		self.collect([expense(401, 41000, 4100)])  # 청구서를 먼저 입력하고 나중에 수집한 경우
		self.assertEqual(self.get(401).purchase_invoice, name)

	def test_wrong_business_is_rejected(self):
		item = expense(501)
		item["taxInvoice"]["supplied"]["identificationNumber"] = "1234567891"
		with self.assertRaisesRegex(frappe.ValidationError, "사업자와 회사"):
			self.collect([item])

	def test_bank_transactions(self):
		with self.pages([bank(1)]):
			self.assertEqual(self.collect_bank(), (0, {"123456-01-234567"}))
		self.settings.reload()
		self.assertEqual(self.settings.bank_cursor, "1")
		frappe.get_doc(doctype="Bank", bank_name="국민은행").insert()
		account = frappe.db.get_value("Account", {"company": self.company, "account_name": "보통예금"})
		frappe.get_doc(doctype="Bank Account", account_name="운영자금", bank="국민은행", is_company_account=1, company=self.company, account=account, bank_account_no="12345601234567").insert()
		self.settings.reload()
		self.assertFalse(self.settings.bank_cursor)
		for expected in ((2, set()), (0, set())):
			self.settings.db_set("bank_cursor", None)
			with self.pages([bank(1), bank(2, "WITHDRAW", 55000), bank(3, "OTHER", 0)]):
				self.assertEqual(self.collect_bank(), expected)
		first = frappe.get_doc("Bank Transaction", {"transaction_id": "bolta-1"})
		self.assertEqual((first.date, first.deposit, first.docstatus), (getdate("2026-09-02"), 1100000, 1))  # 한국 시간으로 다음 날
		self.settings.db_set("bank_cursor", None)
		with self.pages([{"status": "REMOVED", "id": "1"}]):
			self.collect_bank()
		self.assertEqual(frappe.db.get_value("Bank Transaction", first.name, "docstatus"), 2)

		def again(*items):
			self.settings.db_set("bank_cursor", None)
			with self.pages(list(items)):
				self.collect_bank()
			return frappe.get_all("Bank Transaction", {"transaction_id": ("like", "bolta-%"), "docstatus": 1}, ["deposit", "withdrawal"], order_by="deposit")

		self.assertEqual(len(again(bank(1))), 2)  # 볼타에서 되살아난 거래
		self.assertEqual(again(bank(1, amount=2000))[-1].deposit, 2000)  # 금액이 바뀐 거래
		frappe.get_doc("Bank Transaction", {"transaction_id": "bolta-1"}).cancel()
		self.assertEqual(len(again(bank(1, amount=2000))), 1)  # 사용자가 취소한 거래는 다시 만들지 않습니다.

		def register_account(method, url, params=None, **kwargs):  # 수집하는 동안 계좌를 등록한 경우
			frappe.db.set_value("Korea Tax Invoice Settings", self.settings.name, "bank_cursor", None)
			return response({"items": [], "nextCursor": "9", "hasMore": False})

		self.settings.db_set("bank_cursor", "5")
		with patch("requests.request", register_account):
			self.collect_bank()
		self.assertFalse(frappe.db.get_value("Korea Tax Invoice Settings", self.settings.name, "bank_cursor"))

	def test_overlapping_runs_do_not_duplicate(self):
		frappe.db.commit()
		frappe.db.get_value("Korea Tax Invoice Settings", self.settings.name, "expense_cursor")  # 조회 시점을 고정합니다.
		site, name, failures = frappe.local.site, self.settings.name, []

		def other():
			frappe.init(site)
			frappe.connect()
			try:
				frappe.set_user("Administrator")
				collect._collect(frappe.get_doc("Korea Tax Invoice Settings", name))
			except Exception as e:
				failures.append(e)
			finally:
				frappe.destroy()

		self.settings.db_set("bank_provider", "")
		frappe.db.commit()
		frappe.db.get_value("Korea Tax Invoice Settings", name, "expense_cursor")
		with self.pages([expense(601, 61000, 6100)]):
			thread = threading.Thread(target=other)
			thread.start()
			thread.join()
			collect._collect(self.settings)
		self.assertEqual(failures, [])
		self.assertEqual(self.cursors, [None, "1"])
		self.assertEqual(frappe.db.count(collect.DOCTYPE, {"external_id": "601"}), 1)

	def test_duplicate_record_is_rejected_by_database(self):
		self.collect([expense(602)])
		copy_of = frappe.copy_doc(self.get(602))
		with self.assertRaises((frappe.UniqueValidationError, frappe.DuplicateEntryError)):
			copy_of.insert()

	def test_one_bad_item_does_not_stop_the_rest(self):
		bad = expense(702)
		bad["taxInvoice"]["writtenDate"] = "날짜 아님"
		self.assertEqual(self.collect([expense(701, 71000, 7100)], [bad, expense(703, 73000, 7300)], [expense(704, 74000, 7400)]), 3)
		self.assertEqual(len(self.errors), 1)
		self.settings.reload()
		self.assertEqual(self.settings.expense_cursor, "1")  # 실패한 쪽부터 다시 받습니다.
		self.assertEqual(self.collect([], [expense(702), expense(703, 73000, 7300)], [expense(704, 74000, 7400)]), 1)
		self.settings.reload()
		self.assertEqual(self.settings.expense_cursor, "3")

	def test_removed_item_with_draft_is_kept(self):
		self.collect([expense(801, 81000, 8100)])
		draft = collect.make_purchase_invoice(self.get(801).name, create_supplier=1)
		with self.assertRaisesRegex(frappe.ValidationError, "연결된 세금계산서"):
			collect.set_excluded(self.get(801).name, 1)
		self.settings.db_set("expense_cursor", None)
		self.collect([{"status": "REMOVED", "id": "801"}, expense(802, 82000, 8200)])
		self.assertEqual(self.errors, [])
		self.assertTrue(self.get(801) and self.get(802))
		frappe.delete_doc("Purchase Invoice", draft)

	def test_resident_number_is_not_stored(self):
		item, buyer = expense(901, 91000, 9100), expense(902, 92000, 9200)
		item["taxInvoice"]["supplier"] = {**item["taxInvoice"]["supplier"], "identificationNumberType": "RESIDENT", "identificationNumber": "9001011234567", "organizationName": None}
		buyer["taxInvoice"]["supplied"] = {**buyer["taxInvoice"]["supplied"], "identificationNumberType": "RESIDENT", "identificationNumber": "9001011234567"}
		self.assertEqual(self.collect([item, buyer]), 2)
		for id in (901, 902):
			self.assertNotIn("900101", frappe.as_json(self.get(id).as_dict()).replace("-", ""))
		self.assertFalse(self.get(901).supplier_tax_id)

	def test_amounts_must_match_when_submitted(self):
		self.collect([expense(1001, 100100, 10010)])
		invoice = frappe.get_doc("Purchase Invoice", collect.make_purchase_invoice(self.get(1001).name, create_supplier=1))
		invoice.items[0].update({"qty": 1, "rate": 1000})
		invoice.save()
		with self.assertRaisesRegex(frappe.ValidationError, "금액이 세금계산서와 다릅니다"):
			invoice.submit()

	def test_changed_after_link_needs_review(self):
		self.collect([expense(1101, 110100, 11010)])
		invoice = frappe.get_doc("Purchase Invoice", collect.make_purchase_invoice(self.get(1101).name, create_supplier=1))
		invoice.submit()
		self.settings.db_set("expense_cursor", None)
		self.collect([expense(1101, 300000, 30000)])
		self.assertEqual((self.get(1101).status, self.get(1101).purchase_invoice), ("확인 필요", invoice.name))
		invoice.cancel()
		self.assertEqual(self.get(1101).status, "미처리")

	def test_link_checks_supplier_and_fixes_date(self):
		self.collect([expense(1201, 120100, 12010)])
		doc = self.get(1201)
		name = collect.make_purchase_invoice(doc.name, create_supplier=1)
		frappe.db.set_value("Purchase Invoice", name, {"kr_purchase_tax_invoice": None, "bill_date": "2026-03-01"})
		frappe.get_doc("Purchase Invoice", name).submit()
		self.assertEqual(self.get(1201).status, "미처리")
		stranger = frappe.get_doc(doctype="Supplier", supplier_name="무관한 업체", tax_id="220-81-62517").insert().name
		real = frappe.db.get_value("Purchase Invoice", name, "supplier")
		frappe.db.set_value("Purchase Invoice", name, "supplier", stranger)
		with self.assertRaisesRegex(frappe.ValidationError, "사업자등록번호가 세금계산서"):
			collect.link_purchase_invoice(doc.name, name)
		frappe.db.set_value("Purchase Invoice", name, "supplier", real)
		collect.link_purchase_invoice(doc.name, name)
		self.assertEqual(frappe.db.get_value("Purchase Invoice", name, "bill_date"), getdate("2026-09-01"))

	def test_test_data_cannot_reach_the_ledger(self):
		self.settings.update({"test_mode": 1, "bolta_api_key": "test_x"})
		self.settings.save()
		self.collect([expense(1301, 130100, 13010)])
		invoice = frappe.get_doc("Purchase Invoice", collect.make_purchase_invoice(self.get(1301).name, create_supplier=1))
		with self.assertRaisesRegex(frappe.ValidationError, "예시 자료"):
			invoice.submit()

	def test_decimal_rate_and_exempt_null_tax(self):
		item = expense(1401, 152350, 15235)
		item["taxInvoice"]["items"][0].update({"quantity": 100, "unitPrice": 1523.5})
		exempt = expense(1402, 14000, 0, invoiceType="INVOICE", totalTax=None)
		self.collect([item, exempt])
		self.assertEqual(self.get(1402).tax_amount, 0)
		for id in (1401, 1402):
			doc = self.get(id)
			invoice = frappe.get_doc("Purchase Invoice", collect.make_purchase_invoice(doc.name, create_supplier=1))
			self.assertEqual(invoice.net_total, doc.supply_amount)
			frappe.db.set_value("Purchase Invoice", invoice.name, "kr_purchase_tax_invoice", None)
			frappe.get_doc("Purchase Invoice", invoice.name).submit()
			frappe.db.set_value("Purchase Invoice", invoice.name, "kr_purchase_tax_invoice", None)
			doc.reload()
			doc.db_set({"status": "미처리", "purchase_invoice": None})
			frappe.delete_doc(collect.DOCTYPE, doc.name)
		self.settings.db_set("expense_cursor", None)
		self.collect([exempt])  # 청구서를 먼저 입력한 면세 매입
		self.assertEqual(self.get(1402).status, "처리 완료")

	def test_import_invoice_is_in_the_vat_summary(self):
		from erpnext_korea.erpnext_korea.report.korea_vat_summary.korea_vat_summary import execute

		self.collect([expense(1501, 700000, 70000, invoiceType="IMPORT_TAX_INVOICE", writtenDate="2026-01-15")])
		filters = {"company": self.company, "side": "매입", "from_date": "2026-01-15", "to_date": "2026-01-15", "tax_type": "세금계산서 (과세·영세율)"}
		_, data, message, _, _ = execute(filters)
		self.assertEqual((data[-1]["count"], data[-1]["supply"], data[-1]["tax"]), (1, 700000, 70000))
		self.assertIn("수입세금계산서 1건", message)

	def test_expired_cursor_restarts(self):
		self.settings.db_set("expense_cursor", "old")
		answers = [response({"code": "INVALID_CURSOR", "message": "x"}, 400), response({"items": [], "nextCursor": "1", "hasMore": False})]
		with patch("requests.request", side_effect=answers) as request:
			collect.collect_purchases(self.settings, self.errors)
		self.assertIsNone(request.call_args.kwargs["params"]["cursor"])

	def test_business_profile_fills_only_blanks(self):
		customer = frappe.get_doc(doctype="Customer", customer_name="조회 거래처", tax_id="124-81-00998", kr_ceo_name="기존 대표").insert()
		profile = {
			"organizationName": "테스트상사", "representativeName": "김볼타", "industry": {"businessType": "서비스업", "businessItem": "개발"},
			"contact": {"phone": None}, "address": {"roadAddress": "경기도 성남시 분당구 판교역로 166", "postalCode": "13529"},
		}
		with patch("requests.request", return_value=response(profile)):
			result = collect.fill_business_profile("Customer", customer.name)
		masked = frappe.get_doc(doctype="Customer", customer_name="가린 거래처", tax_id="124-81-00998").insert()
		with patch("requests.request", return_value=response({**profile, "representativeName": "김*수", "address": None})):
			self.assertEqual(collect.fill_business_profile("Customer", masked.name)["masked"], ["대표자명"])
		self.assertFalse(frappe.db.get_value("Customer", masked.name, "kr_ceo_name"))
		customer.reload()
		self.assertEqual((customer.kr_ceo_name, customer.kr_business_type, result["filled"]), ("기존 대표", "서비스업", ["업태", "종목", "주소"]))
		address = frappe.get_doc("Address", {"address_title": "조회 거래처"})
		self.assertEqual((address.state, address.city, address.address_line1), ("경기도", "성남시 분당구", "판교역로 166"))
		closed = {"registration": {"status": "CLOSED", "closedOn": "2026-01-01"}, "taxation": {"type": "GENERAL"}}
		with patch("requests.request", return_value=response(closed)):
			self.assertFalse(collect.check_business_status("Customer", customer.name)["active"])

	def test_split_address(self):
		for text, expected in (
			("서울특별시 강남구 가상로 1", ("서울특별시", "강남구", "가상로 1")),
			("세종특별자치시 한누리대로 2130", ("", "세종특별자치시", "한누리대로 2130")),
			("강원특별자치도 홍천군 홍천읍 석화로 93", ("강원특별자치도", "홍천군", "홍천읍 석화로 93")),
		):
			self.assertEqual(collect.split_address(text), expected)


class TestKorea(unittest.TestCase):
	def test_name_order(self):
		contact = frappe.get_doc(doctype="Contact", first_name="길동", last_name="홍").insert()
		self.assertEqual((contact.full_name, contact.name), ("홍길동", "홍길동"))
		contact.last_name = "홍"
		contact.save()
		self.assertEqual(contact.full_name, "홍길동")
		for first, last, expected in (("홍", "길동", "홍길동"), ("삼성", "전자", "삼성 전자"), ("민준", "남궁", "남궁민준")):
			self.assertEqual(frappe.get_doc(doctype="Contact", first_name=first, last_name=last).insert().full_name, expected)
		self.assertEqual(frappe.get_doc(doctype="Lead", lead_name="김 철수").insert().lead_name.replace(" ", ""), "김철수")
		self.assertEqual(frappe.get_doc(doctype="Contact", first_name="John", last_name="Smith").insert().full_name, "John Smith")

	def test_csv_bom(self):
		from werkzeug.wrappers import Response

		for text, expected in (("거래처", True), ("abc", False)):
			reply = Response(text.encode(), mimetype="text/csv")
			korea.add_csv_bom(reply)
			korea.add_csv_bom(reply)
			self.assertEqual(reply.get_data().count(korea.BOM), int(expected))
		reply = Response("거래처".encode(), mimetype="text/csv")
		korea.add_csv_bom(reply, SimpleNamespace(path="/api/method/frappe.core.doctype.file.file.download_file"))
		self.assertFalse(reply.get_data().startswith(korea.BOM))

	def test_seal(self):
		company = frappe.db.get_value("Company", {"chart_of_accounts": "한국 계정과목표"})
		self.assertEqual(korea.seal_image(company), "")
		png = b"\x89PNG\r\n\x1a\n" + b"\x00\xff" * 8
		file = frappe.get_doc(doctype="File", file_name="seal.png", content=png, is_private=1)
		with patch.object(type(file), "optimize_file", create=True):
			file.insert()
		frappe.db.set_value("Company", company, "kr_seal", file.file_url)
		frappe.clear_document_cache("Company", company)
		self.assertTrue(korea.seal_image(company).startswith("data:image/png;base64,iVBOR"))
		with patch.object(type(file), "get_content", side_effect=FileNotFoundError):
			self.assertEqual(korea.seal_image(company), "")
