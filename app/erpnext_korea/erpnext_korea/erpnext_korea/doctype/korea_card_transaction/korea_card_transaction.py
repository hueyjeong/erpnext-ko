import frappe
from frappe.model.document import Document
from frappe.utils import flt, getdate

from erpnext_korea.business_number import digits, is_valid
from erpnext_korea.card import ENTERTAINMENT, is_cancelled, set_defaults

BOOKED = ("card", "used_at", "approval_type", "total_amount", "tax_amount", "service_charge", "expense_account", "deductible", "cost_center", "journal_entry")


class KoreaCardTransaction(Document):
	def before_insert(self):
		self.company = frappe.db.get_value("Korea Company Card", self.card, "company")
		self.fix_sign()
		if self.source != "바로빌":
			self.update({"status": "미처리", "journal_entry": None, "is_test": 0, "external_id": None})
			self.check_duplicate()
		self.format_store_number()
		set_defaults(self)

	def validate(self):
		self.fix_sign()
		self.check_booked()
		self.used_date = getdate(self.used_at)
		self.format_store_number()
		if abs(flt(self.tax_amount) + flt(self.service_charge)) > abs(flt(self.total_amount)) or flt(self.tax_amount) * flt(self.total_amount) < 0:
			frappe.throw("부가세와 봉사료가 합계보다 크거나 부호가 다릅니다.")
		self.supply_amount = flt(self.total_amount) - flt(self.tax_amount) - flt(self.service_charge)
		if not flt(self.tax_amount):
			self.deductible = 0
		if self.expense_account:
			company, name = frappe.db.get_value("Account", self.expense_account, ["company", "account_name"])
			if company != self.company:
				frappe.throw("계정과목이 다른 회사의 계정입니다.")
			if name in ENTERTAINMENT:  # 기업업무추진비의 부가세는 공제받지 못합니다.
				self.deductible = 0

	def check_booked(self):
		"""장부와 공제 자료가 어긋나지 않도록, 전표를 만든 뒤에는 금액과 계정을 바꾸지 못하게 합니다."""
		before = self.get_doc_before_save()
		changed = [f for f in BOOKED if self.has_value_changed(f) and (self.get(f) or before.get(f))] if before else []
		if changed and before.journal_entry:
			frappe.throw(f"전표 {before.journal_entry}을(를) 만든 내역입니다. 바꾸려면 전표를 먼저 취소하세요.")

	def fix_sign(self):
		if is_cancelled(self.approval_type):
			for field in ("total_amount", "tax_amount", "service_charge"):
				self.set(field, -abs(flt(self.get(field))))

	def format_store_number(self):
		number = digits(self.store_tax_id)
		if is_valid(number):
			self.store_tax_id = f"{number[:3]}-{number[3:5]}-{number[5:]}"

	def check_duplicate(self):
		if not self.approval_number:
			return
		filters = {
			"card": self.card,
			"approval_number": self.approval_number,
			"used_date": getdate(self.used_at),
			"total_amount": self.total_amount,
		}
		if name := frappe.db.exists(self.doctype, filters):
			frappe.throw(f"이미 있는 카드 내역입니다: {name}")

	def on_trash(self):
		if self.journal_entry:
			frappe.throw("전표를 만든 카드 내역은 삭제할 수 없습니다. 전표를 먼저 취소하세요.")


def on_doctype_update():
	frappe.db.add_unique("Korea Card Transaction", ["card", "external_id"])
