import re

import frappe
from frappe.model.document import Document
from frappe.utils import flt

from erpnext_korea.erpnext_korea.report.korea_withholding_summary.korea_withholding_summary import LABELS, TOTALS, collect


class KoreaPayrollFiling(Document):
	def validate(self):
		if "hrms" not in frappe.get_installed_apps():
			frappe.throw("급여 앱(Frappe HR)을 설치해야 사용할 수 있습니다.")
		for field in ("month", "attribution"):
			if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", self.get(field) or ""):
				frappe.throw(f"{self.meta.get_label(field)}은 2027-01처럼 입력하세요.")
		same = {"company": self.company, "month": self.month, "attribution": self.attribution, "name": ("!=", self.name)}
		if other := frappe.db.exists(self.doctype, same):
			frappe.throw(f"같은 지급연월과 귀속연월의 신고 자료가 있습니다: {other}")
		if not self.manual_prior:
			self.prior_refund = self.last_carry_over()
		if flt(self.prior_refund) < 0:
			frappe.throw("전월 미환급 세액은 0원 이상으로 입력하세요.")
		self.fill()

	def last_carry_over(self):
		"""지급연월과 귀속연월 순서로 바로 앞 신고서의 차월이월 환급세액입니다."""
		filters = {"company": self.company, "month": ("<=", self.month), "name": ("!=", self.name)}
		earlier = frappe.get_all(self.doctype, filters, ["month", "attribution", "carry_over"], order_by="month desc, attribution desc")
		return next((d.carry_over for d in earlier if (d.month, d.attribution) < (self.month, self.attribution)), 0)

	def fill(self):
		months = collect(self.company, self.month)
		rows = months.get(self.attribution, {})
		if not rows and not self.flags.checking:
			found = f" 이 달에 지급한 급여의 귀속연월: {', '.join(sorted(months))}" if months else ""
			frappe.msgprint(f"{self.month}에 지급한 {self.attribution} 귀속 급여가 없습니다.{found}", alert=True, indicator="orange")
		self.refund = rows["⑮"].tax if "⑮" in rows else 0
		left = flt(self.prior_refund) + flt(self.refund)
		self.rows, self.adjusted = [], 0
		for code, label in LABELS.items():
			if code not in rows or code == "⑮":
				continue
			row, adjusted, payable = rows[code], 0, 0
			if code in TOTALS.values():  # 소득별 가감계의 납부할 세액에서 환급세액을 차례로 뺍니다.
				adjusted = min(max(row.tax, 0), left - self.adjusted)
				payable = max(row.tax, 0) - adjusted
				self.adjusted += adjusted
			elif code == "A99":
				adjusted, payable = self.adjusted, row.tax - self.adjusted
			self.append("rows", {"code": code, "label": label, "people": len(row.people), "paid": row.paid, "tax": row.tax, "adjusted": adjusted, "payable": payable})
		self.carry_over = left - self.adjusted
		self.payable = self.rows[-1].payable if rows else 0
		self.local_tax = 0 if not rows else rows["A99"].local - (rows["⑮"].local if "⑮" in rows else 0)

	def check_current(self):
		"""저장한 뒤 급여나 앞 신고서가 바뀌었으면 옛 금액으로 파일을 만들지 않게 막습니다."""
		current = frappe.get_doc(self.doctype, self.name)
		current.flags.checking = True
		current.validate()
		amounts = lambda doc: [(r.code, r.people, flt(r.paid), flt(r.tax), flt(r.adjusted), flt(r.payable)) for r in doc.rows] + [flt(doc.prior_refund), flt(doc.carry_over)]  # noqa: E731
		if amounts(current) != amounts(self):
			frappe.throw("저장한 뒤 급여나 앞 신고서의 금액이 바뀌었습니다. '다시 계산'을 누른 뒤 파일을 만드세요.")
