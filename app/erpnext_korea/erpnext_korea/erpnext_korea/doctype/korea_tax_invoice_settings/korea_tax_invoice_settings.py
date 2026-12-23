import frappe
from frappe.model.document import Document

SERVICES = ("provider", "cash_provider", "purchase_provider", "bank_provider", "status_provider", "card_provider")
CURSORS = {"expense_cursor": "purchase_provider", "bank_cursor": "bank_provider"}


class KoreaTaxInvoiceSettings(Document):
	def uses(self, provider):
		return any(self.get(field) == provider for field in SERVICES)

	def validate(self):
		self.reset_cursors()
		if self.uses("볼타"):
			# 키 종류와 환경이 어긋나면 시험하려다 실제로 발행할 수 있습니다.
			prefix = "test_" if self.test_mode else "live_"
			if not (self.get_password("bolta_api_key", raise_exception=False) or "").startswith(prefix):
				frappe.throw(f"선택한 환경에서는 {prefix}로 시작하는 볼타 API 키를 입력해야 합니다.")
		if self.uses("바로빌"):
			if not (self.get_password("barobill_cert_key", raise_exception=False) and self.barobill_user_id):
				frappe.throw("바로빌 연동인증키와 아이디를 입력하세요.")
			if "바로빌" in (self.purchase_provider, self.bank_provider, self.card_provider) and not self.collect_from:
				frappe.throw("자료를 가져올 시작일을 입력하세요.")
			if not self.is_new() and self.has_value_changed("test_mode") and not self.has_value_changed("barobill_cert_key"):
				frappe.throw("바로빌은 테스트 환경과 운영 환경의 연동인증키가 다릅니다. 바꾼 환경의 인증키를 입력하세요.")

	def reset_cursors(self):
		"""수집 위치는 키와 조건에 묶여 있어 조건이 바뀌면 처음부터 다시 받습니다.

		그 밖에는 저장된 값을 써서, 오래 열어 둔 화면이 최신 위치를 덮어쓰지 않게 합니다.
		"""
		common = ("company", "test_mode", "bolta_api_key", "barobill_cert_key", "barobill_user_id", "collect_from")
		restart = self.is_new() or any(self.has_value_changed(f) for f in common)
		for cursor, provider in CURSORS.items():
			reset = restart or self.has_value_changed(provider)
			self.set(cursor, None if reset else frappe.db.get_value(self.doctype, self.name, cursor))
		if restart or self.has_value_changed("card_provider"):
			frappe.db.set_value("Korea Company Card", {"company": self.company}, "collected_to", None, update_modified=False)
		for error in ("collect_error", "card_error"):
			self.set(error, None if restart else frappe.db.get_value(self.doctype, self.name, error))
