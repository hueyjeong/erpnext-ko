import frappe
from frappe.model.document import Document
from frappe.utils import flt, getdate

from erpnext_korea import payroll, year_end


class KoreaYearEndSettlement(Document):
	def validate(self):
		if "hrms" not in frappe.get_installed_apps():
			frappe.throw("급여 앱(Frappe HR)을 설치해야 사용할 수 있습니다.")
		if self.year < 2026:
			frappe.throw("2026년 귀속분부터 계산할 수 있습니다.")
		if self.year > 2026:
			frappe.msgprint("2026년 귀속 기준으로 계산했습니다. 그 뒤에 바뀐 공제 기준이 있는지 확인하세요.", alert=True, indicator="orange")
		employee = frappe.get_doc("Employee", self.employee)
		self.company = employee.company
		if employee.kr_income_type != payroll.EMPLOYEE_TAX:
			frappe.throw("소득 구분이 근로소득인 직원만 연말정산을 할 수 있습니다.")
		done = {"employee": self.employee, "year": self.year, "docstatus": 1, "name": ("!=", self.name)}
		latest = frappe.db.get_value(self.doctype, done, "name", order_by="creation desc")
		if (latest or None) != (self.amends or None):
			if latest:
				frappe.throw(f"{self.employee_name}의 {self.year}년 연말정산이 이미 확정되어 있습니다. 고치려면 '재정산할 문서'에서 {latest}을 고르세요.")
			frappe.throw("재정산할 문서는 같은 직원과 연도의 확정된 연말정산이어야 합니다.")
		left = employee.relieving_date
		if left and getdate(self.payroll_date) > getdate(left):
			frappe.throw(f"급여 반영일을 퇴사일({left})이나 그 전으로 바꾸세요. 마지막 급여명세서에 반영합니다.")
		payroll.check_not_paid(self.employee, self.payroll_date)
		before = self.get_doc_before_save()
		if before and before.employee != self.employee:
			self.people = []
		mine = [p for p in self.people if p.relation == year_end.SELF]
		if len(mine) > 1:
			frappe.throw("가족 표에 본인이 두 번 들어 있습니다.")
		me = mine[0] if mine else self.append("people", {"relation": year_end.SELF})
		me.update({"person_name": employee.employee_name, "birth_date": employee.date_of_birth})
		for p in self.people:
			if p.education and p.relation != year_end.SELF and not p.education_type:
				frappe.throw(f"{p.idx}행: 교육비 구분을 선택하세요.")
		self.calculate()

	def load_slips(self, final=None):
		"""급여명세서에서 {항목: 금액}을 모읍니다. 급여 기간이 끝나는 날이 속한 해의 소득으로 봅니다.

		퇴사자는 아직 확정하지 않은 마지막 급여명세서도 더합니다. final은 확정하는 중인 그 급여명세서입니다.
		"""
		period = ("between", (f"{self.year}-01-01", f"{self.year}-12-31"))
		filters = {"employee": self.employee, "company": self.company, "docstatus": ("<", 2), "kr_income_type": payroll.EMPLOYEE_TAX, "end_date": period}
		slips = frappe.get_all("Salary Slip", filters, ["name", "docstatus", "start_date", "end_date", "gross_pay", "kr_taxable_pay", "kr_bonus_pay"])
		if final:
			slips = [s if s.name != final.name else final for s in slips]
		leaving = self.settlement_type == "중도 퇴사"
		is_last = lambda s: leaving and getdate(s.start_date) <= getdate(self.payroll_date) <= getdate(s.end_date)  # noqa: E731
		if drafts := [s.name for s in slips if s.docstatus == 0 and not is_last(s)]:
			frappe.throw(f"{self.year}년 급여명세서 가운데 확정하지 않은 것이 있습니다: {', '.join(drafts)}")
		if leaving and not any(is_last(s) for s in slips):
			frappe.throw("급여 반영일이 들어 있는 마지막 급여명세서를 먼저 저장하세요. 확정은 연말정산을 확정한 뒤에 합니다.")
		excluded, totals = payroll.excluded_pay([s.name for s in slips]), {}
		if slips:
			rows = {"parent": ("in", [s.name for s in slips]), "parentfield": "deductions", "salary_component": ("in", list(payroll.DEDUCTIONS))}
			rows = [r for r in frappe.get_all("Salary Detail", rows, ["parent", "salary_component", "amount"]) if not final or r.parent != final.name]
			rows += [r for r in final.deductions if r.salary_component in payroll.DEDUCTIONS] if final else []
			for row in rows:
				totals[row.salary_component] = totals.get(row.salary_component, 0) + flt(row.amount)
		self.slip_months = len({getdate(s.end_date).month for s in slips})
		self.own_gross = sum(flt(s.kr_taxable_pay) + flt(s.kr_bonus_pay) for s in slips)
		self.own_nontaxable = sum(flt(s.gross_pay) - excluded.get(s.name, 0) for s in slips) - self.own_gross
		self.own_income_tax, self.own_local_tax = totals.get(payroll.INCOME_TAX, 0), totals.get(payroll.LOCAL_TAX, 0)
		return totals

	def calculate(self):
		totals = self.load_slips()
		added = lambda field: sum(flt(row.get(field)) for row in self.incomes)  # noqa: E731
		self.gross = self.own_gross + added("gross")
		if not self.gross:
			frappe.throw(f"{self.year}년에 확정한 급여명세서가 없습니다. 급여명세서를 확정하거나 급여를 직접 입력하세요.")
		data = frappe._dict(
			self.as_dict(),
			people=self.people,
			pension=totals.get(payroll.PENSION, 0) + added("pension"),
			health_insurance=totals.get(payroll.HEALTH, 0) + totals.get(payroll.CARE, 0) + added("health_insurance"),
			employment_insurance=totals.get(payroll.EMPLOYMENT, 0) + added("employment_insurance"),
		)
		self.update(year_end.settle(data))
		self.final_local_tax = year_end.won(self.final_tax * 0.1)
		self.paid_tax = self.own_income_tax + added("income_tax")
		self.paid_local_tax = self.own_local_tax + added("local_tax")
		if self.amends:
			self.paid_tax, self.paid_local_tax = frappe.db.get_value(self.doctype, self.amends, ["final_tax", "final_local_tax"])
		due = self.final_tax - self.paid_tax
		# 더 낼 소득세가 1,000원 미만이면 소득세와 지방소득세를 모두 징수하지 않습니다(소득세법 제86조).
		self.due_tax, self.due_local_tax = (0, 0) if 0 <= due < 1000 else (due, year_end.won(self.final_tax * 0.1 - self.paid_local_tax))

	def on_submit(self):
		for amount, name in ((self.due_tax, payroll.YEAR_END_TAX), (self.due_local_tax, payroll.YEAR_END_LOCAL)):
			if amount > 0:
				payroll.add_salary(self, name, amount, "Deduction")
			elif amount < 0:
				payroll.add_salary(self, f"{name} 환급", -amount, "Earning")

	def on_cancel(self):
		payroll.cancel_salaries(self)
