import frappe
from frappe.model.document import Document


class KoreaCashReceipt(Document):
	def on_trash(self):
		if not self.is_test:
			frappe.throw("실제로 발행한 현금영수증 기록은 삭제할 수 없습니다.")
