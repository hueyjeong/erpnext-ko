app_name = "erpnext_korea"
app_title = "ERPNext Korea"
app_publisher = "hueyjeong"
app_description = "ERPNext 한국 업무 설정"
app_license = "GPL-3.0"
required_apps = ["erpnext"]

after_install = "erpnext_korea.install.after_install"
after_app_install = "erpnext_korea.payroll.setup"
after_migrate = ["erpnext_korea.install.create_fields", "erpnext_korea.install.update_payroll_fields"]

extend_bootinfo = "erpnext_korea.korea.add_boot_info"
setup_wizard_complete = "erpnext_korea.korea.after_setup_wizard"
after_request = ["erpnext_korea.korea.add_csv_bom"]
jinja = {"methods": ["erpnext_korea.korea.seal_image"]}

doctype_js = {
	"Sales Invoice": ["public/js/sales_invoice.js", "public/js/cash_receipt.js"],
	"Customer": "public/js/party.js",
	"Supplier": "public/js/party.js",
	"Address": "public/js/address.js",
	"Employee Advance": "public/js/employee_advance.js",
}
doc_events = {
	"Sales Invoice": {"before_cancel": ["erpnext_korea.tax_invoice.block_cancel", "erpnext_korea.cash_receipt.block_cancel"]},
	"Company": {"on_update": "erpnext_korea.korea.setup_company"},
	("Company", "Customer", "Supplier"): {"validate": "erpnext_korea.business_number.check_tax_id"},
	("User", "Contact", "Employee", "Lead"): {
		"before_insert": "erpnext_korea.korea.join_korean_name",
		"before_validate": "erpnext_korea.korea.join_korean_name",
	},
	"Purchase Receipt": {"before_validate": "erpnext_korea.vat.prepare_nondeductible"},
	"Purchase Invoice": {
		"before_validate": "erpnext_korea.vat.prepare_nondeductible",
		"validate": "erpnext_korea.collect.check_purchase_invoice",
		"on_submit": "erpnext_korea.collect.on_submit_purchase_invoice",
		"on_cancel": "erpnext_korea.collect.on_cancel_purchase_invoice",
	},
	"Journal Entry": {
		"on_submit": "erpnext_korea.card.on_submit_journal_entry",
		"on_cancel": "erpnext_korea.card.on_cancel_journal_entry",
	},
	"Bank Account": {"on_update": "erpnext_korea.collect.reset_bank_cursor"},
	"Employee": {"validate": "erpnext_korea.filing.validate_employee"},
	"Salary Slip": {
		"validate": "erpnext_korea.payroll.validate_slip",
		"before_submit": "erpnext_korea.payroll.check_settlement",
		"on_submit": "erpnext_korea.payroll.book_accrual",
		"on_cancel": "erpnext_korea.payroll.reverse_accrual",
	},
}
scheduler_events = {
	"cron": {"30 8 * * *": ["erpnext_korea.card.collect_all"]},
	"hourly": [
		"erpnext_korea.tax_invoice.refresh_pending",
		"erpnext_korea.cash_receipt.refresh_pending",
		"erpnext_korea.collect.collect_all",
		"erpnext_korea.alimtalk.refresh_results",
	]
}
override_doctype_class = {"Notification": "erpnext_korea.alimtalk.KoreaNotification"}
extend_doctype_class = {"Salary Slip": "erpnext_korea.payroll.KoreaSalarySlip"}
# ERPNext v16의 은행 업무 화면이 Frappe v16에 없는 이 함수를 불러 영어로 나옵니다.
override_whitelisted_methods = {"frappe.translate.get_boot_translations": "erpnext_korea.korea.get_boot_translations"}
regional_overrides = {
	"Korea, Republic of": {
		"hrms.payroll.doctype.salary_slip.salary_slip.apply_regional_deductions": "erpnext_korea.payroll.add_deductions",
		"hrms.payroll.doctype.salary_slip.salary_slip.apply_regional_employer_contributions": "erpnext_korea.payroll.add_employer_contributions",
		"erpnext.accounts.doctype.purchase_invoice.purchase_invoice.make_regional_gl_entries": "erpnext_korea.vat.expense_nondeductible_vat"
	}
}
