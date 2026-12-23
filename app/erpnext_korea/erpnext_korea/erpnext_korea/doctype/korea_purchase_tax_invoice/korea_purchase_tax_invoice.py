import frappe
from frappe.model.document import Document


class KoreaPurchaseTaxInvoice(Document):
	pass


def on_doctype_update():
	frappe.db.add_unique("Korea Purchase Tax Invoice", ["company", "external_id", "is_test"])
