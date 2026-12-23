import frappe
from frappe.model.document import Document


class KoreaTaxInvoice(Document):
	def on_trash(self):
		if not self.is_test:
			frappe.throw("실제로 발행한 세금계산서 기록은 삭제할 수 없습니다.")
