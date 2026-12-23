app_name = "erpnext_korea"
app_title = "ERPNext Korea"
app_publisher = "hueyjeong"
app_description = "ERPNext 한국 업무 설정"
app_license = "GPL-3.0"
required_apps = ["erpnext"]

after_install = "erpnext_korea.install.after_install"
after_migrate = "erpnext_korea.install.create_fields"
