"""화면 검수용 한국 회사와 거래 데이터를 만듭니다. 새로 만든 사이트에서 한 번 실행합니다.

docker compose ... exec -T backend bash -c "cd sites && ../env/bin/python -" < tools/demo_setup.py
"""
import frappe
from frappe.utils import add_days, today

frappe.init(site="frontend")
frappe.connect()
frappe.set_user("Administrator")
frappe.local.lang = "ko"
year = today()[:4]

if not frappe.is_setup_complete():
    from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

    print(
        setup_complete(
            {
                "language": "한국어",
                "country": "Korea, Republic of",
                "timezone": "Asia/Seoul",
                "currency": "KRW",
                "company_name": "한빛상사",
                "company_abbr": "HB",
                "chart_of_accounts": "한국 계정과목표",
                "fy_start_date": f"{year}-01-01",
                "fy_end_date": f"{year}-12-31",
                "bank_account": "국민은행",
                "full_name": "관리자",
                "email": "manager@example.com",
                "setup_demo": 0,
            }
        )
    )
    frappe.db.commit()

frappe.local.lang = "ko"
frappe.db.set_value("User", "Administrator", "language", "ko")
company = "한빛상사"


def leaf(doctype, **filters):
    return frappe.db.get_value(doctype, {"is_group": 0, **filters})


def make(doctype, submit=False, **values):
    doc = frappe.get_doc({"doctype": doctype, **values})
    if doc.meta.has_field("taxes_and_charges"):
        table = doc.meta.get_field("taxes_and_charges").options
        doc.taxes_and_charges = frappe.db.get_value(table, {"company": company, "is_default": 1})
        doc.append_taxes_from_master()
    doc.insert(ignore_permissions=True)
    if submit:
        doc.submit()
    print(doctype, doc.name)
    return doc


warehouse = frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "warehouse_type": ["is", "not set"]})
uom = frappe.db.get_single_value("Stock Settings", "stock_uom")
print("기본 창고", warehouse, "/ 기본 단위", uom)

for code, name, rate in (("A-100", "무선 키보드", 30000), ("A-200", "모니터 받침대", 45000)):
    if not frappe.db.exists("Item", code):
        make("Item", item_code=code, item_name=name, item_group=leaf("Item Group"), stock_uom=uom, is_stock_item=1, valuation_rate=rate)
customer = frappe.db.exists("Customer", {"customer_name": "대한유통"}) or make(
    "Customer", customer_name="대한유통", customer_type="Company", customer_group=leaf("Customer Group"), territory=leaf("Territory")
).name
supplier = frappe.db.exists("Supplier", {"supplier_name": "서울전자"}) or make(
    "Supplier", supplier_name="서울전자", supplier_group=leaf("Supplier Group")
).name

frappe.db.set_value("Company", company, {"tax_id": "123-45-67890", "kr_ceo_name": "김한빛", "kr_business_type": "도매 및 소매업", "kr_business_item": "전자제품", "phone_no": "02-1234-5678"})
frappe.db.set_value("Customer", customer, {"tax_id": "234-56-78901", "kr_ceo_name": "이대한", "kr_business_type": "소매업", "kr_business_item": "컴퓨터 주변기기"})
for doctype, name, line1 in (("Company", company, "테헤란로 100"), ("Customer", customer, "해운대로 200")):
    if not frappe.db.exists("Dynamic Link", {"link_doctype": doctype, "link_name": name, "parenttype": "Address"}):
        make("Address", address_title=name, address_type="Billing", address_line1=line1, city="서울" if doctype == "Company" else "부산",
            country="Korea, Republic of", is_your_company_address=doctype == "Company", links=[{"link_doctype": doctype, "link_name": name}])

line = {"item_code": "A-100", "qty": 10, "rate": 50000, "warehouse": warehouse}
buy = {**line, "qty": 50, "rate": 30000}
base = {"company": company, "currency": "KRW"}
due = add_days(today(), 7)

make("Purchase Order", True, supplier=supplier, schedule_date=due, items=[buy], **base)
make("Purchase Receipt", True, supplier=supplier, items=[buy], **base)
make("Purchase Invoice", True, supplier=supplier, due_date=due, items=[buy], **base)
make("Quotation", True, quotation_to="Customer", party_name=customer, items=[line], **base)
make("Sales Order", True, customer=customer, delivery_date=due, items=[line], **base)
make("Delivery Note", True, customer=customer, items=[line, {**line, "qty": 3, "rate": 12345}], **base)
make("Sales Invoice", True, customer=customer, due_date=due, items=[line], **base)
frappe.db.commit()
print("완료")
