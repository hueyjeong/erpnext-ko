"""퇴직금과 퇴직소득세를 계산합니다. 근로자퇴직급여 보장법 제8조, 소득세법 제48조와 제55조를 따릅니다."""

import math

from frappe.utils import add_days, add_months, cint, date_diff, flt, getdate

from erpnext_korea.payroll import floor

# (초과 기준, 기준까지의 금액, 초과분에 곱하는 값)
SERVICE_DEDUCTION = ((20, 40_000_000, 3_000_000), (10, 15_000_000, 2_500_000), (5, 5_000_000, 2_000_000), (0, 0, 1_000_000))
PAY_DEDUCTION = (
	(300_000_000, 151_700_000, 0.35),
	(100_000_000, 61_700_000, 0.45),
	(70_000_000, 45_200_000, 0.55),
	(8_000_000, 8_000_000, 0.60),
	(0, 0, 1),
)
# 종합소득 기본세율: (초과 기준, 세율, 누진공제)
BASIC_RATES = (
	(1_000_000_000, 0.45, 65_940_000),
	(500_000_000, 0.42, 35_940_000),
	(300_000_000, 0.40, 25_940_000),
	(150_000_000, 0.38, 19_940_000),
	(88_000_000, 0.35, 15_440_000),
	(50_000_000, 0.24, 5_760_000),
	(14_000_000, 0.15, 1_260_000),
	(0, 0.06, 0),
)


def _step(value, table):
	base, fixed, rate = next(row for row in table if value > row[0] or not row[0])
	return fixed + (value - base) * rate


def basic_tax(base):
	_, rate, deduction = next(row for row in BASIC_RATES if base > row[0] or not row[0])
	return max(base, 0) * rate - deduction


def service_months(start, last_day):
	"""근속월수입니다. 1개월 미만의 기간은 1개월로 봅니다. 끝나는 달에 같은 날이 없으면 그 달의 말일까지입니다(민법 제160조)."""
	start, last_day = getdate(start), getdate(last_day)
	months = (last_day.year - start.year) * 12 + last_day.month - start.month
	target = getdate(add_months(start, months))
	covered = target if target.day != start.day else getdate(add_days(target, -1))
	return max(months if last_day <= covered else months + 1, 1)


def service_years(start, last_day):
	"""세법의 근속연수입니다. 1년 미만의 기간은 1년으로 봅니다."""
	return -(-service_months(start, last_day) // 12)


def tax_steps(pay, years):
	"""퇴직소득세 계산 과정입니다. 퇴직소득 지급명세서에 적는 순서와 끝수 처리(소수점 이하 버림)를 따릅니다."""
	pay, years, won = flt(pay), max(cint(years), 1), lambda amount: int(flt(amount, 4))
	service = min(won(_step(years, SERVICE_DEDUCTION)), int(pay))
	converted = won((pay - service) * 12 / years)
	converted_deduction = won(_step(converted, PAY_DEDUCTION))
	base = max(converted - converted_deduction, 0)
	converted_tax = won(basic_tax(base))
	return {
		"service_deduction": service, "converted": converted, "converted_deduction": converted_deduction, "base": base,
		"converted_tax": converted_tax, "tax": won(converted_tax * years / 12),
	}  # fmt: skip


def retirement_tax(pay, years):
	"""퇴직소득 산출세액입니다."""
	return floor(tax_steps(pay, years)["tax"])


def average_period(last_day):
	"""평균임금 산정기간(퇴직일 이전 3개월)의 첫날입니다. 퇴직일은 마지막 근무일의 다음 날입니다."""
	return getdate(add_months(add_days(last_day, 1), -3))


def severance_pay(daily_wage, start, last_day):
	"""1일 평균임금 x 30일 x 재직일수 / 365"""
	days = date_diff(last_day, start) + 1
	return math.ceil(flt(daily_wage * 30 * days / 365, 4))
