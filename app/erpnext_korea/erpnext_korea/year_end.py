"""근로소득 연말정산 세액을 계산합니다. 기준은 국세청 '2026년 연말정산 신고안내'(2026년 귀속)입니다.

외국인 단일세율, 외국납부세액공제, 투자조합 출자 공제, 이월 기부금은 직접 계산한 금액을 '그 밖의 공제' 칸에 넣습니다.
"""

from frappe.utils import cint, flt, getdate

from erpnext_korea.severance import basic_tax

SELF, SPOUSE, PARENT, CHILD, GRANDCHILD, SIBLING, FOSTER, WELFARE = (
	"본인", "배우자", "직계존속", "자녀", "손자녀", "형제자매", "위탁아동", "기초생활수급자",
)  # fmt: skip
MAN = 10_000
EARNED = ((100_000_000, 14_750_000, 0.02), (45_000_000, 12_000_000, 0.05), (15_000_000, 7_500_000, 0.15), (5_000_000, 3_500_000, 0.40), (0, 0, 0.70))
EDUCATION_LIMITS = {"취학 전 아동, 초·중·고등학생": 300 * MAN, "대학생": 900 * MAN, "본인": None, "장애인 특수교육": None}
BIRTH_CREDITS = {"첫째": 30 * MAN, "둘째": 50 * MAN, "셋째 이상": 70 * MAN}


def won(amount):
	"""소수점 이하를 버립니다."""
	return int(flt(amount, 4))


def earned_income_deduction(gross):
	base, fixed, rate = next(row for row in EARNED if gross > row[0] or not row[0])
	return min(won(fixed + (gross - base) * rate), 2000 * MAN)


def is_dependent(person, year):
	"""기본공제 대상인지 판정합니다. 해당 과세기간에 그 나이인 날이 하루라도 있으면 나이 요건을 갖춘 것으로 봅니다."""
	relation = person.relation
	if relation == SELF:
		return True
	if person.income_exceeded or person.no_deduction:
		return False
	if relation in (SPOUSE, FOSTER, WELFARE) or person.disabled:
		return True
	age = year - getdate(person.birth_date).year
	return {PARENT: age >= 60, SIBLING: age <= 20 or age >= 60}.get(relation, age <= 20)


def personal_deductions(d, people, income=0):
	total = sum(150 + (100 if d.year - getdate(p.birth_date).year >= 70 else 0) + (200 if p.disabled else 0) for p in people)
	return (total + (100 if d.single_parent else 50 if d.woman_deduction and income <= 3000 * MAN else 0)) * MAN


def card_deduction(d, gross, children):
	credit, debit = flt(d.card_credit), flt(d.card_debit)
	culture, culture_credit = flt(d.card_culture), flt(d.card_culture_credit)
	high = gross > 7000 * MAN
	if high:  # 총급여 7,000만원 초과자의 문화체육 사용분은 결제수단별 사용액에 넣습니다.
		credit, debit, culture = credit + culture_credit, debit + culture, 0
	else:
		culture += culture_credit
	market, transit = flt(d.card_market), flt(d.card_transit)
	low, middle = credit, debit + culture
	threshold = gross * 0.25
	if low + middle + market + transit <= threshold:
		return 0
	# 최저 사용금액은 공제율이 낮은 사용분부터 채웁니다.
	from_low = min(threshold, low)
	from_middle = min(threshold - from_low, middle)
	unused = from_low * 0.15 + from_middle * 0.30 + (threshold - from_low - from_middle) * 0.40
	available = low * 0.15 + middle * 0.30 + (market + transit) * 0.40 - unused
	limit = (250 + 25 * min(children, 2) if high else 300 + 50 * min(children, 2)) * MAN
	extra = min(max(available - limit, 0), culture * 0.30 + (market + transit) * 0.40, (200 if high else 300) * MAN)
	return won(min(available, limit) + extra)


def growth_fund_deduction(amount):
	amount = flt(amount)
	return won(min(amount, 3000 * MAN) * 0.4 + min(max(amount - 3000 * MAN, 0), 2000 * MAN) * 0.2 + min(max(amount - 5000 * MAN, 0), 2000 * MAN) * 0.1)


def income_deductions(d, gross, income, children, itemized):
	"""(특별소득공제와 그 밖의 소득공제, 종합한도를 넘어 되돌리는 금액)입니다."""
	insurance = flt(d.health_insurance) + flt(d.employment_insurance) if itemized else 0
	housing_savings = min(flt(d.housing_savings), 300 * MAN) * 0.4 if gross <= 7000 * MAN else 0
	rent_loan = flt(d.rent_loan) * 0.4 if itemized else 0
	housing = min(housing_savings + rent_loan, 400 * MAN)
	if itemized and d.mortgage_interest:
		housing = min(housing + flt(d.mortgage_interest), max(flt(d.mortgage_limit), 400 * MAN))
	small = 0
	if gross <= 8000 * MAN:
		limit = 600 if income <= 4000 * MAN else 500 if income <= 6000 * MAN else 400 if income <= 10000 * MAN else 200
		small = min(flt(d.small_business_fund), limit * MAN)
	capped = housing + small + card_deduction(d, gross, children) + min(flt(d.employee_stock), (1500 if d.venture_stock else 400) * MAN)
	capped += growth_fund_deduction(d.growth_fund) + flt(d.other_capped_deduction)
	free = insurance + min(flt(d.personal_pension) * 0.4, 72 * MAN) + flt(d.other_income_deduction)
	return won(capped + free), won(max(capped - 2500 * MAN, 0))


def earned_income_credit(tax, gross):
	credit = tax * 0.55 if tax <= 130 * MAN else 715_000 + (tax - 130 * MAN) * 0.3
	if gross <= 3300 * MAN:
		limit = 74 * MAN
	elif gross <= 7000 * MAN:
		limit = max(74 * MAN - (gross - 3300 * MAN) * 0.008, 66 * MAN)
	elif gross <= 12000 * MAN:
		limit = max(66 * MAN - (gross - 7000 * MAN) / 2, 50 * MAN)
	else:
		limit = max(50 * MAN - (gross - 12000 * MAN) / 2, 20 * MAN)
	return min(credit, limit)


def child_credit(d, people):
	# 아동수당과 겹치지 않게 2029년까지 나이 기준이 해마다 한 살씩 오르고 2017년생은 빠집니다. 2030년부터 13세 이상입니다.
	born_until = max(2016, d.year - 13)
	n = sum(1 for p in people if p.relation in (CHILD, GRANDCHILD, FOSTER) and getdate(p.birth_date).year <= born_until)
	credit = 0 if not n else 25 * MAN if n == 1 else 55 * MAN + 40 * MAN * (n - 2)
	return credit + sum(BIRTH_CREDITS.get(p.birth_order, 0) for p in people if p.relation == CHILD)


def pension_credit(d, gross):
	savings, retirement, isa = flt(d.pension_savings), flt(d.retirement_pension), flt(d.isa_transfer)
	if d.isa_account == "퇴직연금":
		retirement += isa
	else:
		savings += isa
	base = min(min(savings, 600 * MAN) + retirement, 900 * MAN) + min(isa * 0.1, 300 * MAN)
	return won(base * (0.15 if gross <= 5500 * MAN else 0.12))


def insurance_credit(d):
	return won(min(flt(d.insurance), 100 * MAN) * 0.12 + min(flt(d.insurance_disabled), 100 * MAN) * 0.15)


def supported(d):
	"""의료비와 교육비를 공제받을 수 있는 가족입니다. 다른 사람이 기본공제를 받는 가족은 배우자가 아니면 뺍니다."""
	return [p for p in d.people if p.relation in (SELF, SPOUSE) or not p.no_deduction]


def medical_credit(d, gross):
	"""총급여의 3%를 일반, 본인 등, 미숙아, 난임시술비 순서로 뺀 금액에 공제율을 곱합니다."""
	special = general = 0
	people = supported(d)
	for p in people:
		born = getdate(p.birth_date)
		# 6세 이하는 과세기간 개시일, 65세 이상은 종료일에 판정합니다.
		full = p.relation == SELF or p.disabled or p.severe_illness or d.year - born.year >= 65 or born > getdate(f"{d.year - 7}-01-01")
		special += flt(p.medical) if full else 0
		general += 0 if full else flt(p.medical)
	left = gross * 0.03
	amounts = []
	for amount in (general, special, sum(flt(p.medical_premature) for p in people), sum(flt(p.medical_infertility) for p in people)):
		amounts.append(max(amount - left, 0))
		left = max(left - amount, 0)
	return won(min(amounts[0], 700 * MAN) * 0.15 + amounts[1] * 0.15 + amounts[2] * 0.20 + amounts[3] * 0.30)


def education_credit(d):
	total = 0
	for p in supported(d):
		amount, kind = flt(p.education), "본인" if p.relation == SELF else p.education_type
		if not amount or (p.relation == PARENT and kind != "장애인 특수교육"):
			continue
		limit = EDUCATION_LIMITS.get(kind, 0)
		total += amount if limit is None else min(amount, limit)
	return won(total * 0.15)


def donation_credits(d, income):
	"""(정치자금·고향사랑·우리사주조합, 특례·일반) 기부금 세액공제입니다."""
	left = income
	political = min(flt(d.donation_political), left)
	left -= political
	first = min(political, 10 * MAN)
	credit = won(first * 100 / 110) + won(max(min(political, 3000 * MAN) - first, 0) * 0.15) + won(max(political - 3000 * MAN, 0) * 0.25)

	normal, disaster = flt(d.donation_hometown), flt(d.donation_hometown_disaster)
	hometown = min(normal + disaster, 2000 * MAN, left)
	left -= hometown
	first, second = min(hometown, 10 * MAN), min(max(hometown - 10 * MAN, 0), 10 * MAN)
	over = max(hometown - 20 * MAN, 0)
	over_disaster = min(over, disaster if normal >= 20 * MAN else max(normal + disaster - 20 * MAN, 0))
	credit += won(first * 100 / 110) + won(second * 0.4) + won(over_disaster * 0.3) + won((over - over_disaster) * 0.15)

	special = min(flt(d.donation_special), left)
	left -= special
	stock = min(flt(d.donation_stock_union), left * 0.3)
	left -= stock
	other, church = flt(d.donation_general), flt(d.donation_religious)
	limit = left * 0.1 + min(left * 0.2, other) if church else left * 0.3
	general = min(other + church, limit)
	# 1,000만원까지 15%, 넘는 금액은 30%입니다. 특례, 우리사주조합, 일반 순서로 채웁니다.
	rate = lambda upto: min(upto, 1000 * MAN) * 0.15 + max(upto - 1000 * MAN, 0) * 0.3  # noqa: E731
	for_stock = rate(special + stock) - rate(special)
	return credit + won(for_stock), won(rate(special + stock + general) - for_stock)


def rent_credit(d, gross):
	return 0 if gross > 8000 * MAN else won(min(flt(d.monthly_rent), 1000 * MAN) * (0.17 if gross <= 5500 * MAN else 0.15))


def _calculate(d, itemized):
	gross, people = flt(d.gross), [p for p in d.people if is_dependent(p, d.year)]
	children = sum(1 for p in people if p.relation in (CHILD, GRANDCHILD, FOSTER))
	income = gross - earned_income_deduction(gross)
	personal, pension = personal_deductions(d, people, income), won(d.pension)
	deductions, returned = income_deductions(d, gross, income, children, itemized)
	base = max(income - personal - pension - deductions + returned, 0)
	tax = won(basic_tax(base))

	reduction = 0
	if cint(d.sme_rate) and gross:
		reduction = min(won(tax * min(flt(d.sme_pay), gross) / gross * cint(d.sme_rate) / 100), 200 * MAN, tax)
	political, donation = donation_credits(d, income)
	# 국세청 안내의 적용 순서입니다. 앞에서부터 산출세액이 남은 만큼만 공제합니다.
	steps = {
		"sme_reduction": reduction,
		"earned_credit": won(earned_income_credit(tax, gross) * (1 - reduction / tax)) if tax else 0,
		"marriage_credit": 50 * MAN if d.married and d.year <= 2026 else 0,
		"child_credit": child_credit(d, people),
		"insurance_credit": insurance_credit(d) if itemized else 0,
		"medical_credit": medical_credit(d, gross) if itemized else 0,
		"education_credit": education_credit(d) if itemized else 0,
		"political": political,
		"standard_credit": 0 if itemized else 13 * MAN,
		"rent_credit": rent_credit(d, gross) if itemized else 0,
		"donation": donation if itemized else 0,
		"other_credit": won(d.other_tax_credit),
		"pension_credit": pension_credit(d, gross),
	}
	left, credits = tax, {}
	for name, amount in steps.items():
		credits[name] = min(amount, left)
		left -= credits[name]
	credits["donation_credit"] = credits.pop("political") + credits.pop("donation")
	return {
		"earned_income": income, "personal_deduction": personal, "pension_deduction": pension, "other_deduction": deductions - returned,
		"tax_base": base, "calculated_tax": tax, **credits, "final_tax": left,
	}  # fmt: skip


def settle(d):
	"""항목별 공제와 표준세액공제(13만원) 가운데 세금이 적은 쪽으로 계산합니다."""
	return min(_calculate(d, True), _calculate(d, False), key=lambda r: r["final_tax"])
