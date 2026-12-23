"""기대값은 국세청 '2026년 연말정산 신고안내'의 종합사례와 '주요 공제 항목별 계산사례'(2026. 12.)에서 가져왔습니다."""

import unittest

import frappe

from erpnext_korea import year_end
from erpnext_korea.tests import test_payroll as base

M = 10_000


def person(relation="본인", birth="1980-01-01", **values):
	return frappe._dict(relation=relation, birth_date=birth, **values)


def data(gross=0, people=(), **values):
	return frappe._dict(year=2026, gross=gross, people=[person(), *people], **values)


class TestYearEndRules(unittest.TestCase):
	def test_comprehensive_example(self):
		"""종합사례: 총급여 6,780만원, 자녀 3명, 결정세액 12,282원"""
		people = [
			person("배우자", "1983-07-01", income_exceeded=1, medical=4_500_000, medical_infertility=500_000),
			person("자녀", "2007-05-01", education_type="취학 전 아동, 초·중·고등학생", education=850_000),
			person("자녀", "2020-12-24", medical=1_300_000, education_type="취학 전 아동, 초·중·고등학생", education=1_200_000),
			person("자녀", "2026-11-25", birth_order="셋째 이상"),
		]
		d = data(
			67_800_000, people, pension=2_500_000, health_insurance=1_700_000, mortgage_interest=1_000_000, mortgage_limit="20000000",
			card_credit=30_000_000, card_debit=7_000_000, card_culture=1_000_000, card_market=3_000_000, card_transit=2_000_000, growth_fund=20_000_000,
			insurance=3_000_000, donation_political=100_000, donation_hometown=200_000, donation_hometown_disaster=50_000, donation_special=250_000,
		)  # fmt: skip
		d.people[0].medical = 500_000
		result = year_end.settle(d)
		expected = {
			"earned_income": 54_660_000, "personal_deduction": 6_000_000, "pension_deduction": 2_500_000, "other_deduction": 17_000_000,
			"tax_base": 29_160_000, "calculated_tax": 3_114_000, "earned_credit": 660_000, "child_credit": 950_000, "insurance_credit": 120_000,
			"medical_credit": 789_900, "education_credit": 307_500, "donation_credit": 274_318, "standard_credit": 0, "final_tax": 12_282,
		}  # fmt: skip
		self.assertEqual({k: result[k] for k in expected}, expected)

	def test_cards(self):
		used = {"card_credit": 3000 * M, "card_debit": 700 * M, "card_culture": 100 * M, "card_market": 300 * M, "card_transit": 200 * M}
		self.assertEqual([year_end.card_deduction(data(**used), 6800 * M, n) for n in (0, 1, 2, 3)], [530 * M, 580 * M, 630 * M, 630 * M])
		used = {"card_credit": 2900 * M, "card_debit": 2000 * M, "card_culture": 300 * M, "card_market": 400 * M, "card_transit": 200 * M}
		self.assertEqual(year_end.card_deduction(data(**used), 9000 * M, 1), 475 * M)
		used = {"card_credit": 3000 * M, "card_culture_credit": 300 * M}  # 7,000만원 초과자의 문화비는 결제수단의 공제율을 따릅니다.
		self.assertEqual(year_end.card_deduction(data(**used), 9000 * M, 0), 1_575_000)
		# 신용카드만으로 최저 사용금액(1,000만원)을 채우지 못하면 나머지는 체크카드에서 뺍니다.
		self.assertEqual(year_end.card_deduction(data(card_credit=600 * M, card_debit=600 * M), 4000 * M, 0), 60 * M)
		self.assertEqual(year_end.card_deduction(data(card_credit=1000 * M), 4000 * M, 0), 0)

	def test_dependents(self):
		family = [person("배우자", "1980-01-01"), *(person("자녀", f"{y}-05-05") for y in (2006, 2010, 2012)), *(person("직계존속", "1966-12-31") for _ in "12")]
		self.assertEqual(sum(year_end.is_dependent(p, 2026) for p in data(people=family).people), 7)
		self.assertTrue(year_end.is_dependent(person("직계존속", "1970-01-01", disabled=1), 2026))
		for p in (person("직계존속", "1967-01-01"), person("자녀", "2005-12-31"), person("자녀", "2008-01-01", income_exceeded=1), person("형제자매", "1990-01-01")):
			self.assertFalse(year_end.is_dependent(p, 2026))
		father = person("직계존속", "1970-01-01", disabled=1)
		self.assertEqual(year_end.personal_deductions(data(), [father]), 350 * M)
		self.assertEqual(year_end.personal_deductions(data(single_parent=1, woman_deduction=1), [person()]), 250 * M)

	def test_child_credit(self):
		def credit(*births, year=2026, **last):
			kids = [person("자녀", f"{y}-06-01") for y in births]
			if last:
				kids[-1].update(last)
			d = data(people=kids)
			d.year = year
			return year_end.child_credit(d, [p for p in d.people if year_end.is_dependent(p, year)])

		self.assertEqual(credit(2004, 2016, 2023), 25 * M)
		self.assertEqual(credit(2017, 2014, 2013, 2008), 95 * M)
		self.assertEqual(credit(2021, 2026, birth_order="둘째"), 50 * M)
		self.assertEqual([credit(2017, year=y) for y in (2027, 2029, 2030)], [0, 0, 25 * M])

	def test_pension(self):
		for saved, retirement, low, high in ((0, 700, 105, 84), (200, 500, 105, 84), (700, 0, 90, 72), (600, 350, 135, 108)):
			d = data(pension_savings=saved * M, retirement_pension=retirement * M)
			self.assertEqual((year_end.pension_credit(d, 5500 * M), year_end.pension_credit(d, 5501 * M)), (low * M, high * M))
		self.assertEqual(year_end.pension_credit(data(isa_transfer=3000 * M), 5000 * M), 135 * M)  # 600만원 + 전환금의 10%(300만원)

	def test_insurance(self):
		self.assertEqual(year_end.insurance_credit(data(insurance=120 * M, insurance_disabled=200 * M)), 27 * M)

	def test_medical(self):
		credit = lambda gross, own=0, **spouse: year_end.medical_credit(  # noqa: E731
			frappe._dict(year=2026, people=[person(medical=own), person("배우자", "1985-01-01", **spouse)]), gross * M
		)
		self.assertEqual(credit(6000, medical=110 * M, medical_premature=200 * M), 26 * M)
		self.assertEqual(credit(4000, 1000 * M, medical=100 * M), 147 * M)
		self.assertEqual(credit(4000, 900 * M), 117 * M)
		self.assertEqual(credit(5000, medical=200 * M), 75_000)
		self.assertEqual(credit(6000, medical=550 * M, medical_infertility=400 * M), 1_755_000)
		self.assertEqual(credit(8000, medical=500 * M), 390_000)

	def test_education(self):
		school, college = "취학 전 아동, 초·중·고등학생", "대학생"
		people = [
			person("자녀", "2021-01-01", education_type=school, education=150 * M), person("자녀", "2012-01-01", education_type=school, education=300 * M),
			person("형제자매", "2004-01-01", income_exceeded=1, education_type=college, education=900 * M),
			person("형제자매", "2001-01-01", education_type=college, education=750 * M), person("직계존속", "1950-01-01", education_type=college, education=100 * M),
		]  # fmt: skip
		d = data(people=people)
		d.people[0].education = 800 * M
		self.assertEqual(year_end.education_credit(d), 435 * M)

	def test_limits(self):
		d = data(10000 * M, growth_fund=7000 * M, mortgage_interest=2000 * M, mortgage_limit="20000000", other_capped_deduction=500 * M)
		self.assertEqual(year_end.settle(d)["other_deduction"], 2500 * M)
		d.other_income_deduction = 100 * M  # 종합한도에 넣지 않는 공제
		self.assertEqual(year_end.settle(d)["other_deduction"], 2600 * M)
		stock = lambda **v: year_end.settle(data(5000 * M, employee_stock=1500 * M, **v))["other_deduction"]  # noqa: E731
		self.assertEqual((stock(), stock(venture_stock=1)), (400 * M, 1500 * M))
		self.assertEqual([year_end.personal_deductions(data(woman_deduction=1), [person()], i * M) for i in (3000, 3001)], [200 * M, 150 * M])

	def test_family_claimed_by_others(self):
		child = person("자녀", "2012-01-01", no_deduction=1, medical=500 * M, education_type="취학 전 아동, 초·중·고등학생", education=300 * M)
		d = data(people=[child])
		self.assertEqual((year_end.medical_credit(d, 5000 * M), year_end.education_credit(d)), (0, 0))

	def test_credits_stop_at_the_tax(self):
		d = data(3000 * M, insurance=100 * M, donation_general=500 * M, pension_savings=600 * M)
		d.people[0].medical = 1000 * M
		result = year_end.settle(d)
		credits = sum(v for k, v in result.items() if k.endswith("_credit") or k == "sme_reduction")
		self.assertEqual((result["final_tax"], credits), (0, result["calculated_tax"]))
		self.assertEqual(result["pension_credit"], 0)  # 가장 나중에 공제합니다.

	def test_donations(self):
		self.assertEqual(year_end.donation_credits(data(donation_hometown=20 * M, donation_hometown_disaster=5 * M), 5000 * M), (145_909, 0))
		self.assertEqual(year_end.donation_credits(data(donation_special=400 * M, donation_general=900 * M), 10000 * M), (0, 240 * M))
		self.assertEqual(year_end.donation_credits(data(donation_general=900 * M), 2875 * M), (0, 1_293_750))
		# 종교단체 기부금은 소득금액의 10%와 (20%와 그 밖의 일반기부금 가운데 적은 금액)의 합계까지 공제합니다.
		self.assertEqual(year_end.donation_credits(data(donation_general=100 * M, donation_religious=500 * M), 2000 * M), (0, 45 * M))

	def test_rent(self):
		self.assertEqual([year_end.rent_credit(data(monthly_rent=r * M), g * M) for r, g in ((700, 9000), (800, 7000), (1100, 7000), (600, 5000))], [0, 120 * M, 150 * M, 102 * M])

	def test_earned_income_steps(self):
		cases = {400: 280, 500: 350, 1500: 750, 4500: 1200, 10000: 1475, 40000: 2000}
		self.assertEqual({g: year_end.earned_income_deduction(g * M) / M for g in cases}, cases)
		self.assertEqual([year_end.earned_income_credit(500 * M, g * M) for g in (3300, 7000, 12000, 20000)], [74 * M, 66 * M, 50 * M, 20 * M])

	def test_standard_credit_and_sme(self):
		plain = year_end.settle(data(4000 * M, pension=190 * M, health_insurance=160 * M, employment_insurance=36 * M))
		self.assertEqual((plain["standard_credit"], plain["other_deduction"]), (0, 196 * M))  # 보험료 공제가 더 유리합니다.
		bare = year_end.settle(data(4000 * M))
		self.assertEqual(bare["standard_credit"], 13 * M)
		half = year_end.settle(data(4000 * M, sme_rate="70", sme_pay=2000 * M))
		self.assertEqual(half["sme_reduction"], year_end.won(half["calculated_tax"] * 0.35))
		self.assertEqual(half["earned_credit"], year_end.won(bare["earned_credit"] * 0.65) if bare["earned_credit"] < 74 * M else year_end.won(74 * M * (1 - half["sme_reduction"] / half["calculated_tax"])))


class TestYearEndSettlement(unittest.TestCase):
	setUpClass = classmethod(base.TestSalarySlip.setUpClass.__func__)
	employee, slip, add, bonus, amounts = (getattr(base.TestSalarySlip, n) for n in ("employee", "slip", "add", "bonus", "amounts"))

	def settle(self, employee, **values):
		return frappe.get_doc({"doctype": "Korea Year End Settlement", "employee": employee, "year": 2026, "payroll_date": "2027-02-28", **values}).insert()

	def test_refund_reaches_the_payslip(self):
		from erpnext_korea.erpnext_korea.report.korea_withholding_summary.korea_withholding_summary import execute

		employee = self.employee("장정산")
		slips = [self.slip(employee, "2026-11-01", "2026-11-30"), self.slip(employee)]
		for slip in slips:
			slip.submit()
		paid = sum(self.amounts(s)["소득세"] for s in slips)
		previous = {"kind": "종전 근무지", "workplace": "이전상사", "gross": 30_000_000, "pension": 1_400_000, "income_tax": 900_000, "local_tax": 90_000}
		doc = self.settle(employee, incomes=[previous], people=[{"relation": "자녀", "birth_date": "2015-01-01"}])
		self.assertEqual((doc.slip_months, doc.own_gross, doc.gross, doc.paid_tax), (2, 6_100_000, 36_100_000, paid + 900_000))
		self.assertEqual((doc.own_nontaxable, doc.pension_deduction, len(doc.people)), (400_000, 1_400_000 + 144_870 * 2, 2))
		self.assertEqual(doc.due_tax, doc.final_tax - doc.paid_tax)
		self.assertLess(doc.due_tax, 0)
		doc.submit()
		february = self.slip(employee, "2027-02-01", "2027-02-28")
		refund = -doc.due_tax - doc.due_local_tax
		self.assertEqual(self.amounts(february, "earnings")["연말정산 소득세 환급"], -doc.due_tax)
		self.assertEqual((february.kr_taxable_pay, february.gross_pay), (3_050_000, 3_250_000 + refund))  # 환급금은 과세 급여가 아닙니다.
		february.submit()
		rows = {r["code"]: r for r in execute({"company": base.COMPANY, "month": "2027-02"})[1]}
		self.assertEqual((rows["A01"]["paid"], rows["A04"]["paid"], rows["A04"]["tax"]), (3_250_000, 36_500_000, doc.due_tax))
		self.assertEqual((rows["A99"]["tax"], rows["⑮"]["tax"]), (0, -doc.due_tax - rows["A01"]["tax"]))
		with self.assertRaisesRegex(frappe.ValidationError, "이미 확정"):
			self.settle(employee, payroll_date="2027-03-31")

	def test_resettlement(self):
		employee = self.employee("여재산")
		self.slip(employee).submit()
		income = {"kind": "이 회사 (급여명세서 없음)", "gross": 40_000_000}
		first = self.settle(employee, incomes=[income])
		first.submit()
		self.slip(employee, "2027-02-01", "2027-02-28").submit()
		values = {"payroll_date": "2027-03-31", "incomes": [{**income, "gross": 45_000_000}]}
		with self.assertRaisesRegex(frappe.ValidationError, "재정산할 문서"):
			self.settle(employee, **values)
		second = self.settle(employee, amends=first.name, **values)
		self.assertEqual((second.paid_tax, second.due_tax), (first.final_tax, second.final_tax - first.final_tax))
		self.assertGreater(second.due_tax, 0)

	def test_leaver_includes_the_last_slip(self):
		from erpnext_korea.erpnext_korea.report.korea_withholding_summary.korea_withholding_summary import collect

		employee = self.employee("왕퇴사", joined="2026-01-01")
		self.slip(employee, "2026-05-01", "2026-05-31").submit()
		values = {"settlement_type": "중도 퇴사", "payroll_date": "2026-06-30"}
		with self.assertRaisesRegex(frappe.ValidationError, "마지막 급여명세서를 먼저 저장"):
			self.settle(employee, **values)
		last = self.slip(employee, "2026-06-01", "2026-06-30")
		with self.assertRaisesRegex(frappe.ValidationError, "확정하지 않은 것이 있습니다"):
			self.settle(employee)
		frappe.db.set_value("Employee", employee, "relieving_date", "2026-06-18")
		with self.assertRaisesRegex(frappe.ValidationError, "퇴사일"):
			self.settle(employee, **values)
		frappe.db.set_value("Employee", employee, "relieving_date", None)
		doc = self.settle(employee, **values)
		self.assertEqual((doc.slip_months, doc.own_gross), (2, 6_100_000))
		self.assertEqual(doc.paid_tax, self.amounts(last)["소득세"] * 2)
		doc.submit()
		self.bonus(employee, 1_000_000, "2026-06-30")
		last.reload()
		with self.assertRaisesRegex(frappe.ValidationError, "급여가 바뀌었습니다"):
			last.submit()
		added = frappe.get_doc("Additional Salary", {"employee": employee, "salary_component": "상여금"})
		added.cancel()
		last.reload()
		last.submit()
		self.assertEqual(self.amounts(last, "earnings")["연말정산 소득세 환급"], -doc.due_tax)
		self.assertEqual(collect(base.COMPANY, "2026-06")["2026-06"]["A02"].paid, 6_500_000)

	def test_self_row_follows_the_employee(self):
		old = self.employee("조이전")
		frappe.db.set_value("Employee", old, "date_of_birth", "1950-01-01")
		new = self.employee("공바꿈")
		for employee in (old, new):
			self.slip(employee).submit()
		doc = self.settle(old)
		self.assertEqual(doc.personal_deduction, 2_500_000)
		doc.employee = new
		doc.save()
		self.assertEqual((doc.personal_deduction, len(doc.people)), (1_500_000, 1))

	def test_extra_tax_and_cancel(self):
		employee = self.employee("노추가", kr_family_count=11)
		self.slip(employee).submit()
		doc = self.settle(employee, incomes=[{"kind": "이 회사 (급여명세서 없음)", "gross": 60_000_000}])
		self.assertGreater(doc.due_tax, 0)
		doc.submit()
		salaries = frappe.get_all("Additional Salary", {"ref_docname": doc.name, "docstatus": 1}, ["salary_component", "amount"])
		self.assertEqual({s.salary_component: s.amount for s in salaries}, {"연말정산 소득세": doc.due_tax, "연말정산 지방소득세": doc.due_local_tax})
		doc.cancel()
		self.assertFalse(frappe.db.exists("Additional Salary", {"ref_docname": doc.name, "docstatus": 1}))

	def test_rejections(self):
		with self.assertRaisesRegex(frappe.ValidationError, "확정한 급여명세서가 없습니다"):
			self.settle(self.employee("문없음"))
		with self.assertRaisesRegex(frappe.ValidationError, "근로소득인 직원"):
			self.settle(self.employee("민외주", kr_income_type=base.payroll.FREELANCER))
