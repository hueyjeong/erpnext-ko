app_name = "erpnext_korea"
app_title = "ERPNext Korea"
app_publisher = "hueyjeong"
app_description = "ERPNext 한국 업무 설정"
app_license = "GPL-3.0"
required_apps = ["erpnext"]

after_install = "erpnext_korea.install.after_install"
after_migrate = "erpnext_korea.install.create_fields"

doctype_js = {"Sales Invoice": "public/js/sales_invoice.js"}
doc_events = {
	"Sales Invoice": {"before_cancel": "erpnext_korea.tax_invoice.block_cancel"},
	("Company", "Customer", "Supplier"): {"validate": "erpnext_korea.business_number.check_tax_id"},
}
scheduler_events = {"hourly": ["erpnext_korea.tax_invoice.refresh_pending"]}
