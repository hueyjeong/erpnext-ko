"""급여 앱(hrms)이 설치된 사이트에서 test_company 다음에 실행합니다."""

import unittest
from unittest import mock

import frappe
from frappe.utils import getdate

from erpnext_korea import payroll

COMPANY = "급여시험"


class TestWithholdingTax(unittest.TestCase):
	"""기대값은 소득세법 시행령 별표 2(2026. 2. 27. 개정)의 표와 계산 방법에서 가져왔습니다."""

	def tax(self, pay, *args, **kwargs):
		return payroll.income_tax(pay, "2026-12-25", *args, **kwargs)

	def test_table(self):
		self.assertEqual(self.tax(700_000), 0)
		self.assertEqual(self.tax(9_980_000), 1_503_990)
		self.assertEqual(self.tax(9_999_999, 11), 958_650)
		self.assertEqual(self.tax(10_000_000, 3), 1_200_840)
		self.assertEqual(self.tax(5_840_000), 470_380)
		self.assertEqual(self.tax(5_839_999, 2), payroll.income_tax(5_830_000, "2026-12-25", 2))

	def test_more_than_eleven_family_members(self):
		self.assertEqual(self.tax(10_000_000, 13), 960_840 - (990_840 - 960_840) * 2)

	def test_children(self):
		base = self.tax(5_000_000, 4)
		self.assertEqual([base - self.tax(5_000_000, 4, n) for n in (1, 2, 3)], [20_830, 45_830, 79_160])
		self.assertEqual(self.tax(2_000_000, 3, 1), 0)
		february = [payroll.income_tax(5_000_000, "2026-02-25", 4, n) for n in range(4)]  # 2026. 3. 1. 전 공제액
		self.assertEqual([february[0] - tax for tax in february[1:]], [12_500, 29_160, 54_160])

	def test_over_ten_million(self):
		self.assertEqual(self.tax(12_000_000), 1_507_400 + 25_000 + 686_000)
		self.assertEqual(self.tax(14_000_000), 1_507_400 + 1_397_000)  # 구간이 이어집니다.
		self.assertEqual(self.tax(20_000_000), 1_507_400 + 1_397_000 + 2_234_400)
		self.assertEqual(self.tax(50_000_000), 1_507_400 + 13_394_600 + 2_100_000)
		self.assertEqual(self.tax(100_000_000), 1_507_400 + 31_034_600 + 5_850_000)

	def test_percent(self):
		self.assertEqual((self.tax(9_980_000, percent=80), self.tax(9_980_000, percent=120)), (1_203_190, 1_804_780))


class TestInsurance(unittest.TestCase):
	def calc(self, pay, date="2026-12-31", company=None, **employee):
		company = frappe._dict(kr_employment_stability_rate=0.25, kr_accident_rate=0.8, **(company or {}))
		slip = frappe._dict(start_date=getdate(date).replace(day=1), end_date=date, company=COMPANY)
		employee = frappe._dict(date_of_birth="1990-01-01", date_of_joining="2020-01-01", **employee)
		patches = {"get_rate": payroll.get_rate(date), "monthly_taxable_pay": pay}
		with (
			mock.patch.multiple(payroll, **{name: mock.Mock(return_value=value) for name, value in patches.items()}),
			mock.patch.object(frappe, "get_cached_doc", return_value=company),
		):
			return payroll.insurance(slip, employee, pay)

	def test_three_million(self):
		"""월 300만원: 국민연금 4.75%, 건강보험 3.595%, 장기요양 건강보험료의 0.9448/7.19, 고용보험 0.9%"""
		expected = {"국민연금": (142_500, 142_500), "건강보험": (107_850, 107_850), "장기요양보험": (14_170, 14_170), "고용보험": (27_000, 34_500), "산재보험": (0, 24_000)}
		self.assertEqual(self.calc(3_000_000), expected)

	def test_limits_and_dates(self):
		self.assertEqual(self.calc(10_000_000, "2026-06-30")["국민연금"][0], 302_570)  # 상한 637만원
		self.assertEqual(self.calc(10_000_000, "2026-07-31")["국민연금"][0], 313_020)  # 상한 659만원
		self.assertEqual(self.calc(10_000_000, "2027-01-31")["국민연금"][0], 329_500)  # 5%
		self.assertEqual(self.calc(100_000)["국민연금"][0], 19_470)  # 하한 41만원
		self.assertEqual(self.calc(3_000_000, "2027-01-31")["장기요양보험"][0], 14_990)
		self.assertEqual(self.calc(200_000_000)["건강보험"][0], 4_591_740)

	def test_reported_income_and_exclusions(self):
		result = self.calc(3_000_000, kr_pension_base=2_500_999, kr_health_base=2_000_000, kr_no_employment=1, kr_no_accident=1)
		self.assertEqual(result, {"국민연금": (118_750, 118_750), "건강보험": (71_900, 71_900), "장기요양보험": (9_440, 9_440)})


def payroll_number(company):
	"""263번을 다른 계정이 쓰면 다음 빈 번호를 씁니다."""
	used = frappe.get_all("Account", {"company": company, "account_name": ("!=", "직원 미지급금")}, pluck="account_number")
	return next(str(n) for n in range(263, 400) if str(n) not in used)


class TestSalarySlip(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		if frappe.db.exists("Company", COMPANY):  # 다른 급여 시험이 먼저 만들었습니다.
			cls.company, cls.structure = frappe.get_doc("Company", COMPANY), frappe.get_doc("Salary Structure", "급여시험 월급")
			return
		cls.company = frappe.get_doc(
			doctype="Company", company_name=COMPANY, abbr="PR", country=payroll.KOREA, default_currency="KRW",
			create_chart_of_accounts_based_on="Standard Template", chart_of_accounts="한국 계정과목표",
		).insert()
		cls.company.reload()
		holidays = frappe.get_doc(doctype="Holiday List", holiday_list_name="급여시험 휴일", from_date="2026-01-01", to_date="2027-12-31").insert()
		cls.company.update({"default_holiday_list": holidays.name, "kr_accident_rate": 0.8})
		cls.company.save()
		frappe.get_doc(
			doctype="Holiday List Assignment", naming_series="HR-HLA-.YYYY.-", applicable_for="Company", assigned_to=COMPANY, holiday_list=holidays.name, from_date="2026-01-01"
		).insert().submit()
		if not frappe.db.exists("Fiscal Year", "2027"):
			frappe.get_doc(doctype="Fiscal Year", year="2027", year_start_date="2027-01-01", year_end_date="2027-12-31").insert()
		cls.structure = frappe.get_doc(
			doctype="Salary Structure", name="급여시험 월급", company=COMPANY, currency="KRW", payroll_frequency="Monthly",
			earnings=[{"salary_component": "기본급", "amount_based_on_formula": 1, "formula": "base"}, {"salary_component": "식대", "amount": 250000}],
		).insert()
		cls.structure.submit()

	def test_staff_accounts(self):
		name = lambda account: frappe.db.get_value("Account", account, "account_name")  # noqa: E731
		accounts = [self.company.get(f"default_{f}_account") for f in ("payroll_payable", "expense_claim_payable", "employee_advance")]
		self.assertEqual([name(a) for a in accounts], ["직원 미지급금", "직원 미지급금", "직원 가지급금"])
		claims = frappe.get_all("Expense Claim Account", {"company": COMPANY}, pluck="default_account")
		self.assertTrue(claims)
		self.assertIn("여비교통비", [name(a) for a in claims])
		self.assertFalse(frappe.db.exists("Account", {"company": COMPANY, "account_number": ("is", "not set"), "is_group": 0}))

	def employee(self, name, base=3_000_000, joined="2025-01-01", **values):
		doc = frappe.get_doc(
			doctype="Employee", first_name=name, company=COMPANY, gender="Male", date_of_birth="1990-01-01", date_of_joining=joined, status="Active", **values
		).insert()
		frappe.get_doc(
			doctype="Salary Structure Assignment", employee=doc.name, salary_structure=self.structure.name, company=COMPANY, currency="KRW",
			from_date=max(getdate(joined), getdate("2026-01-01")), base=base,
		).insert().submit()
		return doc.name

	def slip(self, employee, start="2026-12-01", end="2026-12-31", paid=None):
		doc = frappe.get_doc(
			doctype="Salary Slip", employee=employee, company=COMPANY, posting_date=paid or end, start_date=start, end_date=end, payroll_frequency="Monthly", currency="KRW"
		)
		doc.insert()
		return doc

	def amounts(self, slip, table="deductions"):
		return {r.salary_component: r.amount for r in slip.get(table)}

	def test_slip(self):
		slip = self.slip(self.employee("김급여", kr_family_count=2))
		# 식대 250,000원 가운데 200,000원까지 비과세이므로 과세 급여는 3,050,000원입니다.
		self.assertEqual((slip.gross_pay, payroll.taxable_pay(slip)), (3_250_000, (3_050_000, 0)))
		tax = payroll.income_tax(3_050_000, "2026-12-31", 2)
		expected = {"국민연금": 144_870, "건강보험": 109_640, "장기요양보험": 14_400, "고용보험": 27_450, "소득세": tax, "지방소득세": tax // 100 * 10}
		self.assertEqual(self.amounts(slip), expected)
		self.assertEqual(slip.net_pay, slip.gross_pay - sum(expected.values()))
		self.assertEqual(self.amounts(slip, "employer_contributions")["고용보험 (회사)"], 27_450 + 7_620)
		slip.save()  # 다시 저장해도 항목이 늘지 않습니다.
		self.assertEqual(self.amounts(slip), expected)
		self.assertEqual(len(slip.deductions), 6)

	def test_joined_in_the_middle_of_the_month(self):
		slip = self.slip(self.employee("이중도", 3_100_000, joined="2026-12-17"))
		self.assertEqual({r.salary_component: r.amount for r in slip.earnings}["기본급"], 1_500_000)
		# 과세 1,550,000원. 월 중간에 입사했으므로 국민연금과 건강보험은 다음 달부터 냅니다.
		self.assertEqual({k: v for k, v in self.amounts(slip).items() if "소득세" not in k}, {"고용보험": 13_950})

	def test_freelancer_and_none(self):
		freelancer = self.slip(self.employee("박외주", kr_income_type=payroll.FREELANCER))
		self.assertEqual(self.amounts(freelancer), {"소득세": 97_500, "지방소득세": 9_750})
		self.assertFalse(freelancer.employer_contributions)
		self.assertEqual([payroll.freelancer_rate("2027-01-01", c) for c in (None, "940903 학원강사", "940906 보험설계", "940905 봉사료수취자")], [2, 2, 3, 5])
		freelancer.delete()
		january = self.slip(freelancer.employee, paid="2027-01-10")
		self.assertEqual(self.amounts(january), {"소득세": 65_000, "지방소득세": 6_500})  # 12월에 일해도 1월에 지급하면 2%입니다.
		self.assertFalse(self.slip(self.employee("최제외", kr_income_type=payroll.NONE)).deductions)

	def add(self, employee, component, amount, date="2026-12-31", kind="Earning"):
		frappe.get_doc(
			doctype="Additional Salary", employee=employee, company=COMPANY, salary_component=component, type=kind, amount=amount, currency="KRW",
			payroll_date=date, overwrite_salary_structure_amount=0,
		).insert().submit()

	def bonus(self, employee, amount, date):
		self.add(employee, "상여금", amount, date)

	def test_insurance_adjustment_is_added(self):
		employee = self.employee("정정산")
		self.add(employee, "건강보험", 50_000, kind="Deduction")
		slip = self.slip(employee)
		self.assertEqual(sorted(r.amount for r in slip.deductions if r.salary_component == "건강보험"), [50_000, 109_640])
		self.assertEqual(self.amounts(slip)["장기요양보험"], 14_400)

	def test_manual_deductions(self):
		slip = self.slip(self.employee("표직접"))
		slip.kr_manual_deductions = 1
		slip.set("deductions", [{"salary_component": "소득세", "amount": 12_340}, {"salary_component": "건강보험", "amount": -5_000}])
		slip.save()
		slip.save()
		self.assertEqual(self.amounts(slip), {"소득세": 12_340, "건강보험": -5_000})
		self.assertEqual(slip.net_pay, slip.gross_pay - 7_340)

	def test_nontaxable_limit_applies_once_a_month(self):
		employee = self.employee("남식대")
		self.add(employee, "식대", 100_000)
		self.assertEqual(self.slip(employee).kr_taxable_pay, 3_150_000)

	def test_pension_age_and_midway_choice(self):
		senior = self.employee("고육십")
		frappe.db.set_value("Employee", senior, "date_of_birth", "1966-11-30")
		self.assertNotIn("국민연금", self.amounts(self.slip(senior)))
		frappe.db.set_value("Employee", senior, "date_of_birth", "1966-12-01")  # 60세가 된 달까지 냅니다.
		self.assertIn("국민연금", self.amounts(self.slip(self.renew(senior))))
		midway = self.slip(self.employee("도희망", joined="2026-12-17", kr_pension_from_join=1))
		self.assertEqual(self.amounts(midway)["국민연금"], 144_870)  # 일할 계산하지 않은 월급 기준
		hired_late = self.employee("명고령", joined="2026-01-01")
		frappe.db.set_value("Employee", hired_late, "date_of_birth", "1960-01-01")
		slip = self.slip(hired_late)
		self.assertNotIn("고용보험", self.amounts(slip))
		self.assertEqual(self.amounts(slip, "employer_contributions")["고용보험 (회사)"], 7_620)

	def renew(self, employee):
		for name in frappe.get_all("Salary Slip", {"employee": employee, "docstatus": 0}, pluck="name"):
			frappe.delete_doc("Salary Slip", name)
		return employee

	def test_unsupported_slips_are_rejected(self):
		employee = self.employee("변반월")
		with self.assertRaisesRegex(frappe.ValidationError, "월급을 기준"):
			self.slip(employee, "2026-12-01", "2026-12-15")
		frappe.db.set_single_value("System Settings", "country", "United States")
		try:
			with self.assertRaisesRegex(frappe.ValidationError, "국가가 대한민국이 아니어서"):
				self.slip(employee)
		finally:
			frappe.db.set_single_value("System Settings", "country", payroll.KOREA)

	def test_account_number_in_use(self):
		company = frappe.get_doc(
			doctype="Company", company_name="번호시험", abbr="NM", country=payroll.KOREA, default_currency="KRW",
			create_chart_of_accounts_based_on="Standard Template", chart_of_accounts="한국 계정과목표",
		).insert()
		self.assertTrue(company.default_payroll_payable_account and company.default_employee_advance_account)
		staff = frappe.db.get_value("Account", {"company": company.name, "account_name": "직원 미지급금"})
		frappe.db.set_value("Account", staff, {"account_name": "선수수익", "account_number": "263"})
		payroll.set_accounts(company.name)
		self.assertEqual(frappe.db.get_value("Account", {"company": company.name, "account_name": "직원 미지급금"}, "account_number"), payroll_number(company.name))

	def test_bonus_tax(self):
		"""소득세법 제136조: 월평균 급여의 간이세액 x 지급대상기간 월수 - 이미 뗀 세액"""
		employee = self.employee("윤상여")
		tax = lambda pay: payroll.income_tax(pay, "2026-12-31")  # noqa: E731
		for start, end in (("2026-01-01", "2026-01-31"), ("2026-02-01", "2026-02-28")):
			self.slip(employee, start, end).submit()
		self.bonus(employee, 3_000_000, "2026-03-31")
		march = self.slip(employee, "2026-03-01", "2026-03-31")
		self.assertEqual((march.kr_taxable_pay, march.kr_bonus_pay), (3_050_000, 3_000_000))
		self.assertEqual(self.amounts(march)["소득세"], tax(4_050_000) * 3 - tax(3_050_000) * 2)
		self.assertEqual(self.amounts(march)["고용보험"], 54_450)  # 고용보험은 상여를 합친 6,050,000원 기준
		self.assertEqual((self.amounts(march)["국민연금"], self.amounts(march)["건강보험"]), (144_870, 109_640))
		march.submit()
		self.slip(employee, "2026-04-01", "2026-04-30").submit()
		self.bonus(employee, 1_000_000, "2026-05-31")
		may = self.slip(employee, "2026-05-01", "2026-05-31")  # 직전 상여 다음 달인 4월부터 두 달
		self.assertEqual(self.amounts(may)["소득세"], tax(3_550_000) * 2 - tax(3_050_000))
		may.kr_bonus_months = 3  # 3월부터 석 달
		may.save()
		self.assertEqual(self.amounts(may)["소득세"], tax((3_050_000 * 3 + 1_000_000) / 3) * 3 - tax(3_050_000) * 2)

	def test_bonus_with_pay_before_this_system(self):
		employee = self.employee("서도입")
		self.bonus(employee, 10_000_000, "2026-12-31")
		slip = self.slip(employee)
		slip.update({"kr_prior_months": 11, "kr_prior_pay": 3_050_000 * 11, "kr_prior_tax": 700_000})
		slip.save()
		average = 3_050_000 + 10_000_000 / 12
		self.assertEqual(self.amounts(slip)["소득세"], payroll.income_tax(average, "2026-12-31") * 12 - 700_000)

	def test_bonus_period_follows_payment_year(self):
		employee = self.employee("우연도")
		self.slip(employee, "2026-11-21", "2026-12-20").submit()
		self.bonus(employee, 10_000_000, "2027-01-20")
		slip = self.slip(employee, "2026-12-21", "2027-01-20")
		self.assertEqual(self.amounts(slip)["소득세"], payroll.income_tax(13_050_000, "2027-01-20"))

	def test_overtime(self):
		employee = self.employee("임연장")
		make = lambda **v: frappe.get_doc({"doctype": "Korea Overtime", "employee": employee, "payroll_date": "2026-12-31", **v})  # noqa: E731
		doc = make(overtime_hours=10, night_hours=4, holiday_hours=8, holiday_over_hours=2).insert()
		# 통상임금 = 기본급 3,000,000 + 식대 250,000, 209시간
		self.assertEqual(doc.hourly_wage, 15_551)
		self.assertEqual((doc.overtime_amount, doc.night_amount, doc.holiday_amount), (233_265, 31_102, 186_612 + 62_204))
		richer = self.employee("오두배", 6_250_000)
		doc.employee = richer
		doc.save()
		self.assertEqual(doc.hourly_wage, 31_101)  # 직원을 바꾸면 통상시급을 다시 계산합니다.
		doc.employee = employee
		doc.save()
		doc.submit()
		slip = self.slip(employee)
		earnings = self.amounts(slip, "earnings")
		self.assertEqual([earnings[n] for n in ("연장근로수당", "야간근로수당", "휴일근로수당")], [233_265, 31_102, 248_816])
		self.assertIn("연장근로 10시간 × 15,551원 × 1.5 = 233,265원", slip.kr_overtime_note)
		self.assertEqual(slip.kr_taxable_pay, 3_050_000 + doc.total_amount)
		more = make(overtime_hours=5).insert()
		more.submit()
		slip.save()
		self.assertIn("연장근로 5시간", slip.kr_overtime_note)
		slip.delete()
		more.cancel()
		doc.cancel()
		self.assertNotIn("연장근로수당", self.amounts(self.slip(employee), "earnings"))
		frappe.db.set_value("Company", COMPANY, "kr_under_five", 1)
		frappe.clear_document_cache("Company", COMPANY)
		self.assertEqual(make(overtime_hours=10, night_hours=4).insert().total_amount, 155_510)
		frappe.db.set_value("Company", COMPANY, "kr_under_five", 0)
		frappe.clear_document_cache("Company", COMPANY)

	def test_payslip_print(self):
		slip = self.slip(self.employee("조인쇄", 3_100_000, joined="2026-12-17"))
		slip.db_set("kr_calculation_note", "연장근로 10시간 × 14,354원 × 1.5")
		self.assertEqual(frappe.get_meta("Salary Slip").default_print_format, payroll.PAYSLIP)
		html = frappe.get_print("Salary Slip", slip.name, payroll.PAYSLIP)
		for text in ("2026년 12월 임금명세서", "조인쇄", "1990-01-01", "3,100,000원 × 15일 ÷ 31일", "연장근로 10시간", "고용보험", f"{slip.net_pay:,.0f}"):
			self.assertIn(text, html)

	def payroll_entry(self, employee, start, end):
		entry = frappe.get_doc(
			doctype="Payroll Entry", company=COMPANY, payroll_frequency="Monthly", posting_date=end, start_date=start, end_date=end,
			currency="KRW", exchange_rate=1, salary_slip_based_on_timesheet=0, payroll_payable_account=self.company.default_payroll_payable_account, cost_center=self.company.cost_center,
			payment_account=self.company.default_bank_account,
		)
		entry.fill_employee_details()
		entry.employees = [r for r in entry.employees if r.employee == employee]
		entry.insert()
		entry.submit()
		entry.reload()
		if not entry.salary_slips_created:
			entry.create_salary_slips()
		entry.submit_salary_slips()
		return entry

	def test_payroll_entry_books_accounts(self):
		employee = self.employee("한전표", branch=None, department=None, designation=None, grade=None)
		from hrms.payroll.doctype.payroll_entry.payroll_entry import get_end_date  # noqa: F401 급여 앱이 있는지 함께 확인합니다.

		entry = self.payroll_entry(employee, "2027-01-01", "2027-01-31")
		slip = frappe.get_doc("Salary Slip", {"payroll_entry": entry.name})
		self.assertEqual(slip.docstatus, 1)
		rows = frappe.get_all("GL Entry", {"company": COMPANY, "posting_date": "2027-01-31", "is_cancelled": 0}, ["account", "debit", "credit"])
		self.assertEqual(sum(r.debit for r in rows), sum(r.credit for r in rows))
		withheld = sum(r.credit - r.debit for r in rows if "예수금" in r.account)
		self.assertEqual(withheld, slip.total_deduction)
		employer = sum(r.amount for r in slip.employer_contributions)
		expense = sum(r.debit for r in rows if any(n in r.account for n in ("세금과공과", "보험료")))
		self.assertTrue(0 < expense < employer)

	def test_corrected_slip_rebooks_accounts(self):
		"""급여 전표를 만든 뒤 급여명세서를 고치면 장부도 새 금액으로 바뀝니다."""
		employee, end = self.employee("도정정"), "2027-02-28"
		overtime = frappe.get_doc(doctype="Korea Overtime", employee=employee, payroll_date=end, overtime_hours=10).insert()
		overtime.submit()
		entry = self.payroll_entry(employee, "2027-02-01", end)

		def balance(name):
			accounts = frappe.get_all("Account", {"company": COMPANY, "account_name": name}, pluck="name")
			rows = frappe.get_all("GL Entry", {"account": ("in", accounts), "posting_date": end, "is_cancelled": 0}, ["debit", "credit"])
			return sum(r.credit - r.debit for r in rows)

		def check(slip):
			employer = sum(r.amount for r in slip.employer_contributions) if slip else 0
			expected = (slip.net_pay, slip.total_deduction, employer) if slip else (0, 0, 0)
			self.assertEqual(tuple(balance(n) for n in ("직원 미지급금", "예수금", "미지급비용")), expected)

		slip = frappe.get_doc("Salary Slip", {"payroll_entry": entry.name})
		check(slip)
		slip.cancel()
		check(None)
		overtime.cancel()
		frappe.copy_doc(overtime).update({"overtime_hours": 12, "amended_from": overtime.name}).insert().submit()
		amended = frappe.copy_doc(slip)
		amended.amended_from = slip.name
		amended.insert()  # 취소한 연장근로수당 행이 남아 있어도 저장됩니다.
		self.assertEqual(self.amounts(amended, "earnings")["연장근로수당"], round(slip.earnings[-1].amount * 1.2))
		self.assertFalse(amended.journal_entry)
		amended.submit()
		check(amended)
		self.assertGreater(amended.net_pay, slip.net_pay)
		entry.reload()
		entry.cancel()
		check(None)
		self.assertFalse(frappe.db.exists("Salary Slip", {"payroll_entry": entry.name}))

	def test_correction_after_payment_is_settled_with_the_employee(self):
		employee, end = self.employee("현지급"), "2027-03-31"
		overtime = frappe.get_doc(doctype="Korea Overtime", employee=employee, payroll_date=end, overtime_hours=10).insert()
		overtime.submit()
		entry = self.payroll_entry(employee, "2027-03-01", end)
		bank = entry.make_bank_entry()
		bank.update({"cheque_no": "1", "cheque_date": end})
		bank.submit()
		slip = frappe.get_doc("Salary Slip", {"payroll_entry": entry.name})
		slip.cancel()
		overtime.cancel()
		amended = frappe.copy_doc(slip)
		amended.amended_from = slip.name
		amended.insert()
		frappe.clear_messages()
		amended.submit()
		returned = slip.net_pay - amended.net_pay
		self.assertIn(f"{returned:,.0f}원을 돌려받고", str(frappe.local.message_log))
		rows = frappe.get_all("GL Entry", {"account": entry.payroll_payable_account, "posting_date": end, "is_cancelled": 0}, ["party", "debit", "credit"])
		balance = lambda party: sum(r.debit - r.credit for r in rows if (r.party or None) == party)  # noqa: E731
		self.assertEqual((balance(employee), balance(None)), (returned, 0))
		entry.reload()
		entry.cancel()

	def test_no_tax_component_notice(self):
		frappe.clear_messages()
		self.slip(self.employee("무안내"))
		self.assertNotIn("세금 항목", str(frappe.local.message_log))
