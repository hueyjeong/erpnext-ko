"""새 회사의 기본 설정과 한국식 재무제표를 확인합니다."""

import unittest

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.desk.query_report import run

COMPANY = "재무시험"


class TestCompany(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.company = frappe.get_doc(
			doctype="Company", company_name=COMPANY, abbr="FT", country="Korea, Republic of", default_currency="KRW",
			create_chart_of_accounts_based_on="Standard Template", chart_of_accounts="한국 계정과목표",
		).insert()
		cls.company.reload()

	def account(self, name):
		return frappe.db.get_value("Account", {"company": COMPANY, "account_name": name})

	def ledger(self, doc):
		rows = frappe.get_all("GL Entry", {"voucher_no": doc.name, "is_cancelled": 0}, ["account", "debit", "credit"])
		return sorted((frappe.db.get_value("Account", r.account, "account_name"), r.debit - r.credit) for r in rows)

	def report(self, name, template):
		filters = {
			"company": COMPANY, "filter_based_on": "Fiscal Year", "from_fiscal_year": "2026", "to_fiscal_year": "2026", "period_start_date": "2026-01-01",
			"period_end_date": "2026-12-31", "periodicity": "Yearly", "report_template": template, "selected_view": "Report", "accumulated_values": 1,
		}
		result = run(name, filters)
		period = [c["fieldname"] for c in result["columns"] if c.get("fieldtype") == "Currency"][-1]
		return {r["account_name"]: r.get(period) for r in result["result"] if isinstance(r, dict) and r.get("account_name")}

	def entry(self, *rows):
		doc = frappe.get_doc(
			doctype="Journal Entry", company=COMPANY, posting_date="2026-06-30",
			accounts=[
				{"account": self.account(a), "debit_in_account_currency": max(v, 0), "credit_in_account_currency": max(-v, 0), "cost_center": self.company.cost_center}
				for a, v in rows
			],
		)
		doc.insert()
		doc.submit()

	def test_1_advance_is_booked_as_a_liability(self):
		customer = frappe.get_doc(doctype="Customer", customer_name="선수금 고객").insert().name
		item = frappe.get_doc(doctype="Item", item_code="FT-1", item_name="용역", item_group=frappe.db.get_value("Item Group", {"is_group": 0}), stock_uom="Nos", is_stock_item=0).insert().name
		order = frappe.get_doc(
			doctype="Sales Order", company=COMPANY, customer=customer, currency="KRW", transaction_date="2026-06-30", delivery_date="2026-06-30",
			items=[{"item_code": item, "qty": 1, "rate": 100000}],
		).insert()
		order.submit()
		payment = get_payment_entry("Sales Order", order.name, party_amount=30000)
		payment.update({"posting_date": "2026-06-30", "reference_no": "1", "reference_date": "2026-06-30"})
		payment.insert()
		payment.submit()
		self.assertEqual(self.ledger(payment), [("보통예금", 30000), ("선수금", -30000)])
		invoice = make_sales_invoice(order.name)
		invoice.update({"set_posting_time": 1, "posting_date": "2026-06-30"})
		invoice.set_advances()
		invoice.advances[0].allocated_amount = 30000
		invoice.insert()
		invoice.submit()
		self.assertEqual(invoice.outstanding_amount, 70000)
		balance = lambda name: sum(r.debit - r.credit for r in frappe.get_all("GL Entry", {"account": self.account(name), "is_cancelled": 0}, ["debit", "credit"]))  # noqa: E731
		self.assertEqual((balance("선수금"), balance("외상매출금")), (0, 70000))

	def test_2_financial_statements(self):
		self.entry(("보통예금", 1000000), ("자본금", -1000000))
		self.entry(("상품매출원가", 40000), ("급여", 20000), ("이자비용", 3000), ("법인세비용", 5000), ("이자수익", -1000), ("보통예금", -67000))
		pl = self.report("Profit and Loss Statement", "한국식 손익계산서")
		expected = {
			"Ⅰ. 매출액": 100000, "Ⅱ. 매출원가": 40000, "Ⅲ. 매출총이익": 60000, "Ⅳ. 판매비와관리비": 20000, "Ⅴ. 영업이익": 40000, "Ⅵ. 영업외수익": 1000,
			"Ⅶ. 영업외비용": 3000, "Ⅷ. 법인세비용차감전순이익": 38000, "Ⅸ. 법인세비용": 5000, "Ⅹ. 당기순이익": 33000,
		}
		self.assertEqual(pl, expected)
		bs = self.report("Balance Sheet", "한국식 재무상태표")
		self.assertEqual((bs["자산총계"], bs["부채총계"], bs["자본총계"], bs["부채와자본총계"]), (1033000, 0, 1033000, 1033000))
		self.assertEqual((bs["Ⅰ. 자본금"], bs["Ⅲ. 이익잉여금"], bs["(1) 당좌자산"]), (1000000, 33000, 1033000))
		self.assertFalse([k for k in (*pl, *bs) if k.startswith("분류되지")])

	def test_3_unclassified_accounts_are_shown(self):
		"""손익 그룹 밖에 만든 계정도 합계에서 빠지지 않습니다."""
		frappe.get_doc(doctype="Account", company=COMPANY, account_name="엉뚱한 비용", parent_account=self.account("비용")).insert()
		self.entry(("엉뚱한 비용", 700), ("보통예금", -700))
		pl = self.report("Profit and Loss Statement", "한국식 손익계산서")
		missing = [v for k, v in pl.items() if k.startswith("분류되지")]
		self.assertEqual((missing, pl["Ⅹ. 당기순이익"]), ([-700], 32300))

	def test_4_defaults(self):
		self.assertEqual(frappe.db.get_default("profit_and_loss_template"), "한국식 손익계산서")
		self.assertTrue(self.company.book_advance_payments_in_separate_party_account)
		self.assertEqual((self.company.default_receivable_account, self.company.default_payable_account), (self.account("외상매출금"), self.account("외상매입금")))
