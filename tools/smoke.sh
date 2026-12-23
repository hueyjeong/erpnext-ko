#!/usr/bin/env bash
# 이미지로 새 사이트를 만들어 번역과 한국 설정이 실제로 적용되는지 확인합니다.
# 사용법: tools/smoke.sh <이미지>
set -euo pipefail
export MSYS_NO_PATHCONV=1
image=$1
net="ko-smoke-$$"
trap 'docker rm -f "$net-db" "$net-redis" "$net-app" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true' EXIT

docker network create "$net" >/dev/null
docker run -d --name "$net-db" --network "$net" --network-alias db -e MARIADB_ROOT_PASSWORD=smoke mariadb:11.8 \
  --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci --skip-character-set-client-handshake \
  --innodb-snapshot-isolation=OFF >/dev/null
docker run -d --name "$net-redis" --network "$net" --network-alias redis redis:6.2-alpine >/dev/null

docker run -i --name "$net-app" --network "$net" "$image" bash -euo pipefail -s <<'APP'
wait-for-it -t 60 db:3306
ls -1 apps > sites/apps.txt
bench set-config -g db_host db
bench set-config -gp db_port 3306
for k in redis_cache redis_queue redis_socketio; do bench set-config -g $k redis://redis:6379; done
bench new-site smoke --mariadb-user-host-login-scope='%' --admin-password=smoke \
  --db-root-username=root --db-root-password=smoke --install-app erpnext --install-app hrms --install-app erpnext_korea < /dev/null | tail -2
fc-list :lang=ko | grep -q Nanum || { echo "한글 글꼴 없음"; exit 1; }
cd sites
cat > /tmp/check.py <<'PY'
import json
import frappe

frappe.init(site="smoke")
frappe.connect()
frappe.local.lang = "ko"
for source, expected in {
    "Save": "저장", "Submit": "확정", "Stock Entry": "재고 전표", "Sales Invoice": "매출 청구서",
    "Dr": "차변", "Items": "품목", "Company": "회사",
}.items():
    assert frappe._(source) == expected, (source, frappe._(source))
korea = frappe.db.get_value("Country", "Korea, Republic of", "date_format")
assert korea == "yyyy-mm-dd", korea
assert frappe.db.get_value("Currency", "KRW", "symbol") == "₩"
bundle = json.load(open("assets/assets.json"))["controls.bundle.js"]
text = open(bundle.lstrip("/"), encoding="utf-8").read()
assert "월요일" in text or "\\uC6D4\\uC694\\uC77C" in text, "한국어 달력 없음"

from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

frappe.set_user("Administrator")
setup_complete({
    "language": "한국어", "country": "Korea, Republic of", "timezone": "Asia/Seoul", "currency": "KRW",
    "company_name": "시험상사", "company_abbr": "T", "chart_of_accounts": "한국 계정과목표",
    "fy_start_date": "2026-01-01", "fy_end_date": "2026-12-31", "full_name": "시험", "email": "test@example.com",
})
company = frappe.get_doc("Company", "시험상사")
assert company.default_inventory_account == "146 - 상품 - T", company.default_inventory_account
assert company.default_bank_account == "103 - 보통예금 - T", company.default_bank_account
unnumbered = frappe.get_all("Account", {"company": company.name, "is_group": 0, "account_number": ("is", "not set")}, pluck="name")
assert not unnumbered, unnumbered
assert company.write_off_account and company.round_off_account and company.exchange_gain_loss_account and company.disposal_account, "기본 계정 없음"
transfer = frappe.db.get_value("Mode of Payment Account", {"company": company.name, "parent": ("in", ["Wire Transfer", "계좌이체"])}, "default_account")
assert transfer == company.default_bank_account, transfer
for doctype, account in (("Sales Taxes and Charges Template", "255 - 부가세예수금 - T"), ("Purchase Taxes and Charges Template", "135 - 부가세대급금 - T")):
    tax = frappe.get_doc(doctype, {"company": company.name, "is_default": 1}).taxes[0]
    assert (tax.account_head, tax.rate) == (account, 10), (tax.account_head, tax.rate)
for name in ("거래명세서", "견적서", "발주서", "청구서"):
    assert frappe.db.exists("Print Format", name), name
import subprocess
from frappe.utils.print_utils import find_or_download_chromium_executable

subprocess.run([find_or_download_chromium_executable(), "--version"], check=True)
assert frappe.db.exists("Custom Field", "Customer-kr_ceo_name")
assert frappe.utils.flt(2.5, 0) == 3, "사사오입이 아님"

import unittest

suite = unittest.defaultTestLoader.loadTestsFromNames(["erpnext_korea.tests.test_tax_invoice", "erpnext_korea.tests.test_vat", "erpnext_korea.tests.test_collect", "erpnext_korea.tests.test_cash_receipt", "erpnext_korea.tests.test_alimtalk", "erpnext_korea.tests.test_barobill", "erpnext_korea.tests.test_company", "erpnext_korea.tests.test_payroll", "erpnext_korea.tests.test_severance", "erpnext_korea.tests.test_year_end", "erpnext_korea.tests.test_filing"])
assert unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
print("smoke OK")
PY
../env/bin/python -W ignore /tmp/check.py
APP
