import math

import frappe
from frappe.model.document import Document
from frappe.utils import flt

from erpnext_korea.payroll import HOLIDAY, NIGHT, OVERTIME, add_salary, cancel_salaries, check_not_paid, ordinary_hourly_wage


def up(amount):
	"""법정 금액보다 적게 주지 않도록 원 단위로 올립니다."""
	return math.ceil(flt(amount, 4))


class KoreaOvertime(Document):
	def validate(self):
		if "hrms" not in frappe.get_installed_apps():
			frappe.throw("급여 앱(Frappe HR)을 설치해야 사용할 수 있습니다.")
		check_not_paid(self.employee, self.payroll_date)
		hours = [flt(self.get(f)) for f in ("overtime_hours", "night_hours", "holiday_hours", "holiday_over_hours")]
		if min(hours) < 0 or not any(hours):
			frappe.throw("연장, 야간, 휴일근로 시간 가운데 하나 이상을 입력하세요.")
		if not self.manual_wage:
			self.hourly_wage = up(ordinary_hourly_wage(self.employee, self.payroll_date))
		self.calculate(*hours)

	def calculate(self, overtime, night, holiday, holiday_over):
		# 근로기준법 제56조. 5명 미만 사업장에는 가산 규정이 적용되지 않습니다.
		small = frappe.get_cached_value("Company", self.company, "kr_under_five")
		rates = (1, 0, 1, 1) if small else (1.5, 0.5, 1.5, 2)
		wage, lines, amounts = flt(self.hourly_wage), [], []
		for label, hours, rate in zip(("연장근로", "야간근로", "휴일근로", "휴일근로(8시간 초과)"), (overtime, night, holiday, holiday_over), rates):
			amounts.append(up(wage * hours * rate))
			if hours and rate:
				lines.append(f"{label} {hours:g}시간 × {f"{wage:,.2f}".rstrip("0").rstrip(".")}원 × {rate:g} = {amounts[-1]:,}원")
		self.overtime_amount, self.night_amount, self.holiday_amount = amounts[0], amounts[1], amounts[2] + amounts[3]
		self.total_amount = sum(amounts)
		self.calculation = "\n".join(lines)

	def on_submit(self):
		for component, amount in ((OVERTIME, self.overtime_amount), (NIGHT, self.night_amount), (HOLIDAY, self.holiday_amount)):
			if amount:
				add_salary(self, component, amount)

	def on_cancel(self):
		cancel_salaries(self)
