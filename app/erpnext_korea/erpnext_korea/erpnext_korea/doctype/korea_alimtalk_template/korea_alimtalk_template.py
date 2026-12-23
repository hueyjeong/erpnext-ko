from frappe.model.document import Document

from erpnext_korea.alimtalk import set_variables


class KoreaAlimtalkTemplate(Document):
	def validate(self):
		set_variables(self)
