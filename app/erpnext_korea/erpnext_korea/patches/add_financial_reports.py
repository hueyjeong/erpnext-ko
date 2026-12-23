"""기존 사이트에 한국식 재무제표 양식과 계좌이체 기본 계정을 추가합니다."""

import frappe
from erpnext.accounts.doctype.financial_report_template.financial_report_template import _sync_templates_for

from erpnext_korea.korea import set_report_templates, set_transfer_account


def execute():
	_sync_templates_for("erpnext_korea")
	for name in frappe.get_all("Company", {"country": "Korea, Republic of"}, pluck="name"):
		set_transfer_account(frappe.get_doc("Company", name))
		set_report_templates()
