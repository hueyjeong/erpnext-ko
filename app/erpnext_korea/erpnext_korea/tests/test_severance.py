"""급여 앱(hrms)이 설치된 사이트에서 test_payroll과 함께 실행합니다."""

import unittest

import frappe

from erpnext_korea import severance
from erpnext_korea.tests import test_payroll as base


class TestRetirementTax(unittest.TestCase):
	def test_nts_example(self):
		"""국세청 누리집의 계산 사례: 2004. 1. 1. 입사, 2023. 12. 31. 퇴사, 퇴직급여 1억원"""
		years = severance.service_years("2004-01-01", "2023-12-31")
		self.assertEqual((years, severance.retirement_tax(100_000_000, years)), (20, 1_120_000))

	def test_other_steps(self):
		self.assertEqual(severance.retirement_tax(50_000_000, 10), 680_000)
		self.assertEqual(severance.retirement_tax(3_000_000, 3), 0)
		# 5년, 3억원: 환산급여 7.08억, 공제 151,700,000 + 408,000,000 x 35%, 과세표준 413,500,000 x 40% - 25,940,000
		self.assertEqual(severance.retirement_tax(300_000_000, 5), 58_108_330)

	def test_service_years(self):
		for start, end, years in (("2024-03-04", "2026-03-03", 2), ("2024-03-04", "2026-03-04", 3), ("2024-02-29", "2025-02-27", 1), ("2026-01-01", "2026-06-30", 1)):
			self.assertEqual(severance.service_years(start, end), years, (start, end))


class TestSeverancePay(unittest.TestCase):
	setUpClass = classmethod(base.TestSalarySlip.setUpClass.__func__)
	employee = base.TestSalarySlip.employee
	slip = base.TestSalarySlip.slip
	add = base.TestSalarySlip.add
	bonus = base.TestSalarySlip.bonus

	def ready(self, name, **values):
		employee = self.employee(name, joined="2024-12-01", **values)
		self.bonus(employee, 2_400_000, "2026-09-30")
		for month, last in ((8, 31), (9, 30), (10, 31), (11, 30)):
			self.slip(employee, f"2026-{month:02}-01", f"2026-{month:02}-{last}").submit()
		return employee

	def make(self, employee, last_day="2026-11-30", **values):
		return frappe.get_doc(
			{"doctype": "Korea Severance Pay", "employee": employee, "start_date": "2024-12-01", "last_day": last_day, "posting_date": "2026-12-10", **values}
		).insert()

	def test_pay_and_entry(self):
		employee = self.ready("강퇴직")
		doc = self.make(employee, annual_leave_pay=600_000)
		# 9~11월 91일, 월 3,250,000원 x 3 + (상여 2,400,000 + 연차 600,000) x 3/12
		total = 3_250_000 * 3 + 750_000
		self.assertEqual((doc.average_days, len(doc.wages), doc.annual_bonus), (91, 3, 2_400_000))
		self.assertAlmostEqual(doc.average_daily_wage, total / 91, 1)
		self.assertAlmostEqual(doc.ordinary_daily_wage, 3_250_000 / 209 * 8, 1)
		daily = max(total / 91, 3_250_000 / 209 * 8)
		self.assertAlmostEqual(doc.severance_pay, daily * 30 * 730 / 365, delta=1)
		self.assertEqual((doc.irp_amount, doc.income_tax, doc.net_pay), (doc.severance_pay, 0, doc.severance_pay))  # 전액 IRP
		before = doc.severance_pay
		doc.annual_leave_pay = 9_000_000  # 평균임금이 통상임금보다 커집니다.
		doc.save()
		self.assertGreater(doc.severance_pay, before)
		self.assertEqual((doc.irp_amount, doc.income_tax), (doc.severance_pay, 0))
		other = self.ready("하교체", base=5_000_000)
		doc.employee = other
		doc.save()
		self.assertEqual((doc.wages[0].amount, len(doc.wages)), (5_250_000, 3))
		doc.employee, doc.no_irp = employee, 1
		doc.save()
		self.assertEqual((doc.income_tax, doc.local_tax), (doc.total_tax, doc.total_tax // 100 * 10))
		self.assertGreater(doc.total_tax, 0)
		doc.submit()
		rows = frappe.get_all("GL Entry", {"voucher_no": doc.journal_entry}, ["debit", "credit", "party"])
		self.assertEqual((sum(r.debit for r in rows), sum(r.credit for r in rows)), (doc.severance_pay, doc.severance_pay))
		self.assertEqual([r.credit for r in rows if r.party == employee], [doc.net_pay])
		doc.cancel()
		self.assertEqual(frappe.db.get_value("Journal Entry", doc.journal_entry, "docstatus"), 2)

	def test_partial_month_and_missing_slip(self):
		employee = self.ready("문중도")
		with self.assertRaisesRegex(frappe.ValidationError, "일분만 있습니다"):
			self.make(employee, "2026-12-15")
		doc = self.make(employee, "2026-11-30")
		self.assertEqual([r.days for r in doc.wages], [30, 31, 30])

	def test_exceptions(self):
		with self.assertRaisesRegex(frappe.ValidationError, "1년 미만"):
			self.make(self.employee("배신입", joined="2026-01-01"), start_date="2026-01-01")


class TestReports(TestSeverancePay):
	test_pay_and_entry = test_partial_month_and_missing_slip = test_exceptions = None

	def test_withholding_and_insurance(self):
		from erpnext_korea.erpnext_korea.report.korea_insurance_summary.korea_insurance_summary import execute as insurance
		from erpnext_korea.erpnext_korea.report.korea_withholding_summary.korea_withholding_summary import execute as withholding

		filters = {"company": base.COMPANY, "month": "2026-06"}
		worker = self.employee("신근로", kr_family_count=1)
		outside = self.employee("오사업", kr_income_type=base.payroll.FREELANCER)
		frappe.get_doc(
			doctype="Additional Salary", employee=worker, company=base.COMPANY, salary_component="자가운전보조금", type="Earning", amount=300_000, currency="KRW",
			payroll_date="2026-06-30", overwrite_salary_structure_amount=0,
		).insert().submit()
		slips = [self.slip(e, "2026-06-01", "2026-06-30") for e in (worker, outside)]
		for slip in slips:
			slip.submit()
		_, data, message = withholding(filters)
		rows = {r["code"]: r for r in data}
		self.assertIsNone(message)
		self.assertEqual((rows["A01"]["people"], rows["A01"]["paid"]), (1, 3_350_000))  # 자가운전보조금 비과세 200,000원 제외
		self.assertEqual((rows["A25"]["people"], rows["A25"]["paid"], rows["A25"]["tax"]), (1, 3_250_000, 91_500))
		self.assertEqual((rows["A99"]["people"], rows["A99"]["tax"]), (2, rows["A01"]["tax"] + 91_500))
		_, data = insurance(filters)
		self.assertEqual((len(data), data[0]["employee"], data[0]["pay"]), (2, worker, 3_150_000))
		self.assertEqual(data[-1]["company_total"], sum(r.amount for r in slips[0].employer_contributions))
