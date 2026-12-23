import frappe
from frappe.model.document import Document

from erpnext_korea.business_number import digits
from erpnext_korea.card import fingerprint, mask


class KoreaCompanyCard(Document):
	def validate(self):
		if self.has_value_changed("disabled"):  # 다시 쓰는 카드는 쉬는 동안의 내역까지 받습니다.
			self.collected_to = None
		if len(digits(self.card_number)) > 8:
			self.card_key = fingerprint(self.card_number)
			self.card_number = mask(self.card_number)
		company, account_type = frappe.db.get_value("Account", self.payment_account, ["company", "account_type"])
		if company != self.company:
			frappe.throw("결제 계정이 다른 회사의 계정입니다.")
		if account_type in ("Payable", "Receivable"):
			frappe.throw("거래처별로 관리하는 계정은 쓸 수 없습니다. 미지급금이나 예금 계정을 고르세요.")
