import frappe
from frappe.model.document import Document


class KoreaTaxInvoiceSettings(Document):
	def validate(self):
		if self.provider != "볼타":
			return
		# 키 종류와 환경이 어긋나면 시험하려다 실제로 발행할 수 있습니다.
		prefix = "test_" if self.test_mode else "live_"
		if not (self.get_password("bolta_api_key", raise_exception=False) or "").startswith(prefix):
			frappe.throw(f"선택한 환경에서는 {prefix}로 시작하는 볼타 API 키를 입력해야 합니다.")
