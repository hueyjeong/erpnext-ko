import frappe
from frappe.model.document import Document


class KoreaTaxInvoiceSettings(Document):
	def validate(self):
		# 수집 위치는 키와 조건에 묶여 있어 조건이 바뀌면 처음부터 다시 받습니다.
		# 그 밖에는 저장된 값을 써서, 오래 열어 둔 화면이 최신 위치를 덮어쓰지 않게 합니다.
		restart = self.is_new() or any(
			self.has_value_changed(f) for f in ("company", "test_mode", "bolta_api_key", "collect_from")
		)
		for field in ("expense_cursor", "bank_cursor", "collect_error"):
			self.set(field, None if restart else frappe.db.get_value(self.doctype, self.name, field))
		if self.provider != "볼타":
			return
		# 키 종류와 환경이 어긋나면 시험하려다 실제로 발행할 수 있습니다.
		prefix = "test_" if self.test_mode else "live_"
		if not (self.get_password("bolta_api_key", raise_exception=False) or "").startswith(prefix):
			frappe.throw(f"선택한 환경에서는 {prefix}로 시작하는 볼타 API 키를 입력해야 합니다.")
