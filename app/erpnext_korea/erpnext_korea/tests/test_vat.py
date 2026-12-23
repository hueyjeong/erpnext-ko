"""한국 계정과목표로 만든 회사가 있는 사이트에서 실행합니다."""

import unittest

import frappe
from frappe.utils import flt, today

from erpnext_korea.erpnext_korea.report.korea_vat_summary.korea_vat_summary import ELECTRONIC, MISSING, PAPER, execute


class TestVAT(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.company = frappe.db.get_value("Company", {"chart_of_accounts": "한국 계정과목표"})
		cls.warehouse = frappe.db.get_value("Warehouse", {"company": cls.company, "is_group": 0})
		cls.supplier = frappe.get_doc(
			doctype="Supplier", supplier_name="시험 공급업체", tax_id="124-81-00998", supplier_group=frappe.db.get_value("Supplier Group", {"is_group": 0})
		).insert().name
		cls.customer = frappe.get_doc(
			doctype="Customer", customer_name="합계표 거래처", tax_id="220-81-62517",
			customer_group=frappe.db.get_value("Customer Group", {"is_group": 0}), territory=frappe.db.get_value("Territory", {"is_group": 0}),
		).insert().name
		group = frappe.db.get_value("Item Group", {"is_group": 0})
		for code, stock in (("VAT-EXP", 0), ("VAT-STOCK", 1)):
			frappe.get_doc(doctype="Item", item_code=code, item_name=code, item_group=group, stock_uom="Nos", is_stock_item=stock).insert()

	def account(self, name):
		return frappe.db.get_value("Account", {"company": self.company, "account_name": name})

	def purchase(self, items, template="불공제 매입 (10%)", submit=True, **values):
		rows = [
			{"item_code": code, "qty": 1, "rate": rate, "warehouse": self.warehouse, **({"expense_account": self.account(account)} if account else {})}
			for code, rate, account in items
		]
		doc = frappe.get_doc(doctype="Purchase Invoice", company=self.company, supplier=self.supplier, currency="KRW", items=rows, **values)
		doc.taxes_and_charges = frappe.db.get_value("Purchase Taxes and Charges Template", {"company": self.company, "title": template})
		doc.append_taxes_from_master()
		doc.insert()
		if submit:
			doc.submit()
		return doc

	def balances(self, voucher):
		result = {}
		for row in frappe.get_all("GL Entry", {"voucher_no": voucher, "is_cancelled": 0}, ["account", "debit", "credit"]):
			name = frappe.db.get_value("Account", row.account, "account_name")
			result[name] = result.get(name, 0) + flt(row.debit) - flt(row.credit)
		return {k: v for k, v in result.items() if v}

	def test_nondeductible_vat_becomes_cost(self):
		doc = self.purchase([("VAT-EXP", 100000, "기업업무추진비")])
		self.assertEqual(self.balances(doc.name), {"기업업무추진비": 110000, "외상매입금": -110000})
		doc = self.purchase([("VAT-EXP", 100000, "기업업무추진비"), ("VAT-EXP", 50000, "차량유지비"), ("VAT-STOCK", 200000, None)], update_stock=1)
		self.assertEqual(self.balances(doc.name), {"기업업무추진비": 110000, "차량유지비": 55000, "상품": 220000, "외상매입금": -385000})

	def test_nondeductible_rounding(self):
		for upd in (1, 0):
			for stock, expense in (((33335, 33335), 10000), ((12345, 6789), 1111), ((15, 25), 35)):
				items = [("VAT-STOCK", rate, None) for rate in stock] + [("VAT-EXP", expense, "기업업무추진비")]
				doc = self.purchase(items, update_stock=upd)
				balances = self.balances(doc.name)
				self.assertEqual(sum(balances.values()), 0)
				self.assertEqual(balances["외상매입금"], -(doc.net_total + doc.total_taxes_and_charges))
				self.assertNotIn("단수 조정", balances)
				if upd:
					self.assertNotIn("부가세대급금", balances)
					value = sum(frappe.get_all("Stock Ledger Entry", {"voucher_no": doc.name}, pluck="stock_value_difference"))
					self.assertEqual(balances["상품"], value)

	def test_nondeductible_checkbox_alone_values_stock(self):
		doc = self.purchase([("VAT-EXP", 100000, "기업업무추진비")], submit=False)
		self.assertEqual(doc.taxes[0].category, "Total")  # ERPNext가 바꾼 상태에서 재고 품목을 추가합니다.
		doc.append("items", {"item_code": "VAT-STOCK", "qty": 1, "rate": 200000, "warehouse": self.warehouse})
		doc.update_stock = 1
		doc.save()
		doc.submit()
		self.assertEqual(self.balances(doc.name), {"기업업무추진비": 110000, "상품": 220000, "외상매입금": -330000})

	def test_foreign_currency_purchase_can_be_submitted(self):
		usd = frappe.get_doc(doctype="Account", company=self.company, account_name="외상매입금(USD)", account_type="Payable", account_currency="USD", parent_account=frappe.db.get_value("Account", self.account("외상매입금"), "parent_account")).insert().name
		supplier = frappe.get_doc(doctype="Supplier", supplier_name="해외 공급업체", default_currency="USD", accounts=[{"company": self.company, "account": usd}]).insert().name
		for rate in (33.33, 77.77, 123.45, 9.99):
			doc = frappe.get_doc(
				doctype="Purchase Invoice", company=self.company, supplier=supplier, currency="USD", conversion_rate=1388.7, credit_to=usd,
				items=[{"item_code": "VAT-EXP", "qty": 3, "rate": rate, "expense_account": self.account("소모품비")} for _ in range(3)],
			)
			doc.insert()
			doc.submit()

	def test_receipt_and_invoice_must_agree(self):
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice

		receipt = frappe.get_doc(
			doctype="Purchase Receipt", company=self.company, supplier=self.supplier, currency="KRW",
			items=[{"item_code": "VAT-STOCK", "qty": 1, "rate": 200000, "warehouse": self.warehouse}],
		)
		receipt.insert()
		receipt.submit()
		doc = make_purchase_invoice(receipt.name)
		doc.taxes_and_charges = frappe.db.get_value("Purchase Taxes and Charges Template", {"company": self.company, "title": "불공제 매입 (10%)"})
		doc.append_taxes_from_master()
		with self.assertRaisesRegex(frappe.ValidationError, "불공제 여부가 다릅니다"):
			doc.insert()

	def test_summary_splits_mixed_invoice_and_uses_corrected_number(self):
		date = "2026-02-20"
		exempt = frappe.db.get_value("Item Tax Template", {"company": self.company, "title": "면세 품목"})
		supplier = frappe.get_doc(doctype="Supplier", supplier_name="번호 없는 업체").insert()
		doc = frappe.get_doc(
			doctype="Purchase Invoice", company=self.company, supplier=supplier.name, currency="KRW", bill_date=date, posting_date=date, set_posting_time=1,
			kr_tax_document=PAPER, items=[
				{"item_code": "VAT-EXP", "qty": 1, "rate": 100000, "expense_account": self.account("소모품비")},
				{"item_code": "VAT-EXP", "qty": 1, "rate": 70000, "expense_account": self.account("소모품비"), "item_tax_template": exempt},
			],
		)
		doc.taxes_and_charges = frappe.db.get_value("Purchase Taxes and Charges Template", {"company": self.company, "title": "과세 매입 (10%)"})
		doc.append_taxes_from_master()
		doc.insert()
		doc.submit()
		self.assertIn("번호가 없거나 틀린 청구서가 1건", self.report("매입", date)[1])
		supplier.reload()
		supplier.tax_id = "1248100998"
		supplier.save()
		frappe.clear_document_cache("Supplier", supplier.name)
		rows, message, _ = self.report("매입", date)
		self.assertEqual(rows["합계"], (1, 1, 100000, 10000))
		self.assertNotIn("번호가 없거나", message)
		self.assertEqual(self.report("매입", date, "계산서 (면세)")[0]["합계"], (1, 1, 70000, 0))

	def test_summary_splits_zero_rated_and_exempt(self):
		date = "2026-02-21"
		exempt = frappe.db.get_value("Item Tax Template", {"company": self.company, "title": "면세 품목"})
		doc = frappe.get_doc(
			doctype="Sales Invoice", company=self.company, customer=self.customer, currency="KRW", posting_date=date, set_posting_time=1, due_date=today(),
			kr_tax_document=PAPER, items=[{"item_code": "VAT-EXP", "qty": 1, "rate": 1000}, {"item_code": "VAT-EXP", "qty": 1, "rate": 5000, "item_tax_template": exempt}],
		)
		doc.taxes_and_charges = frappe.db.get_value("Sales Taxes and Charges Template", {"company": self.company, "title": "영세율 매출 (0%)"})
		doc.append_taxes_from_master()
		doc.insert()
		doc.submit()
		self.assertEqual(self.report("매출", date)[0]["합계"], (1, 1, 1000, 0))
		self.assertEqual(self.report("매출", date, "계산서 (면세)")[0]["합계"], (1, 1, 5000, 0))

	def test_nondeductible_asset(self):
		frappe.get_doc(
			doctype="Asset Category", asset_category_name="시험 차량",
			accounts=[{
				"company_name": self.company, "fixed_asset_account": self.account("차량운반구"),
				"accumulated_depreciation_account": frappe.db.get_value("Account", {"company": self.company, "account_type": "Accumulated Depreciation"}),
				"depreciation_expense_account": frappe.db.get_value("Account", {"company": self.company, "account_type": "Depreciation"}),
			}],
		).insert()
		frappe.get_doc(
			doctype="Item", item_code="VAT-CAR", item_name="VAT-CAR", item_group=frappe.db.get_value("Item Group", {"is_group": 0}),
			stock_uom="Nos", is_stock_item=0, is_fixed_asset=1, asset_category="시험 차량",
		).insert()
		doc = self.purchase([("VAT-CAR", 20000000, None), ("VAT-EXP", 100000, "차량유지비")])
		self.assertEqual(self.balances(doc.name), {"차량운반구": 22000000, "차량유지비": 110000, "외상매입금": -22110000})

	def test_nondeductible_receipt_then_invoice(self):
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice

		receipt = frappe.get_doc(
			doctype="Purchase Receipt", company=self.company, supplier=self.supplier, currency="KRW",
			items=[{"item_code": "VAT-STOCK", "qty": 1, "rate": 200000, "warehouse": self.warehouse}],
		)
		receipt.taxes_and_charges = frappe.db.get_value("Purchase Taxes and Charges Template", {"company": self.company, "title": "불공제 매입 (10%)"})
		receipt.append_taxes_from_master()
		receipt.insert()
		receipt.submit()
		doc = make_purchase_invoice(receipt.name)
		doc.insert()
		doc.submit()
		total = self.balances(receipt.name)
		for account, amount in self.balances(doc.name).items():
			total[account] = total.get(account, 0) + amount
		self.assertEqual({k: v for k, v in total.items() if v}, {"상품": 220000, "외상매입금": -220000})

	def test_nondeductible_return_reverses_cost(self):
		doc = self.purchase([("VAT-EXP", 100000, "기업업무추진비")])
		from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

		back = make_debit_note(doc.name)
		back.insert()
		back.submit()
		self.assertEqual(self.balances(back.name), {"기업업무추진비": -110000, "외상매입금": 110000})

	def test_deductible_vat_is_unchanged(self):
		doc = self.purchase([("VAT-EXP", 100000, "소모품비")], "과세 매입 (10%)")
		self.assertEqual(self.balances(doc.name), {"소모품비": 100000, "부가세대급금": 10000, "외상매입금": -110000})

	def report(self, side, date, tax_type="세금계산서 (과세·영세율)"):
		_, data, message, _, summary = execute({"company": self.company, "side": side, "from_date": date, "to_date": date, "tax_type": tax_type})
		return {r["label"]: (r.get("parties"), r["count"], r["supply"], r["tax"]) for r in data}, message, summary

	def test_purchase_summary(self):
		date = "2026-03-15"
		common = {"bill_date": date, "posting_date": date, "set_posting_time": 1}
		self.purchase([("VAT-EXP", 100000, "소모품비")], "과세 매입 (10%)", kr_tax_document=ELECTRONIC, bill_no="A1", **common)
		self.purchase([("VAT-EXP", 30000, "기업업무추진비")], kr_tax_document=PAPER, bill_no="A2", **common)
		self.purchase([("VAT-EXP", 20000, "소모품비")], "과세 매입 (10%)", bill_no="A3", **common)
		self.purchase([("VAT-EXP", 9000, "소모품비")], "과세 매입 (10%)", kr_tax_document="신용카드", bill_no="A4", **common)
		self.purchase([("VAT-EXP", 7000, "도서인쇄비")], "면세 매입", kr_tax_document=ELECTRONIC, bill_no="A5", **common)
		rows, message, summary = self.report("매입", date)
		self.assertEqual(rows[f"{ELECTRONIC} 소계"], (1, 1, 100000, 10000))
		self.assertEqual(rows[f"{PAPER} 소계"], (1, 1, 30000, 3000))
		self.assertEqual(rows[f"{MISSING} 소계"], (1, 1, 20000, 2000))
		self.assertEqual(rows["합계"], (1, 3, 150000, 15000))
		self.assertEqual(summary[-1]["value"], 12000)
		self.assertIn("1건 있습니다", message)
		self.assertIn("1건은 세금계산서 합계표 대상이 아니라서", message)
		rows, _, _ = self.report("매입", date, "계산서 (면세)")
		self.assertEqual(rows["합계"], (1, 1, 7000, 0))

	def test_purchase_uses_supplier_document_date(self):
		self.purchase([("VAT-EXP", 5000, "소모품비")], "과세 매입 (10%)", bill_date="2026-05-31", posting_date="2026-06-02", set_posting_time=1, bill_no="B1")
		self.assertEqual(self.report("매입", "2026-05-31")[0]["합계"], (1, 1, 5000, 500))
		self.assertEqual(self.report("매입", "2026-06-02")[0], {})

	def test_sales_summary_separates_zero_rated_and_exempt(self):
		date = "2026-04-10"
		exempt = frappe.db.get_value("Item Tax Template", {"company": self.company, "title": "면세 품목"})
		for template, item_template in (("과세 매출 (10%)", None), ("영세율 매출 (0%)", None), ("면세 매출", None), ("과세 매출 (10%)", exempt)):
			doc = frappe.get_doc(
				doctype="Sales Invoice", company=self.company, customer=self.customer, currency="KRW", posting_date=date, set_posting_time=1,
				due_date=today(), kr_tax_document=ELECTRONIC, items=[{"item_code": "VAT-EXP", "qty": 1, "rate": 10000, "item_tax_template": item_template}],
			)
			doc.taxes_and_charges = frappe.db.get_value("Sales Taxes and Charges Template", {"company": self.company, "title": template})
			doc.append_taxes_from_master()
			doc.insert()
			doc.submit()
		self.assertEqual(self.report("매출", date)[0]["합계"], (1, 2, 20000, 1000))
		self.assertEqual(self.report("매출", date, "계산서 (면세)")[0]["합계"], (1, 2, 20000, 0))
