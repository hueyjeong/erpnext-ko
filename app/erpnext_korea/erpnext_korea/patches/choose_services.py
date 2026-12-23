"""기능마다 서비스를 고르게 되면서, 볼타 하나로 쓰던 설정을 새 항목으로 옮깁니다."""

import frappe

SETTINGS = "Korea Tax Invoice Settings"


def execute():
	for old, new in (("collect_purchases", "purchase_provider"), ("collect_bank", "bank_provider")):
		if frappe.db.has_column(SETTINGS, old):
			frappe.db.set_value(SETTINGS, {"provider": "볼타", old: 1}, new, "볼타", update_modified=False)
	# 새 항목은 기본값이 볼타라, 볼타를 쓰지 않던 회사에서는 비웁니다.
	frappe.db.set_value(SETTINGS, {"provider": "팝빌"}, {"cash_provider": "", "status_provider": ""}, update_modified=False)
	frappe.db.set_value("Korea Cash Receipt", {"provider": ("is", "not set")}, "provider", "볼타", update_modified=False)
