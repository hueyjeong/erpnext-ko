import frappe
from frappe.model.document import Document
from frappe.utils import add_days, add_months, cint, date_diff, flt, getdate

from erpnext_korea import severance
from erpnext_korea.payroll import floor, ordinary_hourly_wage


class KoreaSeverancePay(Document):
	def validate(self):
		if "hrms" not in frappe.get_installed_apps():
			frappe.throw("급여 앱(Frappe HR)을 설치해야 사용할 수 있습니다.")
		employee = frappe.get_doc("Employee", self.employee)
		self.company = employee.company
		if getdate(self.last_day) < getdate(self.start_date):
			frappe.throw("마지막 근무일이 입사일보다 빠릅니다.")
		self.service_days = date_diff(self.last_day, self.start_date) + 1
		if getdate(add_months(self.start_date, 12)) > getdate(add_days(self.last_day, 1)):
			frappe.throw("계속 근로한 기간이 1년 미만이면 법정 퇴직금이 발생하지 않습니다.")
		overlap = {"employee": self.employee, "docstatus": 1, "name": ("!=", self.name), "start_date": ("<=", self.last_day), "last_day": (">=", self.start_date)}
		if other := frappe.db.exists(self.doctype, overlap):
			frappe.throw(f"근무 기간이 겹치는 퇴직금 문서가 이미 확정되어 있습니다: {other}")
		self.reset_loaded_values()
		self.set_wages()
		self.set_pay()
		self.set_tax(employee)
		account = lambda name: frappe.db.get_value("Account", {"company": self.company, "account_name": name, "is_group": 0})  # noqa: E731
		self.expense_account = self.expense_account or account("퇴직급여")
		self.cost_center = self.cost_center or frappe.get_cached_value("Company", self.company, "cost_center")

	def reset_loaded_values(self):
		"""직원이나 마지막 근무일을 바꾸면 이전 급여명세서에서 불러온 값을 버립니다."""
		before = self.get_doc_before_save()
		if not before:
			return
		if before.employee != self.employee or getdate(before.last_day) != getdate(self.last_day):
			self.wages, self.annual_bonus, self.ordinary_daily_wage = [], 0, 0
		if before.employee != self.employee:
			for field in ("annual_leave_pay", "excluded_days", "excluded_wage", "no_irp", "irp_amount"):
				if self.get(field) == before.get(field):  # 함께 고친 칸은 그대로 둡니다.
					self.set(field, 0)
			self.flags.new_employee = True
		if self.irp_amount == before.irp_amount == before.severance_pay:
			self.irp_amount = 0  # 전액을 IRP로 넣기로 했으면 바뀐 퇴직금 전액으로 다시 채웁니다.

	def slips(self, start):
		filters = {"employee": self.employee, "company": self.company, "docstatus": 1, "end_date": (">=", start), "start_date": ("<=", self.last_day)}
		return [frappe.get_doc("Salary Slip", name) for name in frappe.get_all("Salary Slip", filters, pluck="name", order_by="start_date")]

	def earnings(self, slip, bonus):
		"""상여이거나(bonus=1) 상여가 아닌(bonus=0) 임금입니다. 실비로 주는 항목은 임금이 아닙니다."""
		total = 0
		for row in slip.earnings:
			is_bonus, not_wage, leave_pay = frappe.get_cached_value("Salary Component", row.salary_component, ["kr_bonus", "kr_not_wage", "kr_leave_pay"])
			if not row.do_not_include_in_total and not not_wage and not leave_pay and bool(is_bonus) == bool(bonus):
				total += flt(row.amount)
		return total

	def set_wages(self):
		start = max(severance.average_period(self.last_day), getdate(self.start_date))
		self.average_days = date_diff(self.last_day, start) + 1
		if not self.wages:
			for slip in self.slips(start):
				first = max(getdate(slip.start_date), start, getdate(self.start_date))
				last = min(getdate(slip.end_date), getdate(self.last_day))
				paid_from = max(getdate(slip.start_date), getdate(self.start_date))  # 급여명세서의 임금은 재직한 날의 금액입니다.
				days, paid_days = date_diff(last, first) + 1, date_diff(last, paid_from) + 1
				if days > 0:
					amount = flt(self.earnings(slip, 0) * days / paid_days, 0)
					self.append("wages", {"from_date": first, "to_date": last, "amount": amount, "salary_slip": slip.name})
		for row in self.wages:
			row.days = date_diff(row.to_date, row.from_date) + 1
		days = sum(row.days for row in self.wages)
		if days != self.average_days or min(getdate(r.from_date) for r in self.wages) != start:
			frappe.throw(
				f"퇴직 전 3개월({start} ~ {self.last_day}, {self.average_days}일)의 임금이 필요하지만 {days}일분만 있습니다. "
				"빠진 달의 급여명세서를 확정하거나 임금 표에 직접 입력하세요."
			)
		if not self.annual_bonus:
			year_ago = getdate(add_months(add_days(self.last_day, 1), -12))
			self.annual_bonus = sum(self.earnings(slip, 1) for slip in self.slips(year_ago) if getdate(slip.posting_date) >= year_ago)

	def set_pay(self):
		days = self.average_days - cint(self.excluded_days)
		if days <= 0 or cint(self.excluded_days) < 0:
			frappe.throw("제외 일수는 산정기간 일수보다 적어야 합니다.")
		total = sum(flt(r.amount) for r in self.wages) - flt(self.excluded_wage) + (flt(self.annual_bonus) + flt(self.annual_leave_pay)) * 3 / 12
		self.average_daily_wage = flt(total / days, 2)
		if not self.ordinary_daily_wage:
			self.ordinary_daily_wage = flt(ordinary_hourly_wage(self.employee, self.last_day, throw=False) * self.daily_hours(), 2)
		# 근로기준법 제2조 제2항: 평균임금이 통상임금보다 적으면 통상임금을 평균임금으로 합니다.
		daily = max(total / days, flt(self.ordinary_daily_wage))
		self.severance_pay = severance.severance_pay(daily, self.start_date, self.last_day)

	def daily_hours(self):
		"""하루 통상임금에 곱할 시간입니다. 단시간 근로자는 월 산정 시간의 비율(209시간 = 하루 8시간)로 줄입니다."""
		monthly = flt(frappe.db.get_value("Employee", self.employee, "kr_monthly_hours")) or 209
		return min(8, monthly / 209 * 8)

	def set_tax(self, employee):
		self.tax_years = severance.service_years(self.start_date, self.last_day)
		self.total_tax = severance.retirement_tax(self.severance_pay, self.tax_years)
		over_55 = employee.date_of_birth and getdate(add_months(employee.date_of_birth, 55 * 12)) <= getdate(add_days(self.last_day, 1))
		if (self.is_new() or self.flags.new_employee) and not self.irp_amount and (over_55 or self.severance_pay <= 3_000_000):
			self.no_irp = 1  # 근로자퇴직급여 보장법 시행령 제3조의2: IRP로 주지 않아도 되는 경우
		if self.no_irp:
			self.irp_amount = 0
		elif not self.irp_amount:
			self.irp_amount = self.severance_pay
		if not 0 <= flt(self.irp_amount) <= self.severance_pay:
			frappe.throw("IRP 입금액은 0원부터 퇴직금까지 입력할 수 있습니다.")
		self.deferred_tax = floor(self.total_tax * flt(self.irp_amount) / self.severance_pay)
		self.income_tax = self.total_tax - self.deferred_tax
		if self.income_tax < 1000:
			self.income_tax = 0
		self.local_tax = floor(self.income_tax * 0.1)
		self.net_pay = self.severance_pay - self.income_tax - self.local_tax

	def on_submit(self):
		account = lambda name: frappe.db.get_value("Account", {"company": self.company, "account_name": name, "is_group": 0})  # noqa: E731
		payable = frappe.get_cached_value("Company", self.company, "default_payroll_payable_account")
		rows = [
			{"account": self.expense_account, "debit_in_account_currency": self.severance_pay, "cost_center": self.cost_center},
			{"account": account("예수금"), "credit_in_account_currency": self.income_tax + self.local_tax, "cost_center": self.cost_center},
			{"account": payable, "credit_in_account_currency": self.net_pay, "party_type": "Employee", "party": self.employee, "cost_center": self.cost_center},
		]
		entry = frappe.get_doc(
			doctype="Journal Entry", company=self.company, posting_date=self.posting_date, user_remark=f"{self.employee_name} 퇴직금 ({self.name})",
			accounts=[r for r in rows if r.get("debit_in_account_currency") or r.get("credit_in_account_currency")],
		)  # fmt: skip
		entry.flags.ignore_permissions = True
		entry.insert()
		entry.submit()
		self.db_set("journal_entry", entry.name)

	def on_cancel(self):
		if self.journal_entry:
			entry = frappe.get_doc("Journal Entry", self.journal_entry)
			if entry.docstatus == 1:
				entry.flags.ignore_permissions = True
				entry.cancel()
