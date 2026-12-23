"""홈택스와 4대보험 공단에 올릴 신고 파일을 만듭니다.

규격: 원천징수이행상황신고서 전자신고파일설명서(2026. 5.), 간이지급명세서(근로소득) 전산매체 제출요령(2027년 2월 제출분부터),
간이지급명세서(거주자의 사업소득) 전산매체 제출요령, 국민연금 EDI 전자신고 파일 사양서.
"""

import base64
import io
import zipfile
from datetime import date

import frappe
from frappe.utils import add_days, add_months, cint, flt, get_last_day, getdate, nowdate
from frappe.utils.password import get_decrypted_password

from erpnext_korea import payroll, severance
from erpnext_korea.business_number import digits, is_valid, local_digits

DATE = "%Y%m%d"


# 고정 길이 레코드


def text(value, size):
	"""왼쪽부터 채우고 남는 자리는 공란입니다. 한글은 2바이트(완성형)입니다."""
	value = str(value or "").strip()
	try:
		data = value.encode("cp949")
	except UnicodeEncodeError:
		frappe.throw(f"'{value}'에는 신고 파일에 넣을 수 없는 글자가 있습니다.")
	return data[:size].decode("cp949", "ignore").encode("cp949").ljust(size)


def number(value, size):
	"""오른쪽부터 채우고 앞은 0입니다. 음수는 맨 앞에 -를 붙입니다."""
	value = int(flt(value))
	digits = str(abs(value)).zfill(size - (value < 0))
	if len(digits) > size:
		frappe.throw(f"금액 {value:,}이 신고 파일의 자릿수({size})를 넘습니다.")
	return (("-" if value < 0 else "") + digits).encode()


def record(size, *fields):
	data = b"".join(fields)
	assert len(data) <= size, (len(data), size)
	return data.ljust(size)


# 신고에 쓰는 번호


def secret(doctype, name, field):
	return digits(get_decrypted_password(doctype, name, field, raise_exception=False))


def is_resident_number(value):
	"""생년월일이 있는 13자리인지 확인합니다. 2020년 10월 이후 번호에는 검증 숫자가 없습니다."""
	if len(value) != 13 or value[6] == "9" or value[6] == "0":
		return False
	try:
		return bool(date((1900 if value[6] in "1256" else 2000) + int(value[:2]), int(value[2:4]), int(value[4:6])))
	except ValueError:
		return False


def validate_employee(doc, method=None):
	"""급여 설정은 인사 담당자만 바꿉니다. 직원에게 자기 문서의 쓰기 권한이 있어도 세금과 보험료를 바꿀 수 없습니다."""
	if not doc.is_new() and not {"HR Manager", "HR User", "System Manager"} & set(frappe.get_roles()):
		changed = [f.label for f in doc.meta.fields if f.fieldname.startswith("kr_") and doc.has_value_changed(f.fieldname)]
		if changed:
			frappe.throw(f"급여 설정은 인사 담당자만 바꿀 수 있습니다: {', '.join(changed)}", frappe.PermissionError)
	value = doc.get("kr_resident_number")
	if value and set(value) != {"*"}:
		if not is_resident_number(digits(value)):
			frappe.throw("주민등록번호는 생년월일이 맞는 13자리 숫자로 입력하세요.")
		doc.kr_resident_number = digits(value)


def resident_numbers(employees):
	numbers = {name: secret("Employee", name, "kr_resident_number") for name in employees}
	missing = [name for name, value in numbers.items() if not is_resident_number(value)]
	if missing:
		names = frappe.get_all("Employee", {"name": ("in", missing)}, pluck="employee_name")
		frappe.throw(f"직원 문서의 '한국 급여'에 주민등록번호를 입력하세요: {', '.join(names)}")
	return numbers


def filer(company):
	"""회사의 신고 정보입니다. 빠진 칸이 있으면 알려 줍니다."""
	doc = frappe.get_doc("Company", company)
	info = frappe._dict(
		tax_id=digits(doc.tax_id), number=secret("Company", company, "kr_filing_number"), name=doc.company_name, ceo=doc.kr_ceo_name,
		office=digits(doc.kr_tax_office), hometax=doc.kr_hometax_id, department=doc.kr_filing_department, person=doc.kr_filing_person, phone=doc.kr_filing_phone,
	)  # fmt: skip
	labels = {
		"tax_id": "사업자등록번호", "ceo": "대표자명", "number": "법인등록번호", "office": "관할 세무서 코드", "hometax": "홈택스 아이디",
		"department": "신고 담당 부서", "person": "신고 담당자", "phone": "담당자 전화번호",
	}  # fmt: skip
	wrong = [label for key, label in labels.items() if not info[key]]
	wrong += [label for key, label, size in (("tax_id", "사업자등록번호(10자리)", 10), ("number", "법인등록번호(13자리)", 13), ("office", "관할 세무서 코드(3자리)", 3)) if info[key] and len(info[key]) != size]
	if len(info.tax_id) == 10 and not is_valid(info.tax_id):
		wrong.append("사업자등록번호(검증 숫자가 맞지 않음)")
	if wrong:
		frappe.throw(f"회사 문서에서 신고 정보를 확인하세요: {', '.join(wrong)}")
	# 사업자등록번호 가운데 두 자리가 80번대면 법인입니다. 개인으로 보는 단체(80, 89)는 개인으로 신고합니다.
	info.corporate = 81 <= cint(info.tax_id[3:5]) <= 88
	return info


# 원천징수이행상황신고서


def withholding_file(doc):
	if not doc.rows:
		frappe.throw(f"{doc.month}에 지급한 {doc.attribution} 귀속 급여가 없습니다.")
	doc.check_current()
	info, today = filer(doc.company), getdate(nowdate())
	paid, attributed = doc.month.replace("-", ""), doc.attribution.replace("-", "")
	due = getdate(add_months(f"{doc.month}-01", 1)).strftime("%Y%m")
	codes = {row.code for row in doc.rows}
	header = record(
		400, b"21", b"C103900", text(info.tax_id, 13), b"14", b"01", b"01", b"F01", text(attributed, 6), text(paid, 6), text(due, 6),
		text(info.hometax, 20), b"FF001", text("", 10), text("", 30), text("", 6), text("", 14), text(info.name, 30), text("", 70), text(info.phone, 14),
		text("", 50), text(info.ceo, 30), b"01", b"Y" if "A04" in codes else b"N", b"N" * 7, text("", 3), text("", 20), text(today.strftime(DATE), 8), b"9000",
	)  # fmt: skip
	adjust = record(
		200, b"22", b"C103900", number(doc.prior_refund, 15), number(0, 15), number(doc.prior_refund, 15), number(doc.refund, 15), number(0, 15),
		number(0, 15), number(0, 15), number(doc.prior_refund + doc.refund, 15), number(doc.adjusted, 15), number(doc.carry_over, 15), number(0, 15), number(0, 15),
	)  # fmt: skip
	line = lambda code, r, people, paid_amount: record(  # noqa: E731
		150, b"23", b"C103900", text(code, 3), number(people, 15), number(paid_amount, 15), number(r.tax, 15), number(0, 15), number(0, 15),
		number(r.adjusted, 15), number(r.payable, 15), number(0, 15),
	)  # fmt: skip
	lines = []
	for row in doc.rows:
		lines.append(line(row.code, row, row.people, row.paid))
		if row.code == "A04" and row.tax:  # 분납하지 않으므로 전액이 납부금액(A06)입니다.
			lines.append(line("A06", row, 0, 0))
	return f"{today.strftime(DATE)}C103900.01", b"".join(r + b"\r\n" for r in (header, adjust, *lines))


# 간이지급명세서


def _statement_slips(doc, kind):
	"""지급월에 신고할 급여명세서입니다. 전년도 근로소득을 해를 넘겨 지급하면 전년도 12월 지급으로 봅니다(소득세법 제164조의3)."""
	first = getdate(f"{doc.month}-01")
	last = add_months(first, 13) if first.month == 12 else get_last_day(first)
	slips = frappe.get_all(
		"Salary Slip",
		{"company": doc.company, "docstatus": 1, "kr_income_type": kind, "posting_date": ("between", (first, last))},
		["name", "employee", "employee_name", "start_date", "end_date", "posting_date", "kr_taxable_pay", "kr_bonus_pay", "kr_business_code"],
		order_by="employee, start_date",
	)

	def month(slip):
		worked, paid = payroll.attributed_month(slip), getdate(slip.posting_date).strftime("%Y-%m")
		return f"{worked[:4]}-12" if kind == payroll.EMPLOYEE_TAX and worked[:4] < paid[:4] else paid

	slips = [s for s in slips if month(s) == doc.month]
	if not slips:
		frappe.throw(f"{doc.month}에 지급한 {kind} 급여명세서가 없습니다.")
	return slips


def _submitter(info, code, size, count=1):
	return record(
		size, b"A", code, text(info.office, 3), text(nowdate().replace("-", ""), 8), b"2" if info.corporate else b"3", text("", 6), text(info.hometax, 20), b"9000",
		text(info.tax_id, 10), text(info.name, 30), text(info.department, 30), text(info.person, 30), text(info.phone, 15), number(count, 5),
	)  # fmt: skip


def _file_name(prefix, info):
	return f"{prefix}{info.tax_id[:7]}.{info.tax_id[7:]}"


def wage_statement_file(doc):
	if doc.month < "2027-01":
		frappe.throw("간이지급명세서(근로소득) 파일은 매월 제출로 바뀐 2027년 1월 지급분부터 만들 수 있습니다.")
	info, slips = filer(doc.company), _statement_slips(doc, payroll.EMPLOYEE_TAX)
	names = list({s.employee for s in slips})
	employees = {e.name: e for e in frappe.get_all("Employee", {"name": ("in", names)}, ["name", "date_of_joining", "relieving_date"])}
	numbers, people = resident_numbers({s.employee for s in slips}), {}
	for slip in slips:
		employee, row = employees[slip.employee], people.setdefault(slip.employee, frappe._dict(name=slip.employee_name, pay=0, start=None, end=None))
		row.start = min(filter(None, (row.start, max(getdate(slip.start_date), getdate(employee.date_of_joining), date(int(doc.month[:4]), 1, 1)))))
		row.end = max(filter(None, (row.end, min(getdate(slip.end_date), getdate(employee.relieving_date or slip.end_date)))))
		row.left = employee.relieving_date and getdate(employee.relieving_date) <= getdate(slip.end_date) and getdate(employee.relieving_date)
		row.pay += flt(slip.kr_taxable_pay) + flt(slip.kr_bonus_pay)
	year, month = doc.month.split("-")
	total = sum(int(p.pay) for p in people.values())
	lines = [
		_submitter(info, b"77", 190),
		record(
			190, b"B", b"77", text(info.office, 3), number(1, 6), text(info.name, 40), text(info.ceo, 30), text(info.tax_id, 10), text(info.number, 13), text(year, 4),
			b"1" if int(month) <= 6 else b"2", number(len(people), 10), number(total, 13), number(0, 13), text(month, 2),
		),
	]  # fmt: skip
	for i, (employee, p) in enumerate(people.items(), 1):
		foreigner = numbers[employee][6] in "5678"
		lines.append(
			record(
				190, b"C", b"77", text(info.office, 3), number(i, 7), text(info.tax_id, 10), text(numbers[employee], 13), text(p.name, 30), text("", 20), b"9" if foreigner else b"1",
				b"1", text("", 2), text(p.start.strftime(DATE), 8), text(p.end.strftime(DATE), 8), number(p.pay, 13), number(0, 13), text(p.left.strftime(DATE) if p.left else "", 8),
			)
		)  # fmt: skip
	return _file_name("SC", info), b"".join(line + b"\r\n" for line in lines)


def freelancer_statement_file(doc):
	info, slips = filer(doc.company), _statement_slips(doc, payroll.FREELANCER)
	numbers, groups = resident_numbers({s.employee for s in slips}), {}
	year, month = doc.month.split("-")
	for slip in slips:  # 소득자, 귀속연월, 업종이 같으면 한 건으로 합칩니다.
		code = (slip.kr_business_code or "940909")[:6]
		row = groups.setdefault((slip.employee, payroll.attributed_month(slip), code), frappe._dict(name=slip.employee_name, pay=0, tax=0, local=0))
		row.rate = payroll.freelancer_rate(slip.posting_date, code)
		row.pay += int(flt(slip.kr_taxable_pay) + flt(slip.kr_bonus_pay))
		taxes = {"parent": slip.name, "parentfield": "deductions", "salary_component": ("in", (payroll.INCOME_TAX, payroll.LOCAL_TAX))}
		for detail in frappe.get_all("Salary Detail", taxes, ["salary_component", "amount"]):
			row["tax" if detail.salary_component == payroll.INCOME_TAX else "local"] += flt(detail.amount)
	lines, total = [], sum(row.pay for row in groups.values())
	for i, ((employee, worked, code), row) in enumerate(groups.items(), 1):
		number_ = numbers[employee]
		lines.append(
			record(
				170, b"C", b"50", text(info.office, 3), number(i, 7), text(info.tax_id, 10), text(code, 6), text(row.name, 30), text(number_, 13),
				b"9" if number_[6] in "5678" else b"1", text("", 6), text(worked[:4], 4), text("", 4), number(row.pay, 13), number(row.rate, 2),
				number(row.tax, 13), number(row.local, 13), text(worked[5:], 2),
			)
		)  # fmt: skip
	head = record(
		170, b"B", b"50", text(info.office, 3), number(1, 6), text(info.name, 40), text("", 30), text(info.tax_id, 10), text("", 13), text(year, 4),
		b"1" if int(month) <= 6 else b"2", number(len(lines), 10), number(total, 13), text(month, 2),
	)  # fmt: skip
	return _file_name("SF", info), b"".join(line + b"\r\n" for line in (_submitter(info, b"50", 170), head, *lines))


# 퇴직소득 지급명세서


def severance_statement_file(doc, year):
	"""한 해 동안 퇴직한 직원의 퇴직소득 지급명세서입니다. 중간정산 합산과 임원 퇴직금은 다루지 않습니다."""
	info = filer(doc.company)
	records = frappe.get_all(
		"Korea Severance Pay", {"company": doc.company, "docstatus": 1, "last_day": ("between", (f"{year}-01-01", f"{year}-12-31"))}, ["*"], order_by="last_day, name"
	)
	if not records:
		frappe.throw(f"{year}년에 퇴직해 확정한 퇴직금 문서가 없습니다.")
	if missing := [r.employee_name for r in records if not r.reason]:
		frappe.throw(f"퇴직금 문서에서 퇴직 사유를 고르세요: {', '.join(missing)}")
	numbers = resident_numbers({r.employee for r in records})
	signed = lambda value: (b"1" if value < 0 else b"0") + number(abs(value), 11)  # noqa: E731
	head = lambda code, size: record(size, code, b"25", text(info.office, 3))  # noqa: E731
	people, paid_total, tax_total, deferred_total, withheld_total, local_total = [], 0, 0, 0, 0, 0

	for i, r in enumerate(records, 1):
		start, end, paid_on = getdate(r.start_date), getdate(r.last_day), getdate(r.posting_date)
		pay, irp = int(flt(r.severance_pay)), int(flt(r.irp_amount))
		months, steps = severance.service_months(start, end), severance.tax_steps(pay, r.tax_years)
		tax = steps["tax"]
		deferred = tax * irp // pay
		withheld, withheld_local = int(flt(r.income_tax)), int(flt(r.local_tax))
		local, deferred_local = tax // 10, deferred // 10
		day = lambda value: text(value.strftime(DATE), 8)  # noqa: E731
		none, no_date, amount = number(0, 11), number(0, 8), lambda value: number(value, 11)  # noqa: E731
		people.append(
			record(
				900, head(b"C", 6), number(i, 6), text(info.tax_id, 10), b"1", b"1", b"9" if numbers[r.employee][6] in "5678" else b"1", b"2", text("", 2), text(r.employee_name, 30),
				text(numbers[r.employee], 13), b"2", no_date, none, day(max(start, date(end.year, 1, 1))), day(end), text(r.reason[:1], 1),
				# 중간지급 등: 없음
				text("", 40), text("", 10), none, none, none, b"2",
				# 최종 근무처와 정산
				text(info.name, 40), text(info.tax_id, 10), amount(pay), none, amount(pay), amount(pay), none, amount(pay),
				# 근속연수: 중간지급, 최종, 정산
				no_date * 4, number(0, 4) * 5,
				day(start), day(start), day(end), day(paid_on), number(months, 4), number(0, 4) * 3, number(r.tax_years, 4),
				no_date, day(start), day(end), no_date, number(months, 4), number(0, 4) * 3, number(r.tax_years, 4),
				# 과세표준과 세액
				amount(pay), amount(steps["service_deduction"]), amount(steps["converted"]), amount(steps["converted_deduction"]), amount(steps["base"]),
				amount(steps["converted_tax"]), amount(tax), none, none, signed(tax),
				# 이연퇴직소득세
				signed(tax if irp else 0), amount(irp), amount(pay if irp else 0), amount(deferred),
				# 신고대상세액, 이연, 기납부, 차감원천징수
				signed(tax), signed(local), signed(0), signed(tax + local), amount(deferred), amount(deferred_local), none, amount(deferred + deferred_local), none * 4,
				signed(withheld), signed(withheld_local), signed(0), signed(withheld + withheld_local), b"2",
			)
		)  # fmt: skip
		if irp:
			if not (r.irp_provider and is_valid(digits(r.irp_provider_tax_id)) and r.irp_account):
				frappe.throw(f"{r.employee_name}의 퇴직금 문서에서 IRP 금융회사, 사업자등록번호, 계좌번호를 확인하세요.")
			people.append(
				record(
					900, head(b"D", 6), number(i, 6), text(info.tax_id, 10), text("", 50), text(numbers[r.employee], 13), number(1, 2), text(r.irp_provider, 30),
					text(digits(r.irp_provider_tax_id), 10), text(digits(r.irp_account), 20), day(getdate(r.irp_date or paid_on)), amount(irp),
				)
			)  # fmt: skip
		paid_total += pay
		deferred_total += deferred
		tax_total += tax
		withheld_total += withheld
		local_total += withheld_local

	wide = lambda value: (b"1" if value < 0 else b"0") + number(abs(value), 13)  # noqa: E731
	lines = [
		record(
			900, head(b"A", 6), text(nowdate().replace("-", ""), 8), b"2" if info.corporate else b"3", text("", 6), text(info.hometax, 20), b"9000", text(info.tax_id, 10),
			text(info.name, 40), text(info.department, 30), text(info.person, 30), text(info.phone, 15), number(1, 5), b"101",
		),
		record(
			900, head(b"B", 6), number(1, 6), text(info.tax_id, 10), text(info.name, 40), text(info.ceo, 30), text(info.number, 13), b"1", number(len(records), 7), text("", 7),
			number(paid_total, 14), wide(tax_total), number(deferred_total, 13), number(0, 13), wide(withheld_total), wide(local_total), wide(0), wide(withheld_total + local_total),
		),
		*people,
	]  # fmt: skip
	return _file_name("EA", info), b"".join(line + b"\r\n" for line in lines)


# 4대보험 자격 취득과 상실

JOINED = {
	"연금": ["성명", "영문성명", "주민등록번호", "국적", "체류자격", "대표자여부", "소득월액", "취득월 납부여부", "취득부호", "자격취득일", "특수직종", "직역연금부호"],
	"건강": ["성명", "영문성명", "주민등록번호", "국적", "체류자격", "대표자여부", "보수월액", "취득부호", "자격취득일", "보험료 감면부호", "회계부호", "직종"],
	"고용": ["성명", "영문성명", "주민등록번호", "국적", "체류자격", "대표자여부", "자격취득일", "직종", "주 소정근로시간", "계약직여부", "계약직 종료년월", "월평균보수", "보험료부과 구분부호", "보험료부과 구분사유"],
}  # fmt: skip
LEFT = {
	"연금": ["성명", "주민등록번호", "전화번호", "상실일", "상실부호", "초일취득, 당월상실자 납부여부"],
	"건강": ["성명", "주민등록번호", "전화번호", "상실일", "상실부호", "당해년도 보수총액", "당해연도 산정월수", "전년도 보수총액", "전년도 산정월수"],
	"고용": ["성명", "주민등록번호", "전화번호", "상실사유", "구체적 상실사유", "상실일", "해당연도 보수총액", "전년도 보수총액"],
}  # fmt: skip
JOINED["산재"], LEFT["산재"] = JOINED["고용"], LEFT["고용"]
EXEMPT = {"연금": "kr_no_pension", "건강": "kr_no_health", "고용": "kr_no_employment", "산재": "kr_no_accident"}
NOTICE = "파일신고 자료는 아래 서식을 유지하고 4째 줄부터 작성합니다."


def _monthly_pay(employee, date):
	"""신고할 월 보수입니다. 공단에 신고할 금액을 정해 두었으면 그 금액, 없으면 급여 체계의 월 과세 급여입니다."""
	from hrms.payroll.doctype.salary_structure.salary_structure import make_salary_slip

	filters = {"employee": employee, "docstatus": 1, "from_date": ("<=", get_last_day(date))}
	structure = frappe.db.get_value("Salary Structure Assignment", filters, "salary_structure", order_by="from_date desc")
	if not structure:
		frappe.throw(f"{employee}에게 배정한 급여 체계가 없어 월 보수를 계산할 수 없습니다.")
	return payroll.monthly_taxable_pay(make_salary_slip(structure, employee=employee, posting_date=get_last_day(date), for_preview=1))


def _yearly_pay(employee, year):
	period = ("between", (f"{year}-01-01", f"{year}-12-31"))
	filters = {"employee": employee, "docstatus": 1, "kr_income_type": payroll.EMPLOYEE_TAX, "end_date": period}
	slips = frappe.get_all("Salary Slip", filters, ["end_date", "kr_taxable_pay", "kr_bonus_pay"])
	return sum(flt(s.kr_taxable_pay) + flt(s.kr_bonus_pay) for s in slips), len({getdate(s.end_date).month for s in slips})


def _pays_first_month(employee):
	return "1" if getdate(employee.date_of_joining).day == 1 or employee.kr_pension_from_join else "2"


def _reports_work(employee):
	"""고용보험이나 산재보험을 신고하는 직원인지 봅니다."""
	return not (employee.kr_no_employment and employee.kr_no_accident)


def insurance_files(doc):
	"""월 중에 입사하고 퇴사한 직원의 취득·상실 신고 엑셀을 보험별로 만들어 묶습니다."""
	first = getdate(f"{doc.month}-01")
	period = ("between", (first, get_last_day(first)))
	fields = [
		"name", "employee_name", "date_of_joining", "relieving_date", "cell_number", "contract_end_date", "kr_pension_base", "kr_health_base", "kr_pension_from_join",
		"kr_pension_continued", "date_of_birth", "kr_is_ceo", "kr_job_code", "kr_weekly_hours", "kr_leave_code", *EXEMPT.values(),
	]  # fmt: skip
	base = {"company": doc.company, "kr_income_type": payroll.EMPLOYEE_TAX}
	joined = frappe.get_all("Employee", {**base, "date_of_joining": period}, fields, order_by="date_of_joining, name")
	left = frappe.get_all("Employee", {**base, "relieving_date": period}, fields, order_by="relieving_date, name")
	if not joined and not left:
		frappe.throw(f"{doc.month}에 입사하거나 퇴사한 직원이 없습니다.")
	numbers, files = resident_numbers({e.name for e in (*joined, *left)}), {}
	if missing := [e.employee_name for e in joined if not digits(e.kr_job_code) and _reports_work(e)]:
		frappe.throw(f"고용·산재보험 취득 신고에 쓸 직종 코드(3자리)를 직원 문서에 입력하세요: {', '.join(missing)}")
	if missing := [e.employee_name for e in left if not e.kr_leave_code and _reports_work(e)]:
		frappe.throw(f"상실사유를 직원 문서에 입력하세요: {', '.join(missing)}")
	last_slip = lambda e: {"employee": e.name, "docstatus": 1, "start_date": ("<=", e.relieving_date), "end_date": (">=", e.relieving_date)}  # noqa: E731
	if missing := [e.employee_name for e in left if not frappe.db.exists("Salary Slip", last_slip(e))]:
		frappe.throw(f"상실 신고에 보수총액이 필요합니다. 퇴사한 달의 급여명세서를 확정하세요: {', '.join(missing)}")
	for e in (*joined, *left):  # 60세가 지나 이미 자격을 잃었으면 국민연금은 신고하지 않습니다.
		e.kr_no_pension = e.kr_no_pension or payroll.is_pension_ended(e, first)
	if foreigners := [e.employee_name for e in joined if numbers[e.name][6] in "5678"]:
		frappe.msgprint(f"외국인 직원의 영문성명, 국적, 체류자격은 엑셀 파일에 직접 적으세요: {', '.join(foreigners)}")
	money = lambda value: str(int(flt(value))).zfill(10)  # noqa: E731

	for e in joined:
		day, foreigner = getdate(e.date_of_joining), numbers[e.name][6] in "5678"
		pay, ceo = _monthly_pay(e.name, day), "1" if e.kr_is_ceo else "2"
		person = [e.employee_name.replace(" ", ""), "", numbers[e.name], "" if foreigner else "100", "", ceo]
		work = [day.strftime(DATE), digits(e.kr_job_code)[:3], str(int(flt(e.kr_weekly_hours) or 40)).zfill(2), "1" if e.contract_end_date else "2"]
		work += [getdate(e.contract_end_date).strftime("%Y%m") if e.contract_end_date else "", money(pay), "", ""]
		rows = {
			"연금": [*person, money(e.kr_pension_base or pay), _pays_first_month(e), "01", day.strftime(DATE), "0", "0"],
			"건강": [*person, money(e.kr_health_base or pay), "00", day.strftime(DATE), "", "", ""],
			"고용": [*person, *work], "산재": [*person, *work],
		}  # fmt: skip
		for name, row in rows.items():
			if not e[EXEMPT[name]]:
				files.setdefault((name, "취득"), []).append(row)

	for e in left:
		# 상실일은 마지막 근무일의 다음 날입니다.
		lost, code = getdate(add_days(e.relieving_date, 1)).strftime(DATE), (e.kr_leave_code or " ").split(" ", 1)
		year = getdate(e.relieving_date).year
		(pay, months), (last_pay, last_months) = _yearly_pay(e.name, year), _yearly_pay(e.name, year - 1)
		# 전년도 보수총액은 아직 신고하지 않은 1~2월 퇴사자만 적습니다.
		last = [money(last_pay), str(last_months).zfill(2)] if getdate(e.relieving_date).month <= 2 and last_months else ["", ""]
		same_month = getdate(e.date_of_joining).strftime("%Y-%m") == doc.month
		person = [e.employee_name.replace(" ", ""), numbers[e.name], local_digits(e.cell_number)]
		work = [code[0], code[1][:20], lost, money(pay), last[0]]
		rows = {
			"연금": [*person, lost, "03", _pays_first_month(e) if same_month else "1"],
			"건강": [*person, lost, "01", money(pay), str(months).zfill(2), *last],
			"고용": [*person, *work], "산재": [*person, *work],
		}  # fmt: skip
		for name, row in rows.items():
			if not e[EXEMPT[name]]:
				files.setdefault((name, "상실"), []).append(row)

	out = io.BytesIO()
	with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
		for (name, kind), rows in files.items():
			archive.writestr(f"{name}보험_자격{kind}신고_{doc.month}.xlsx", _workbook(f"★  {name}보험 - 자격{kind}신고서", (JOINED if kind == "취득" else LEFT)[name], rows))
	return f"4대보험_취득상실_{doc.month}.zip", out.getvalue()


def _workbook(title, columns, rows):
	from openpyxl import Workbook

	book = Workbook()
	sheet = book.active
	for row in ([NOTICE], [title], columns, *rows):
		sheet.append(row)
	for cells in sheet.iter_rows(min_row=4):
		for cell in cells:
			cell.number_format = "@"  # 앞자리 0이 사라지지 않게 문자로 저장합니다.
	out = io.BytesIO()
	book.save(out)
	return out.getvalue()


KINDS = {
	"withholding": ("원천징수이행상황신고서", withholding_file),
	"wage": ("간이지급명세서(근로소득)", wage_statement_file),
	"freelancer": ("간이지급명세서(사업소득)", freelancer_statement_file),
	"insurance": ("4대보험 취득·상실 신고", insurance_files),
	"severance": ("퇴직소득 지급명세서", severance_statement_file),
}


@frappe.whitelist(methods=["POST"])
def make_file(name: str, kind: str, year: int | None = None):
	"""신고 파일을 만들어 돌려줍니다. 주민등록번호가 들어 있어 서버에는 저장하지 않고, 만든 기록만 남깁니다."""
	frappe.only_for(("HR Manager", "System Manager"))
	doc = frappe.get_doc("Korea Payroll Filing", name)
	doc.check_permission("write")
	label, build = KINDS[kind]
	file_name, content = build(doc, cint(year)) if kind == "severance" else build(doc)
	doc.add_comment("Info", f"{label} 파일을 만들었습니다: {file_name}")
	return {"file_name": file_name, "content": base64.b64encode(content).decode()}
