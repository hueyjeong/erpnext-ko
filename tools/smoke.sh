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
  --db-root-username=root --db-root-password=smoke --install-app erpnext < /dev/null | tail -2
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
print("smoke OK")
PY
../env/bin/python -W ignore /tmp/check.py
APP
