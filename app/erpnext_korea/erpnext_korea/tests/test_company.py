"""새 회사의 기본 설정과 한국식 재무제표를 확인합니다."""

import unittest

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.desk.query_report import run

from erpnext_korea import korea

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

	def report(self, name, template, year="2026", company=COMPANY, accumulated=1):
		filters = {
			"company": company, "filter_based_on": "Fiscal Year", "from_fiscal_year": year, "to_fiscal_year": year, "period_start_date": f"{year}-01-01",
			"period_end_date": f"{year}-12-31", "periodicity": "Yearly", "report_template": template, "selected_view": "Report", "accumulated_values": accumulated,
		}
		result = run(name, filters)
		period = [c["fieldname"] for c in result["columns"] if c.get("fieldtype") == "Currency"][-1]
		return {r["account_name"]: r.get(period) for r in result["result"] if isinstance(r, dict) and r.get("account_name")}

	def entry(self, *rows, date="2026-06-30"):
		doc = frappe.get_doc(
			doctype="Journal Entry", company=COMPANY, posting_date=date,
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

	def balanced(self, year):
		bs = self.report("Balance Sheet", "한국식 재무상태표", year)
		self.assertEqual(bs["자산총계"], bs["부채와자본총계"], (year, bs))
		return bs

	def test_5_previous_year_and_closing(self):
		"""결산한 이익을 두 번 더하지 않고, 누적으로 봐도 전년도 손익이 섞이지 않습니다."""
		if not frappe.db.exists("Fiscal Year", "2025"):
			frappe.get_doc(doctype="Fiscal Year", year="2025", year_start_date="2025-01-01", year_end_date="2025-12-31").insert()
		self.entry(("보통예금", 200000), ("상품매출", -200000), date="2025-06-30")
		for accumulated in (0, 1):
			self.assertEqual(self.report("Profit and Loss Statement", "한국식 손익계산서", accumulated=accumulated)["Ⅹ. 당기순이익"], 32300)
		before = {year: self.balanced(year)["자산총계"] for year in ("2025", "2026")}
		frappe.db.set_single_value("Accounts Settings", "use_legacy_controller_for_pcv", 1)
		frappe.get_doc(
			doctype="Period Closing Voucher", company=COMPANY, fiscal_year="2025", transaction_date="2025-12-31", period_start_date="2025-01-01",
			period_end_date="2025-12-31", closing_account_head=self.account("이월이익잉여금"), remarks="결산", cost_center=self.company.cost_center,
		).insert().submit()
		self.assertTrue(frappe.db.exists("GL Entry", {"company": COMPANY, "voucher_type": "Period Closing Voucher", "account": self.account("이월이익잉여금")}))
		self.assertEqual({year: self.balanced(year)["자산총계"] for year in before}, before)
		self.assertEqual(self.balanced("2025")["Ⅲ. 이익잉여금"], 200000)
		self.assertEqual(self.report("Profit and Loss Statement", "한국식 손익계산서", "2025")["Ⅹ. 당기순이익"], 200000)

	def test_6_subgroups_and_disabled_accounts(self):
		group = frappe.get_doc(doctype="Account", company=COMPANY, account_name="인건비", parent_account=self.account("판매비와관리비"), is_group=1).insert()
		frappe.get_doc(doctype="Account", company=COMPANY, account_name="잡급", parent_account=group.name).insert()
		self.entry(("잡급", 7000), ("보통예금", -7000))
		self.entry(("정기예금", 5000), ("보통예금", -5000))
		before = self.balanced("2026")
		frappe.db.set_value("Account", self.account("정기예금"), "disabled", 1)
		self.assertEqual(self.balanced("2026"), before)
		self.assertEqual(self.report("Profit and Loss Statement", "한국식 손익계산서")["Ⅳ. 판매비와관리비"], 27000)

	def test_7_company_copied_from_another(self):
		copy = frappe.get_doc(
			doctype="Company", company_name="복사회사", abbr="CP", country="Korea, Republic of", default_currency="KRW",
			create_chart_of_accounts_based_on="Existing Company", existing_company=COMPANY,
		).insert()
		copy.reload()
		names = [copy.default_receivable_account, copy.default_payable_account, copy.default_inventory_account, copy.default_advance_paid_account]
		self.assertEqual([frappe.db.get_value("Account", n, "account_name") for n in names], ["외상매출금", "외상매입금", "상품", "선급금"])

	def test_4_defaults(self):
		frappe.defaults.set_user_default("Company", COMPANY)
		boot = frappe._dict()
		korea.add_boot_info(boot)
		self.assertEqual(boot.default_report_templates, korea.REPORT_TEMPLATES)
		self.assertTrue(self.company.book_advance_payments_in_separate_party_account)
		self.assertEqual((self.company.default_receivable_account, self.company.default_payable_account), (self.account("외상매출금"), self.account("외상매입금")))
