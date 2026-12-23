"""자릿수와 순서는 국세청 전산매체 제출요령과 전자신고파일설명서의 누적 길이로 확인합니다."""

import base64
import io
import unittest
import zipfile

import frappe

from erpnext_korea import filing, payroll, severance
from erpnext_korea.tests import test_payroll as base

COMPANY_INFO = {
	"tax_id": "9998100000", "kr_ceo_name": "김대표", "kr_tax_office": "124", "kr_hometax_id": "hometax1", "kr_filing_number": "9999990000000",
	"kr_filing_department": "인사팀", "kr_filing_person": "박담당", "kr_filing_phone": "02-1234-5678",
}  # fmt: skip


class TestRecords(unittest.TestCase):
	def test_fields(self):
		self.assertEqual(filing.text("한빛상사", 10), "한빛상사".encode("cp949") + b"  ")
		self.assertEqual(filing.text("가나다", 5), "가나".encode("cp949") + b" ")  # 글자 가운데에서 자르지 않습니다.
		self.assertEqual((filing.number(123456, 13), filing.number(-100, 6)), (b"0000000123456", b"-00100"))
		with self.assertRaises(frappe.ValidationError):
			filing.number(10**6, 6)

	def test_resident_number(self):
		self.assertTrue(all(filing.is_resident_number(n) for n in ("9002281234567", "0402293234567", "9501015234567")))
		self.assertFalse(any(filing.is_resident_number(n) for n in ("9002301234567", "0302293234567", "900101123456", "9001019234567", "")))


class TestFiling(unittest.TestCase):
	employee, slip, add, bonus, amounts = (getattr(base.TestSalarySlip, n) for n in ("employee", "slip", "add", "bonus", "amounts"))

	@classmethod
	def setUpClass(cls):
		base.TestSalarySlip.setUpClass.__func__(cls)
		cls.company = frappe.get_doc("Company", base.COMPANY)
		cls.company.update(COMPANY_INFO)
		cls.company.save()

	def file(self, doc, kind):
		result = filing.make_file(doc.name, kind)
		return result["file_name"], base64.b64decode(result["content"])

	def filing(self, month, attribution=None, **values):
		return frappe.get_doc(doctype="Korea Payroll Filing", company=base.COMPANY, month=month, attribution=attribution or month, **values).insert()

	def test_month(self):
		worker = self.employee("마근로", kr_resident_number="900101-1234567")
		leaver = self.employee("성퇴사", kr_resident_number="0402293234567", kr_leave_code="11 개인사정으로 인한 자진퇴사", cell_number="010-0000-0000")
		freelancer = self.employee("이외주", kr_income_type=payroll.FREELANCER, kr_resident_number="8505052234567", kr_business_code="940926 소프트웨어프리랜서")
		self.assertNotIn("9001011234567", str(frappe.db.get_value("Employee", worker, "*", as_dict=True)))  # 암호화해 따로 저장합니다.
		slips = [self.slip(e, "2027-04-01", "2027-04-30") for e in (worker, leaver, freelancer)]
		for slip in slips:
			slip.submit()
		frappe.db.set_value("Employee", leaver, {"relieving_date": "2027-04-30", "status": "Left"})

		doc = self.filing("2027-04", prior_refund=50_000, manual_prior=1)
		taxes = [self.amounts(s)["소득세"] for s in slips]
		self.assertEqual((doc.adjusted, doc.carry_over, doc.payable), (50_000, 0, sum(taxes) - 50_000))
		name, content = self.file(doc, "withholding")
		lines = content.split(b"\r\n")
		self.assertTrue(name.endswith("C103900.01"))
		self.assertEqual([len(x) for x in lines], [400, 200, 150, 150, 150, 150, 150, 0])
		head = lines[0]
		self.assertEqual((head[:9], head[9:22], head[22:31], head[31:49]), (b"21C103900", b"9998100000   ", b"140101F01", b"202704202704202705"))
		self.assertEqual((head[69:74], head[134:142].decode("cp949"), head[328:338], head[369:373]), (b"FF001", "급여시험", b"01NNNNNNNN", b"9000"))
		self.assertEqual((lines[1][9:24], lines[1][114:129], lines[1][129:144], lines[1][144:159]), (b"%015d" % 50_000, b"%015d" % 50_000, b"%015d" % 50_000, b"0" * 15))
		self.assertEqual([x[9:12] for x in lines[2:7]], [b"A01", b"A10", b"A25", b"A30", b"A99"])
		a10 = lines[3]
		self.assertEqual((int(a10[12:27]), int(a10[27:42]), int(a10[42:57]), int(a10[87:102]), int(a10[102:117])), (2, 6_500_000, sum(taxes[:2]), 50_000, sum(taxes[:2]) - 50_000))

		name, content = self.file(doc, "wage")
		a, b, *people, end = content.split(b"\r\n")
		self.assertEqual((name, {len(x) for x in (a, b, *people)}, len(people), end), ("SC9998100.000", {190}, 2, b""))
		self.assertEqual((a[:6], a[14:15], a[160:165]), (b"A77124", b"2", b"00001"))
		self.assertEqual((b[92:105], b[105:110], b[110:120], b[120:133], b[146:148]), (b"9999990000000", b"20271", b"0000000002", b"%013d" % 6_100_000, b"04"))
		first, last = sorted(people, key=lambda x: x[36:42] != "마근로".encode("cp949"))
		self.assertEqual((first[23:36], first[86:88], first[90:106], first[106:119], first[132:140]), (b"9001011234567", b"11", b"2027040120270430", b"%013d" % 3_050_000, b" " * 8))
		self.assertEqual(last[132:140], b"20270430")

		name, content = self.file(doc, "freelancer")
		_, b, c, end = content.split(b"\r\n")
		self.assertEqual((name, len(b), len(c), b[133:135]), ("SF9998100.000", 170, 170, b"04"))
		self.assertEqual((c[23:29], c[59:72], c[79:83], c[87:100], c[100:102]), (b"940926", b"8505052234567", b"2027", b"%013d" % 3_250_000, b"02"))
		self.assertEqual((int(c[102:115]), int(c[115:128]), c[128:130]), (65_000, 6_500, b"04"))
		self.assertTrue(frappe.db.exists("Comment", {"reference_name": doc.name, "content": ("like", "%SF9998100.000%")}))

		_, content = self.file(doc, "insurance")
		self.check_insurance(content, "상실", "성퇴사")
		with self.assertRaisesRegex(frappe.ValidationError, "같은 지급연월"):
			self.filing("2027-04")

	def check_insurance(self, content, kind, person):
		from openpyxl import load_workbook

		archive = zipfile.ZipFile(io.BytesIO(content))
		names = [n for n in archive.namelist() if kind in n]
		self.assertEqual(len(names), 4)
		for name in names:
			rows = list(load_workbook(io.BytesIO(archive.read(name))).active.iter_rows(min_row=3, values_only=True))
			self.assertEqual(rows[1][0], person)
			self.assertEqual(len([c for c in rows[0] if c]), len(rows[0]))
		return {n[:2]: list(load_workbook(io.BytesIO(archive.read(n))).active.iter_rows(min_row=4, values_only=True))[0] for n in names}

	def test_changed_slip_blocks_the_file(self):
		first, second = (self.slip(self.employee(n), "2027-07-01", "2027-07-31") for n in ("변하나", "변둘"))
		first.submit()
		second.submit()
		doc = self.filing("2027-07")
		self.file(doc, "withholding")
		second.cancel()
		with self.assertRaisesRegex(frappe.ValidationError, "다시 계산"):
			self.file(doc, "withholding")

	def test_periods_across_the_year(self):
		worker = self.employee("연걸침", joined="2026-01-01", kr_resident_number="9001011234567")
		self.slip(worker, "2026-12-26", "2027-01-25", paid="2027-01-31").submit()
		late = self.employee("늦지급", joined="2026-01-01", kr_resident_number="9001011234567")
		self.slip(late, "2026-08-01", "2026-08-31", paid="2027-01-10").submit()
		self.slip(late, "2026-12-01", "2026-12-31", paid="2027-01-10").submit()
		doc = self.filing("2027-01")
		others = frappe.get_all("Salary Slip", {"company": base.COMPANY, "end_date": "2027-01-31", "docstatus": 1}, pluck="employee")
		for name in others:  # 급여 일괄 처리 시험이 만든 직원
			frappe.get_doc("Employee", name).update({"kr_resident_number": "9001011234567"}).save()
		self.assertEqual(doc.rows[0].people, 1 + len(others))
		people = self.file(doc, "wage")[1].split(b"\r\n")[2:-1]
		self.assertEqual([(p[36:42].decode("cp949"), p[90:106]) for p in people if p[36:42] in ("연걸침".encode("cp949"), "늦지급".encode("cp949"))], [("연걸침", b"2027010120270125")])
		december = [filing._statement_slips(frappe._dict(company=base.COMPANY, month=m), payroll.EMPLOYEE_TAX) for m in ("2026-12",)][0]
		self.assertEqual(len([s for s in december if s.employee == late]), 2)
		slip = lambda end, paid: payroll.paid_month(frappe._dict(end_date=end, posting_date=paid, kr_income_type=payroll.EMPLOYEE_TAX))  # noqa: E731
		self.assertEqual([slip("2026-08-31", "2027-01-10"), slip("2026-12-31", "2027-01-10"), slip("2026-12-31", "2027-04-10")], ["2026-12", "2027-01", "2027-02"])

	def test_freelancer_slips_in_a_month_are_merged(self):
		employee = self.employee("두번지", kr_income_type=payroll.FREELANCER, kr_resident_number="8505052234567")
		for start, end in (("2027-10-01", "2027-10-07"), ("2027-10-08", "2027-10-14")):
			self.slip(employee, start, end).submit()
		_, b, *people, _ = self.file(self.filing("2027-10"), "freelancer")[1].split(b"\r\n")
		self.assertEqual((len(people), int(b[110:120]), int(b[120:133])), (1, 1, int(people[0][87:100])))

	def test_insurance_exceptions(self):
		senior = self.employee("육십일", joined="2027-11-05", kr_resident_number="6601011234567", kr_job_code="026", kr_leave_code="31 정년")
		frappe.db.set_value("Employee", senior, "date_of_birth", "1966-01-01")
		short = self.employee("단기간", joined="2027-11-05", kr_resident_number="9001011234567", kr_job_code="026", kr_leave_code="32 계약만료, 공사종료")
		frappe.db.set_value("Employee", short, {"relieving_date": "2027-11-20"})
		doc = self.filing("2027-11")
		with self.assertRaisesRegex(frappe.ValidationError, "급여명세서를 확정하세요: 단기간"):
			self.file(doc, "insurance")
		self.slip(short, "2027-11-01", "2027-11-30").submit()
		from openpyxl import load_workbook

		archive = zipfile.ZipFile(io.BytesIO(self.file(doc, "insurance")[1]))
		read = lambda name: list(load_workbook(io.BytesIO(archive.read(name))).active.iter_rows(min_row=4, values_only=True))  # noqa: E731
		joined, left = read("연금보험_자격취득신고_2027-11.xlsx"), read("연금보험_자격상실신고_2027-11.xlsx")
		self.assertEqual(([r[0] for r in joined], joined[0][7], left[0][5]), (["단기간"], "2", "2"))
		self.assertEqual(read("건강보험_자격상실신고_2027-11.xlsx")[0][7:9], (None, None))  # 전년도 보수총액은 1~2월 퇴사자만 적습니다.

	def test_joined(self):
		employee = self.employee("구취득", joined="2027-06-15", kr_resident_number="9501015234567", kr_job_code="026")
		slip = self.slip(employee, "2027-06-01", "2027-06-30")
		slip.submit()
		_, content = self.file(self.filing("2027-06"), "insurance")
		rows = self.check_insurance(content, "취득", "구취득")
		self.assertEqual(rows["연금"][2:10], ("9501015234567", None, None, "2", "0003050000", "2", "01", "20270615"))
		self.assertEqual(rows["고용"][6:12], ("20270615", "026", "40", "2", None, "0003050000"))

	def test_only_hr_changes_payroll_settings(self):
		employee = self.employee("진본인")
		user = "self@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(doctype="User", email=user, first_name="본인", send_welcome_email=0, roles=[{"role": "Employee"}]).insert()
		doc = frappe.get_doc("Employee", employee)
		frappe.set_user(user)
		try:
			doc.flags.ignore_permissions = True  # 직원 문서의 쓰기 권한이 있는 상황
			doc.kr_income_type = payroll.NONE
			with self.assertRaisesRegex(frappe.PermissionError, "인사 담당자만.*소득 구분"):
				doc.save()
			doc.reload()
			doc.flags.ignore_permissions = True
			doc.kr_resident_number = "900101-1234567"
			with self.assertRaises(frappe.PermissionError):
				doc.save()
		finally:
			frappe.set_user("Administrator")

	def test_carry_over_and_missing_data(self):
		employee = self.employee("채이월")
		self.slip(employee, "2027-08-01", "2027-08-31").submit()
		self.slip(employee, "2027-09-01", "2027-09-30").submit()
		august = self.filing("2027-08", prior_refund=1_000_000, manual_prior=1)
		self.assertEqual((august.payable, august.carry_over), (0, 1_000_000 - august.rows[0].tax))
		september = self.filing("2027-09")
		self.assertEqual(september.prior_refund, august.carry_over)
		august.prior_refund = 0
		august.save()
		with self.assertRaisesRegex(frappe.ValidationError, "다시 계산"):  # 앞 신고서의 이월액이 바뀌었습니다.
			self.file(september, "withholding")
		september.save()
		self.assertEqual(september.prior_refund, 0)
		self.file(september, "withholding")
		with self.assertRaisesRegex(frappe.ValidationError, "주민등록번호를 입력하세요: .*채이월"):
			self.file(august, "wage")
		empty = self.filing("2027-08", "2027-07")  # 급여가 없어도 취득 신고에 쓸 수 있게 저장합니다.
		self.assertEqual((empty.rows, empty.payable), ([], 0))
		with self.assertRaisesRegex(frappe.ValidationError, "귀속 급여가 없습니다"):
			self.file(empty, "withholding")
		with self.assertRaisesRegex(frappe.ValidationError, "생년월일이 맞는"):
			self.employee("엄오류", kr_resident_number="9013011234567")

	def test_severance_statement(self):
		employee = self.employee("유명세", base=6_000_000, joined="2025-06-01", kr_resident_number="900101-1234567")
		for month, last in ((3, 31), (4, 30), (5, 31)):
			self.slip(employee, f"2027-{month:02}-01", f"2027-{month:02}-{last}").submit()
		pay = frappe.get_doc(doctype="Korea Severance Pay", employee=employee, start_date="2025-06-01", last_day="2027-05-31", posting_date="2027-06-10").insert()
		pay.irp_amount = pay.severance_pay // 2
		pay.save()
		pay.submit()
		doc = self.filing("2027-05")
		with self.assertRaisesRegex(frappe.ValidationError, "퇴직 사유를 고르세요: 유명세"):
			filing.make_file(doc.name, "severance", 2027)
		pay.db_set({"reason": "3 자발적 퇴직", "irp_provider": "시험은행", "irp_provider_tax_id": "999-81-00000", "irp_account": "123-456"})
		result = filing.make_file(doc.name, "severance", 2027)
		a, b, c, d, end = base64.b64decode(result["content"]).split(b"\r\n")
		self.assertEqual((result["file_name"], {len(x) for x in (a, b, c, d)}, end), ("EA9998100.000", {900}, b""))
		steps, amount = severance.tax_steps(pay.severance_pay, 2), int(pay.severance_pay)
		deferred = steps["tax"] * int(pay.irp_amount) // amount
		self.assertEqual((a[170:178], b[105:113], b[120:134], b[134:148], b[148:161]), (b"00001101", b"10000001", b"%014d" % amount, b"0%013d" % steps["tax"], b"%013d" % deferred))
		self.assertEqual((c[71:72], c[91:108], c[191:192], c[242:253], c[297:308]), (b"2", b"20270101202705313", b"2", b"%011d" % amount, b"%011d" % amount))
		self.assertEqual((c[360:392], c[392:412], c[444:464]), (b"20250601202506012027053120270610", b"00240000000000000002", b"00240000000000000002"))
		self.assertEqual([int(c[i : i + 11]) for i in (464, 475, 486, 497, 508, 519, 530)], [amount, *(steps[k] for k in ("service_deduction", "converted", "converted_deduction", "base", "converted_tax", "tax"))])
		self.assertEqual((int(c[564:575]), int(c[587:598]), int(c[598:609]), int(c[609:620])), (steps["tax"], pay.irp_amount, amount, deferred))
		self.assertEqual((c[756:757], int(c[757:768]), int(c[769:780]), c[804:805], c[805:].strip()), (b"0", pay.income_tax, pay.local_tax, b"2", b""))
		self.assertLessEqual(abs(steps["tax"] - deferred - pay.income_tax), 10)  # 원 단위 절사 오차
		self.assertEqual((d[:12], d[72:87], d[117:127], d[127:155], int(d[155:166])), (b"D25124000001", b"900101123456701", b"9998100000", b"123456              20270610", pay.irp_amount))
