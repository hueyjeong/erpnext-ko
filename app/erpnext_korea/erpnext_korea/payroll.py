"""급여명세서에 4대보험과 소득세를 계산해 넣습니다. Frappe HR(hrms)이 설치된 사이트에서만 씁니다.

간이세액표는 소득세법 시행령 별표 2의 값을 그대로 옮긴 것입니다. 표가 개정되면 data 폴더에
withholding_tax_<적용 시작일>.tsv를 추가합니다. 열은 월급여 이상·미만(천원), 공제대상가족 1~11명의 세액입니다.
"""

from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.utils import add_months, cint, date_diff, flt, getdate

RATE = "Korea Insurance Rate"
KOREA = "Korea, Republic of"
PAYSLIP = "임금명세서"
EMPLOYEE_TAX, FREELANCER, NONE = "근로소득 (4대보험)", "사업소득 (프리랜서)", "계산 안 함"
PENSION, HEALTH, CARE, EMPLOYMENT = "국민연금", "건강보험", "장기요양보험", "고용보험"
INCOME_TAX, LOCAL_TAX, ACCIDENT = "소득세", "지방소득세", "산재보험"
YEAR_END_TAX, YEAR_END_LOCAL = "연말정산 소득세", "연말정산 지방소득세"
OVERTIME, NIGHT, HOLIDAY = "연장근로수당", "야간근로수당", "휴일근로수당"
DEDUCTIONS = {PENSION: "KNP", HEALTH: "KHI", CARE: "KLC", EMPLOYMENT: "KEI", INCOME_TAX: "KIT", LOCAL_TAX: "KLT"}
# 회사 부담금: 급여 항목 이름, 약어, 비용 계정
EMPLOYER = {
	PENSION: ("국민연금 (회사)", "KNPC", "세금과공과"),
	HEALTH: ("건강보험 (회사)", "KHIC", "복리후생비"),
	CARE: ("장기요양보험 (회사)", "KLCC", "복리후생비"),
	EMPLOYMENT: ("고용보험 (회사)", "KEIC", "보험료"),
	ACCIDENT: ("산재보험 (회사)", "KIAC", "보험료"),
}
# 월급여 1,000만원 초과분: (초과 기준, 더하는 금액, 곱하는 비율)
OVER_TABLE = (
	(87_000_000, 31_034_600, 0.45),
	(45_000_000, 13_394_600, 0.42),
	(30_000_000, 7_394_600, 0.40),
	(28_000_000, 6_610_600, 0.98 * 0.40),
	(14_000_000, 1_397_000, 0.98 * 0.38),
	(10_000_000, 25_000, 0.98 * 0.35),
)


def floor(amount, unit=10):
	"""원 단위 이하를 버립니다. 부동소수점 오차로 1단위가 줄지 않게 합니다."""
	return int(flt(amount, 4) // unit * unit)


# 소득세


@lru_cache
def _tables():
	tables = []
	for path in sorted((Path(__file__).parent / "data").glob("withholding_tax_*.tsv")):
		rows = [[int(x) for x in line.split("\t")] for line in path.read_text().splitlines()]
		tables.append((getdate(path.stem.rsplit("_", 1)[1]), [r[0] * 1000 for r in rows], [r[2:] for r in rows]))
	return tables


def income_tax(monthly_pay, date, family=1, children=0, percent=100):
	"""간이세액표에 따른 월 원천징수 소득세입니다. monthly_pay는 비과세를 뺀 월급여입니다."""
	tables = _tables()
	_, starts, taxes = next((t for t in reversed(tables) if t[0] <= getdate(date)), tables[0])
	family, children, percent = max(cint(family), 1), cint(children), cint(percent) or 100
	i = bisect_right(starts, monthly_pay) - 1
	if i < 0:
		return 0
	row = taxes[i]
	tax = row[family - 1] if family <= 11 else row[10] - (row[9] - row[10]) * (family - 11)
	for base, fixed, rate in OVER_TABLE:
		if monthly_pay > base:
			tax += fixed + (monthly_pay - base) * rate
			break
	if children:
		one, two, more = (20_830, 45_830, 33_330) if getdate(date) >= getdate("2026-03-01") else (12_500, 29_160, 25_000)
		tax -= one if children == 1 else two + more * (children - 2)
	tax = floor(max(tax, 0) * percent / 100)
	return tax if tax >= 1000 else 0  # 1,000원 미만은 징수하지 않습니다.


# 4대보험


def get_rate(date):
	name = frappe.db.get_value(RATE, {"valid_from": ("<=", getdate(date))}, "name", order_by="valid_from desc")
	if not name:
		frappe.throw(f"{getdate(date)}에 적용할 4대보험 요율이 없습니다. '4대보험 요율'에서 등록하세요.")
	return frappe.get_cached_doc(RATE, name)


def is_pension_ended(employee, month_start):
	"""국민연금은 60세가 된 달까지 냅니다(국민연금법 제6조). 계속 내려면 임의계속가입을 신청해야 합니다."""
	return getdate(add_months(employee.date_of_birth, 60 * 12)) < getdate(month_start) and not employee.kr_pension_continued


def insurance(slip, employee, pay):
	"""{보험: (직원 부담, 회사 부담)}입니다.

	국민연금과 건강보험은 공단이 정한 기준액으로 계산합니다. 기준액이 없으면 급여 체계의 월 과세 급여를 씁니다.
	고용보험과 산재보험은 상여와 수당을 합친 이번 달 과세 급여(pay)로 계산합니다.
	"""
	rate, company, out = get_rate(slip.end_date), frappe.get_cached_doc("Company", slip.company), {}
	start, joined, born = getdate(slip.start_date), getdate(employee.date_of_joining), getdate(employee.date_of_birth)
	# 1일이 아닌 날에 입사하면 국민연금과 건강보험은 다음 달부터 냅니다(국민연금법 제17조, 국민건강보험법 제69조).
	joined_midway = joined > start and joined.day != 1
	base = 0 if employee.kr_pension_base and employee.kr_health_base else monthly_taxable_pay(slip)
	pension_ended = is_pension_ended(employee, start)
	if not (employee.kr_no_pension or pension_ended or (joined_midway and not employee.kr_pension_from_join)):
		base_pay = floor(employee.kr_pension_base or base, 1000)
		base_pay = min(max(base_pay, flt(rate.pension_min)), flt(rate.pension_max) or base_pay)
		out[PENSION] = (floor(base_pay * flt(rate.pension_rate) / 100),) * 2
	if not (employee.kr_no_health or joined_midway):
		premium = (employee.kr_health_base or base) * flt(rate.health_rate) / 100
		premium = floor(min(max(premium, flt(rate.health_min)), flt(rate.health_max) or premium))
		# 노인장기요양보험법 제9조: 건강보험료 x (장기요양보험료율 / 건강보험료율)
		care = floor(premium * flt(rate.care_rate) / (flt(rate.health_rate) * 2))
		out[HEALTH], out[CARE] = (premium,) * 2, (care,) * 2
	if not employee.kr_no_employment:
		# 65세 이후에 고용되면 실업급여 보험료는 내지 않고 회사의 고용안정·직업능력개발 부담금만 냅니다(고용보험법 제10조).
		own = 0 if joined >= getdate(add_months(born, 65 * 12)) else floor(pay * flt(rate.employment_rate) / 100)
		out[EMPLOYMENT] = (own, own + floor(pay * flt(company.kr_employment_stability_rate) / 100))
	if not employee.kr_no_accident:
		out[ACCIDENT] = (0, floor(pay * flt(company.kr_accident_rate) / 100))
	return out


# 급여명세서


def _taxable(slip, amounts):
	"""[(행, 금액)]에서 비과세를 뺀 (상여를 뺀 급여, 상여)입니다. 비과세 한도는 같은 항목을 모두 더한 금액에 한 번 적용합니다."""
	totals = {}
	for row, amount in amounts:
		if not row.do_not_include_in_total:
			total = totals.setdefault(row.salary_component, [0, row.is_tax_applicable])
			total[0] += flt(amount)
	regular = bonus = 0
	for component, (amount, is_taxable) in totals.items():
		limit, is_bonus = frappe.get_cached_value("Salary Component", component, ["kr_nontaxable_limit", "kr_bonus"])
		taxable = max(amount - flt(limit), 0) if limit else amount if is_taxable else 0
		if is_bonus:
			bonus += taxable
		else:
			regular += taxable
	return regular, bonus


def taxable_pay(slip):
	"""비과세를 뺀 이번 달 (상여를 뺀 급여, 상여)입니다. 비과세 항목도 한도를 넘는 금액은 과세합니다."""
	return _taxable(slip, [(r, slip.get_amount_based_on_payment_days(r)[0]) for r in slip.earnings])


def monthly_taxable_pay(slip):
	"""상여, 연장수당 같은 추가 급여를 빼고 한 달을 모두 일했을 때의 과세 급여입니다."""
	return _taxable(slip, [(r, r.default_amount or r.amount) for r in slip.earnings if not r.additional_salary])[0]


def _bonus_period(slip):
	"""상여의 지급대상기간에 받은 이전 급여명세서와 전체 월수입니다.

	기간이 정해지지 않은 상여는 지급하는 해의 1월(그해 상여를 이미 받았으면 그다음 달)부터입니다. 급여명세서가 없는 달은 이전 급여
	칸에 입력한 만큼만 셉니다. 넣지 않은 달까지 세면 월평균이 낮아져 세금을 적게 뗍니다.
	"""
	start, paid_on = getdate(slip.start_date), getdate(slip.posting_date or slip.end_date)
	filters = {"employee": slip.employee, "company": slip.company, "docstatus": 1, "end_date": ("<", start)}
	if slip.kr_bonus_months:
		filters["start_date"] = (">=", getdate(add_months(start.replace(day=1), 1 - min(cint(slip.kr_bonus_months), 12))))
	else:
		filters["posting_date"] = (">=", paid_on.replace(month=1, day=1))
	slips = frappe.get_all("Salary Slip", filters, ["name", "start_date", "kr_taxable_pay", "kr_bonus_pay"], order_by="start_date")
	if not slip.kr_bonus_months:
		last = max((i for i, s in enumerate(slips) if s.kr_bonus_pay), default=-1)
		slips = slips[last + 1 :]
	months = len({(s.start_date.year, s.start_date.month) for s in slips}) + 1 + cint(slip.kr_prior_months)
	return slips, min(months, 12)


def salary_tax(slip, employee, regular, bonus):
	"""이번 달에 뗄 소득세입니다. 상여가 있으면 소득세법 제136조에 따라 지급대상기간의 월평균으로 계산합니다."""
	date = slip.posting_date or slip.end_date  # 지급하는 날의 간이세액표를 씁니다.
	tax = lambda pay: income_tax(pay, date, employee.kr_family_count, employee.kr_child_count, employee.kr_tax_percent)  # noqa: E731
	if not bonus:
		return tax(regular)
	slips, months = _bonus_period(slip)
	average = (bonus + regular + sum(flt(s.kr_taxable_pay) for s in slips) + flt(slip.kr_prior_pay)) / months
	paid = flt(slip.kr_prior_tax)  # 상여를 뺀 급여에서 이미 뗀 세액
	for s in slips:
		filters = {"parent": s.name, "parentfield": "deductions", "salary_component": INCOME_TAX}
		withheld = sum(frappe.get_all("Salary Detail", filters, pluck="amount"))
		paid += min(withheld, tax(s.kr_taxable_pay)) if s.kr_bonus_pay else withheld
	return floor(max(tax(average) * months - paid, 0))


def freelancer_rate(date, code):
	"""인적용역 사업소득의 원천징수 세율(%)입니다. 2027년 1월 1일 이후 지급분부터 3%에서 2%로 내려갑니다."""
	code = (code or "").split(" ")[0]
	if code == "940905":  # 봉사료
		return 5
	# 보험설계, 음료배달, 방문판매는 3%를 유지합니다.
	return 3 if getdate(date) < getdate("2027-01-01") or code in ("940906", "940907", "940908") else 2


def _employee(slip):
	fields = [
		"kr_income_type", "kr_family_count", "kr_child_count", "kr_tax_percent", "kr_pension_base", "kr_health_base",
		"kr_no_pension", "kr_no_health", "kr_no_employment", "kr_no_accident", "kr_pension_from_join", "kr_pension_continued",
		"date_of_birth", "date_of_joining", "kr_business_code",
	]  # fmt: skip
	return frappe.db.get_value("Employee", slip.employee, fields, as_dict=True)


def _is_korean(slip):
	return frappe.get_cached_value("Company", slip.company, "country") == KOREA


def _set_rows(slip, table, amounts):
	"""계산한 항목을 다시 넣습니다. 추가 급여로 넣은 정산액은 계산한 금액과 별도의 행으로 남깁니다."""
	slip.set(table, [r for r in slip.get(table) if r.salary_component not in amounts or r.additional_salary])
	for name, amount in amounts.items():
		if amount:
			abbr = frappe.get_cached_value("Salary Component", name, "salary_component_abbr")
			slip.append(table, {"salary_component": name, "abbr": abbr, "amount": amount, "default_amount": amount})


def validate_slip(slip, method=None):
	"""계산할 수 없는 급여를 공제 없이 지급하지 않도록 막습니다."""
	if not _is_korean(slip):
		return
	if slip.is_new() and slip.amended_from:
		slip.journal_entry = None  # 취소한 급여명세서의 전표 번호가 복사됩니다.
	kind = frappe.db.get_value("Employee", slip.employee, "kr_income_type")
	if kind == NONE:
		return
	if slip.currency != frappe.get_cached_value("Company", slip.company, "default_currency"):
		frappe.throw("급여는 회사의 기본 통화로 만드세요. 세금 신고가 원화 기준입니다.")
	if slip.kr_manual_deductions:
		return
	if frappe.db.get_single_value("System Settings", "country") != KOREA:
		frappe.throw("시스템 설정의 국가가 대한민국이 아니어서 세금과 보험료를 계산할 수 없습니다. 시스템 설정에서 국가를 바꾸세요.")
	if kind != FREELANCER and date_diff(slip.end_date, slip.start_date) + 1 < 28:
		frappe.throw("간이세액표와 4대보험은 월급을 기준으로 계산합니다. 급여 기간을 한 달로 하거나 '세금과 보험료 직접 입력'을 선택하세요.")


def add_deductions(slip):
	if not _is_korean(slip):
		return
	employee, (regular, bonus) = _employee(slip), taxable_pay(slip)
	if employee.kr_income_type == FREELANCER:  # 식대 같은 비과세는 근로소득에만 적용합니다.
		regular, bonus = sum(flt(slip.get_amount_based_on_payment_days(r)[0]) for r in slip.earnings if not r.do_not_include_in_total), 0
	pay = regular + bonus
	slip.update({"kr_taxable_pay": regular, "kr_bonus_pay": bonus, "kr_overtime_note": _overtime_note(slip), "kr_income_type": employee.kr_income_type})
	slip.kr_business_code = employee.kr_business_code if employee.kr_income_type == FREELANCER else None
	if employee.kr_income_type == NONE or slip.kr_manual_deductions:
		return
	amounts = dict.fromkeys(DEDUCTIONS, 0)
	if employee.kr_income_type == FREELANCER:
		# 계속 공급하는 인적용역은 1,000원 미만도 징수합니다(소득세법 제86조 제1호, 시행령 제149조의3).
		amounts[INCOME_TAX] = floor(pay * freelancer_rate(slip.posting_date or slip.end_date, employee.kr_business_code) / 100)
	elif pay > 0:
		amounts |= {name: own for name, (own, _) in insurance(slip, employee, pay).items() if name in amounts}
		amounts[INCOME_TAX] = salary_tax(slip, employee, regular, bonus)
	amounts[LOCAL_TAX] = floor(amounts[INCOME_TAX] * 0.1)
	_set_rows(slip, "deductions", amounts)


def _overtime_note(slip):
	"""임금명세서에 적을 연장·야간·휴일수당의 계산 방법입니다."""
	sources = [r.additional_salary for r in slip.earnings if r.additional_salary]
	if not sources:
		return None
	records = frappe.get_all("Additional Salary", {"name": ("in", sources), "ref_doctype": "Korea Overtime"}, pluck="ref_docname", distinct=True)
	if not records:
		return None
	return "\n".join(frappe.get_all("Korea Overtime", {"name": ("in", records)}, pluck="calculation", order_by="name"))


def add_employer_contributions(slip):
	if not _is_korean(slip) or slip.kr_manual_deductions:
		return
	employee, pay = _employee(slip), sum(taxable_pay(slip))
	if employee.kr_income_type == NONE:
		return
	amounts = {name: 0 for name, _, _ in EMPLOYER.values()}
	if employee.kr_income_type != FREELANCER and pay > 0:
		amounts |= {EMPLOYER[name][0]: employer for name, (_, employer) in insurance(slip, employee, pay).items()}
	_set_rows(slip, "employer_contributions", amounts)


def attributed_month(slip):
	"""귀속연월입니다. 26일부터 25일까지처럼 두 달에 걸친 급여는 끝나는 달의 급여로 봅니다."""
	return getdate(slip.end_date).strftime("%Y-%m")


def paid_month(slip):
	"""신고할 지급연월입니다. 근로소득을 해를 넘겨 지급하면 정해진 날에 지급한 것으로 봅니다(소득세법 제135조).

	1~11월분은 그해 12월, 12월분은 다음 해 2월까지 지급하지 않았을 때 2월입니다.
	"""
	month, paid = attributed_month(slip), getdate(slip.posting_date).strftime("%Y-%m")
	if slip.kr_income_type != EMPLOYEE_TAX or month[:4] >= paid[:4]:
		return paid
	return f"{month[:4]}-12" if month[5:] != "12" else min(paid, f"{int(month[:4]) + 1}-02")


def excluded_pay(slips):
	"""{급여명세서: 신고할 총지급액에서 빼는 금액}입니다. 자가운전보조금 같은 실비와 연말정산 환급금이 해당합니다."""
	components = frappe.get_all("Salary Component", {"kr_not_wage": 1}, ["name", "kr_nontaxable_limit", "is_tax_applicable"])
	if not slips or not components:
		return {}
	limits = {c.name: flt(c.kr_nontaxable_limit) or (0 if c.is_tax_applicable else float("inf")) for c in components}
	paid = {}
	for row in frappe.get_all(
		"Salary Detail", {"parent": ("in", slips), "parentfield": "earnings", "salary_component": ("in", list(limits))}, ["parent", "salary_component", "amount"]
	):
		key = (row.parent, row.salary_component)
		paid[key] = paid.get(key, 0) + flt(row.amount)
	out = {}
	for (parent, component), amount in paid.items():
		out[parent] = out.get(parent, 0) + min(amount, limits[component])
	return out


def check_settlement(slip, method=None):
	"""퇴사자의 마지막 급여가 연말정산할 때와 달라졌으면 확정을 막습니다."""
	period = ("between", (slip.start_date, slip.end_date))
	filters = {"employee": slip.employee, "docstatus": 1, "settlement_type": "중도 퇴사", "payroll_date": period}
	for name in frappe.get_all("Korea Year End Settlement", filters, pluck="name"):
		doc = frappe.get_doc("Korea Year End Settlement", name)
		before = (doc.own_gross, doc.own_income_tax)
		doc.load_slips(slip)
		if any(abs(flt(a) - flt(b)) >= 1 for a, b in zip(before, (doc.own_gross, doc.own_income_tax))):
			frappe.throw(f"연말정산({name})을 확정한 뒤 급여가 바뀌었습니다. 연말정산을 취소하고 다시 계산하세요.")


class KoreaSalarySlip:
	"""급여 앱의 급여명세서에 섞어 씁니다(extend_doctype_class)."""

	def _validate_links(self):
		# 연장근로나 상여를 취소하고 고치면 예전 금액의 행이 남아 저장이 막힙니다. 새 금액은 저장할 때 다시 들어옵니다.
		if self.docstatus == 0:
			for table in ("earnings", "deductions"):
				sources = [r.additional_salary for r in self.get(table) if r.additional_salary]
				cancelled = sources and frappe.get_all("Additional Salary", {"name": ("in", sources), "docstatus": 2}, pluck="name")
				if cancelled:
					self.set(table, [r for r in self.get(table) if r.additional_salary not in cancelled])
		super()._validate_links()

	def add_tax_components(self):
		super().add_tax_components()
		if _is_korean(self):  # 소득세는 따로 계산하므로 급여 체계에 세금 항목이 없다는 안내가 필요 없습니다.
			notice = frappe._("Added tax components from the Salary Component master as the salary structure didn't have any tax component.")
			frappe.local.message_log = [m for m in frappe.local.message_log if m.get("message") != notice]


def _book(slip, reverse=False):
	"""급여 일괄 처리가 만드는 급여와 회사 부담금 전표를 급여명세서 하나만큼 만듭니다. reverse면 차변과 대변을 바꿉니다."""
	entry, rows = frappe.get_doc("Payroll Entry", slip.payroll_entry), []
	save = entry.make_journal_entry
	entry.get_sal_slip_list = lambda *args, **kwargs: [frappe._dict(name=slip.name)]
	entry.make_journal_entry = lambda accounts, *args, **kwargs: rows.extend(accounts)
	entry.make_accrual_jv_entry([slip])
	if reverse:
		debit, credit = "debit_in_account_currency", "credit_in_account_currency"
		for row in rows:
			row[debit], row[credit] = row.get(credit, 0), row.get(debit, 0)
	by_employee = frappe.db.get_single_value("Payroll Settings", "process_payroll_accounting_entry_based_on_employee")
	if _is_paid(slip) and not by_employee:
		# 이미 지급했으면 차액을 직원과 따로 정산하므로 직원별 장부에 남깁니다. 지급 전표는 거래처가 필수입니다.
		by_employee = True
		for row in rows:
			if row["account"] == entry.payroll_payable_account:
				row.update({"party_type": "Employee", "party": slip.employee})
	remark = f"{slip.employee_name} 급여명세서 {slip.name} {'취소' if reverse else '정정'}"
	return save(rows, [slip.currency], user_remark=remark, title=remark, submit_journal_entry=True, employee_wise_accounting_enabled=by_employee)


def _booked_entry(slip):
	"""급여 전표까지 만든 급여 일괄 처리입니다. 일괄 처리를 통째로 취소할 때는 급여 앱이 전표를 모두 취소합니다."""
	if not slip.payroll_entry or not _is_korean(slip):
		return None
	filters = {"name": slip.payroll_entry, "docstatus": 1, "salary_slips_submitted": 1}
	return frappe.db.exists("Payroll Entry", filters)


def _is_paid(slip):
	rows = frappe.get_all("Journal Entry Account", {"reference_type": "Payroll Entry", "reference_name": slip.payroll_entry, "docstatus": 1}, pluck="parent")
	return bool(rows and frappe.db.exists("Journal Entry", {"name": ("in", rows), "voucher_type": ("in", ("Bank Entry", "Cash Entry"))}))


def reverse_accrual(slip, method=None):
	"""확정한 급여명세서를 취소하면 그 직원 몫의 급여 전표를 되돌립니다."""
	if _booked_entry(slip) and slip.journal_entry and frappe.db.get_value("Journal Entry", slip.journal_entry, "docstatus") == 1:
		_book(slip, reverse=True)


def book_accrual(slip, method=None):
	"""일괄 처리를 마친 뒤 따로 확정한 급여명세서(정정본)를 급여 전표에 기록합니다."""
	if frappe.flags.via_payroll_entry or not _booked_entry(slip):
		return
	slip.db_set("journal_entry", _book(slip).name)
	before = flt(frappe.db.get_value("Salary Slip", slip.amended_from, "net_pay")) if slip.amended_from else 0
	difference = flt(slip.net_pay) - before
	if difference and _is_paid(slip):
		action = "더 지급하고" if difference > 0 else "돌려받고"
		frappe.msgprint(f"급여 전표를 새 금액으로 고쳤습니다. 이미 지급한 급여이므로 {abs(difference):,.0f}원을 {action} 전표로 기록하세요.")


def check_not_paid(employee, date):
	filters = {"employee": employee, "docstatus": 1, "start_date": ("<=", date), "end_date": (">=", date)}
	if slip := frappe.db.exists("Salary Slip", filters):
		frappe.throw(f"{date}이 들어 있는 급여명세서({slip})가 이미 확정되었습니다. 급여 반영일을 다음 급여 기간으로 바꾸세요.")


def add_salary(source, component, amount, kind="Earning"):
	"""문서(source)의 금액을 급여 반영일이 들어 있는 급여명세서에 넣습니다."""
	doc = frappe.get_doc(
		doctype="Additional Salary", employee=source.employee, company=source.company, salary_component=component, type=kind, amount=amount,
		payroll_date=source.payroll_date, overwrite_salary_structure_amount=0, ref_doctype=source.doctype, ref_docname=source.name,
		currency=frappe.get_cached_value("Company", source.company, "default_currency"),
	)  # fmt: skip
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()


def cancel_salaries(source):
	source.ignore_linked_doctypes = ("Additional Salary",)
	for name in frappe.get_all("Additional Salary", {"ref_doctype": source.doctype, "ref_docname": source.name, "docstatus": 1}, pluck="name"):
		doc = frappe.get_doc("Additional Salary", name)
		doc.flags.ignore_permissions = True
		doc.cancel()


def ordinary_hourly_wage(employee, date, throw=True):
	"""통상시급입니다. 급여 체계에서 통상임금에 포함한 항목의 합계를 월 산정 시간으로 나눕니다."""
	from hrms.payroll.doctype.salary_structure.salary_structure import make_salary_slip

	filters = {"employee": employee, "docstatus": 1, "from_date": ("<=", date)}
	structure = frappe.db.get_value("Salary Structure Assignment", filters, "salary_structure", order_by="from_date desc")
	wage = 0
	if structure:
		slip = make_salary_slip(structure, employee=employee, posting_date=date, for_preview=1)
		wage = sum(
			flt(r.default_amount or r.amount)
			for r in slip.earnings
			if not r.additional_salary and frappe.get_cached_value("Salary Component", r.salary_component, "kr_ordinary_wage")
		)
	if not wage and throw:
		frappe.throw("통상임금을 계산할 수 없습니다. 직원의 급여 체계와 급여 항목의 '통상임금에 포함'을 확인하거나 통상시급을 직접 입력하세요.")
	return wage / (flt(frappe.db.get_value("Employee", employee, "kr_monthly_hours")) or 209)


# 기본 설정


def setup(app_name=None):
	"""급여 앱이 설치되면 한국 급여 항목과 회사별 계정을 만듭니다."""
	if app_name not in (None, "hrms") or "hrms" not in frappe.get_installed_apps():
		return
	from erpnext_korea.install import create_payroll_fields

	create_payroll_fields()
	for name, abbr in DEDUCTIONS.items():
		_component(name, abbr, "Deduction")
	for name, abbr, _ in EMPLOYER.values():
		_component(name, abbr, "Employer Contribution")
	_component("기본급", "KBASE", "Earning", is_tax_applicable=1, depends_on_payment_days=1, kr_ordinary_wage=1)
	_component("상여금", "KBONUS", "Earning", is_tax_applicable=1, kr_bonus=1)
	_component("식대", "KMEAL", "Earning", kr_nontaxable_limit=200000, kr_ordinary_wage=1)
	for name, abbr in ((OVERTIME, "KOT"), (NIGHT, "KNT"), (HOLIDAY, "KHD")):
		_component(name, abbr, "Earning", is_tax_applicable=1)
	_component("연차수당", "KAL", "Earning", is_tax_applicable=1, kr_leave_pay=1)
	_component("자가운전보조금", "KCAR", "Earning", kr_nontaxable_limit=200000, kr_not_wage=1)
	for name, abbr in ((YEAR_END_TAX, "KYT"), (YEAR_END_LOCAL, "KYL")):
		_component(name, abbr, "Deduction")
		_component(f"{name} 환급", f"{abbr}R", "Earning", kr_not_wage=1, is_tax_applicable=0)
	if not frappe.db.exists("Print Format", PAYSLIP):
		html = '{% include "erpnext_korea/templates/kr_salary_slip.html" %}'
		frappe.get_doc(
			doctype="Print Format", name=PAYSLIP, doc_type="Salary Slip", print_format_type="Jinja", custom_format=1, html=html, standard="No"
		).insert(ignore_permissions=True)
		make_property_setter("Salary Slip", None, "default_print_format", PAYSLIP, "Data", for_doctype=True)
	for company in frappe.get_all("Company", {"country": KOREA}, pluck="name"):
		set_accounts(company)


def _component(name, abbr, kind, **values):
	if not frappe.db.exists("Salary Component", name):
		frappe.get_doc(
			{"doctype": "Salary Component", "salary_component": name, "salary_component_abbr": abbr, "type": kind, "depends_on_payment_days": 0, **values}
		).insert(ignore_permissions=True)


def set_accounts(company, company_doc=None):
	"""직원에게서 뗀 금액은 예수금, 회사 부담금은 비용과 미지급비용으로 기록합니다."""
	find = lambda name: frappe.db.get_value("Account", {"company": company, "account_name": name, "is_group": 0})  # noqa: E731
	year_end = [name + suffix for name in (YEAR_END_TAX, YEAR_END_LOCAL) for suffix in ("", " 환급")]
	accounts = {name: (find("예수금"), None) for name in (*DEDUCTIONS, *year_end)}
	accounts |= {name: (find(expense), find("미지급비용")) for name, _, expense in EMPLOYER.values()}
	accounts |= {"기본급": (find("급여"), None), "상여금": (find("상여금"), None), "식대": (find("복리후생비"), None), **{name: (find("급여"), None) for name in (OVERTIME, NIGHT, HOLIDAY, "연차수당")}, "자가운전보조금": (find("차량유지비"), None)}
	for name, (account, liability) in accounts.items():
		if not account or not frappe.db.exists("Salary Component", name):
			continue
		if frappe.db.exists("Salary Component Account", {"parent": name, "company": company}):
			continue
		doc = frappe.get_doc("Salary Component", name)
		doc.append("accounts", {"company": company, "account": account, "liability_account": liability})
		doc.save(ignore_permissions=True)
	_set_staff_accounts(company, company_doc or frappe.get_doc("Company", company))


EXPENSE_TYPES = {"Calls": "통신비", "Food": "복리후생비", "Medical": "복리후생비", "Travel": "여비교통비", "Others": "소모품비"}


def _free_number(company, number):
	"""회사가 이미 쓰는 계정번호면 비어 있는 다음 번호를 씁니다."""
	used = set(frappe.get_all("Account", {"company": company, "account_number": ("is", "set")}, pluck="account_number"))
	return next(str(n) for n in range(int(number), int(number) + 1000) if str(n) not in used)


def _set_staff_accounts(company, doc):
	"""직원에게 줄 급여와 경비, 미리 준 돈을 기록할 계정을 정합니다."""
	find = lambda name, group=0: frappe.db.get_value("Account", {"company": company, "account_name": name, "is_group": group})  # noqa: E731
	if not find("유동부채", 1) or not find("당좌자산", 1):
		return
	# 직원별로 정산하려면 채권·채무 유형의 계정이 따로 있어야 합니다.
	for name, number, parent, kind in (("직원 미지급금", "263", "유동부채", "Payable"), ("직원 가지급금", "137", "당좌자산", "Receivable")):
		if not find(name):
			frappe.get_doc(
				doctype="Account", company=company, account_name=name, account_number=_free_number(company, number), parent_account=find(parent, 1), account_type=kind
			).insert(ignore_permissions=True)
	defaults = {
		"default_payroll_payable_account": find("직원 미지급금"),
		"default_expense_claim_payable_account": find("직원 미지급금"),
		"default_employee_advance_account": find("직원 가지급금"),
	}
	missing = {field: account for field, account in defaults.items() if account and not doc.get(field)}
	if missing:
		doc.db_set(missing)

	# 급여 앱은 모든 경비를 "경비 청구서"라는 계정 하나로 모읍니다. 유형에 맞는 비용 계정으로 바꿉니다.
	lumped = find(frappe._("Expense Claims")) or find(frappe._("Expense Claims", "ko")) or find("Expense Claims")
	names = {frappe._(name, "ko"): account for name, account in EXPENSE_TYPES.items()} | EXPENSE_TYPES
	for claim_type in frappe.get_all("Expense Claim Type", pluck="name"):
		account = find(names.get(claim_type, "소모품비"))
		row = frappe.db.get_value("Expense Claim Account", {"parent": claim_type, "company": company}, ["name", "default_account"], as_dict=True)
		if row and row.default_account == lumped:
			frappe.db.set_value("Expense Claim Account", row.name, "default_account", account)
		elif not row and account:
			frappe.get_doc(
				doctype="Expense Claim Account", parent=claim_type, parenttype="Expense Claim Type", parentfield="accounts", company=company, default_account=account
			).insert(ignore_permissions=True)
	if lumped and not frappe.db.exists("GL Entry", {"account": lumped}):
		frappe.delete_doc("Account", lumped, ignore_permissions=True, force=True)
