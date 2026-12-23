"""ERPNext 알림(Notification)을 알리고를 거쳐 카카오 알림톡으로 보냅니다."""

import html
import json
import re

import frappe
import requests
from frappe.email.doctype.notification.notification import Notification
from frappe.utils import add_to_date, cint, flt, now_datetime

from erpnext_korea.business_number import digits, local_digits

URL = "https://kakaoapi.aligo.in/akv10"
SETTINGS, TEMPLATE, LOG = "Korea Alimtalk Settings", "Korea Alimtalk Template", "Korea Alimtalk Log"
VARIABLE = re.compile(r"#\{[^}]+\}")
HTML_TAG = re.compile(r"</?[a-zA-Z][^>]*>")  # "<주>한국상사" 같은 글자는 남깁니다.
BUTTON_FIELDS = {
	"button_name": "name",
	"link_type": "linkType",
	"link_type_name": "linkTypeName",
	"link_mobile": "linkMo",
	"link_pc": "linkPc",
	"link_ios": "linkIos",
	"link_android": "linkAnd",
}


class AligoError(frappe.ValidationError):
	pass


def _call(settings, path, **data):
	"""알리고가 요청을 거절하면 AligoError, 결과를 알 수 없으면 requests 예외가 납니다."""
	response = requests.post(
		URL + path, data={"apikey": settings.get_password("api_key"), "userid": settings.user_id, **data}, timeout=30
	)
	response.raise_for_status()
	body = response.json()
	if body.get("code") is None:
		raise ValueError("알리고 응답에 결과 코드가 없습니다.")
	if cint(body["code"]) != 0:
		raise AligoError(f"알리고: {body.get('message')} ({body.get('code')})")
	return body


def _settings():
	settings = frappe.get_single(SETTINGS)
	if not settings.enabled:
		frappe.throw("알림톡 설정에서 알림톡 사용을 켜세요.")
	return settings


def _template_status(row):
	if row.get("status") == "S":
		return "중단"
	return {"APR": "승인", "REQ": "심사 중", "REJ": "반려"}.get(row.get("inspStatus"), "등록")


@frappe.whitelist(methods=["POST"])
def sync_templates():
	"""알리고에 등록한 템플릿을 가져옵니다. 변수에 넣을 값은 그대로 둡니다."""
	frappe.only_for("System Manager")
	settings = _settings()
	try:
		rows = _call(settings, "/template/list/", senderkey=settings.get_password("sender_key")).get("list") or []
	except requests.RequestException as e:
		frappe.throw(f"알리고에 연결하지 못했습니다. ({type(e).__name__})")
	for row in rows:
		code = row["templtCode"]
		doc = frappe.get_doc(TEMPLATE, code) if frappe.db.exists(TEMPLATE, code) else frappe.new_doc(TEMPLATE, template_code=code)
		doc.update(
			{
				"template_name": row["templtName"],
				"status": _template_status(row),
				"title": row.get("templtTitle"),
				"subtitle": row.get("templtSubtitle"),
				"content": row["templtContent"],
				"buttons": [{field: button.get(key) for field, key in BUTTON_FIELDS.items()} for button in row.get("buttons") or []],
			}
		)
		doc.save()
	codes = [row["templtCode"] for row in rows]
	for name in frappe.get_all(TEMPLATE, {"name": ("not in", codes or [""])}, pluck="name"):
		frappe.db.set_value(TEMPLATE, name, "status", "삭제됨")
	return len(rows)


def set_variables(template):
	"""문구, 제목, 버튼에 있는 변수마다 한 행을 둡니다. 이미 정한 값은 유지합니다."""
	values = {row.variable: row.value for row in template.variables}
	text = "\n".join([template.content or "", template.title or "", *(b.get(f) or "" for b in template.buttons for f in BUTTON_FIELDS)])
	template.set("variables", [{"variable": v, "value": values.get(v)} for v in dict.fromkeys(VARIABLE.findall(text))])


def _missing(template):
	return [row.variable for row in template.variables if not (row.value or "").strip()]


class KoreaNotification(Notification):
	def validate(self):
		super().validate()
		if not self.enabled or self.channel != "SMS" or not self.kr_alimtalk_template:
			return
		template = frappe.get_doc(TEMPLATE, self.kr_alimtalk_template)
		if template.status != "승인":
			frappe.throw(f"카카오 승인을 받은 템플릿만 쓸 수 있습니다. 현재 상태: {template.status}")
		if missing := _missing(template):
			frappe.throw(f"알림톡 템플릿에서 변수에 넣을 값을 먼저 정하세요: {', '.join(missing)}")

	def send_sms(self, doc, context):
		if not self.kr_alimtalk_template:
			return super().send_sms(doc, context)
		template = frappe.get_doc(TEMPLATE, self.kr_alimtalk_template)
		receivers = self.get_receiver_list(doc, context, "mobile_no", self.get_mobile_no)
		for receiver in {local_digits(r) for r in receivers if r}:
			queue(template, receiver, context, doc, self.name)


def _fill(text, values):
	return VARIABLE.sub(lambda m: values[m.group()], text or "")


def _values(template, context):
	return {row.variable: _value(row.value, context) for row in template.variables}


def _value(expression, context):
	text = html.unescape(HTML_TAG.sub("", frappe.render_template(expression or "", context, restrict_globals=True))).strip()
	# 값이 없으면 "None", 없는 필드를 쓰면 식이 그대로 나옵니다. 고객에게 보내지 않도록 빈 값으로 처리합니다.
	return "" if text == "None" or "{{" in text else text


def queue(template, receiver, context, doc, notification=None):
	"""보낼 내용을 기록하고, 원래 문서가 저장된 뒤에 별도 작업으로 보냅니다."""
	settings = frappe.get_single(SETTINGS)
	values = _values(template, context)
	problem = None
	if not settings.enabled:
		problem = "알림톡 설정이 꺼져 있습니다."
	elif template.status != "승인":
		problem = f"승인된 템플릿이 아닙니다: {template.status}"
	elif empty := [k for k, v in values.items() if not v]:
		problem = f"값이 비어 있는 변수가 있습니다: {', '.join(empty)}"
	elif not re.fullmatch(r"01\d{8,9}", receiver):
		problem = "휴대폰 번호가 아닙니다."
	log = frappe.get_doc(
		doctype=LOG,
		status="실패" if problem else "발송 대기",
		result_message=problem,
		receiver=receiver,
		template=template.name,
		notification=notification,
		reference_doctype=doc.doctype,
		reference_name=doc.name,
		is_test=settings.test_mode,
		title=_fill(template.title, values),
		message=_fill(template.content, values),
	).insert(ignore_permissions=True)
	if not problem:
		buttons = [{key: _fill(b.get(field), values) for field, key in BUTTON_FIELDS.items()} for b in template.buttons]
		frappe.enqueue(deliver, log=log.name, buttons=buttons, enqueue_after_commit=True, now=frappe.in_test)
	return log.name


def deliver(log, buttons=None):
	doc = frappe.get_doc(LOG, log, for_update=True)
	if doc.status != "발송 대기":
		return
	settings = frappe.get_single(SETTINGS)
	if not (settings.get_password("api_key", raise_exception=False) and settings.get_password("sender_key", raise_exception=False)):
		doc.db_set({"status": "실패", "result_message": "알림톡 설정에 API 키와 발신프로필 키를 넣으세요."})
		return
	template_name, subtitle = frappe.db.get_value(TEMPLATE, doc.template, ["template_name", "subtitle"])
	data = {
		"senderkey": settings.get_password("sender_key"),
		"tpl_code": doc.template,
		"sender": digits(settings.sender),
		"receiver_1": doc.receiver,
		"subject_1": template_name,
		"message_1": doc.message,
		"testMode": "Y" if doc.is_test else "N",
	}
	if doc.title:
		data["emtitle_1"] = doc.title
	if buttons:
		data["button_1"] = json.dumps({"button": buttons}, ensure_ascii=False)
	if settings.failover:
		# 문자에는 강조 제목이 따로 나오지 않으므로 본문에 함께 넣습니다.
		text = "\n".join(filter(None, [subtitle, doc.title, doc.message]))
		data.update({"failover": "Y", "fsubject_1": template_name, "fmessage_1": text})
	# 보내는 중에 멈추면 "확인 필요"로 남습니다. 같은 안내가 두 번 가지 않도록 자동으로 다시 보내지 않습니다.
	doc.db_set({"status": "확인 필요", "result_message": "발송 여부를 확인하지 못했습니다. 알리고 전송 내역을 확인하세요."})
	frappe.db.commit()
	try:
		info = _call(settings, "/alimtalk/send/", **data).get("info") or {}
	except AligoError as e:
		doc.db_set({"status": "실패", "result_message": str(e)})
	except Exception:
		frappe.log_error("알림톡 발송 결과 확인 필요", frappe.get_traceback(), reference_doctype=LOG, reference_name=doc.name)
	else:
		rejected = cint(info.get("fcnt")) and not cint(info.get("scnt"))
		doc.db_set(
			{
				"status": "실패" if rejected else "테스트 완료" if doc.is_test else "발송 요청됨",
				"result_message": "알리고가 받는 번호를 거절했습니다." if rejected else None,
				"mid": info.get("mid"),
				"unit_cost": flt(info.get("unit")),
			}
		)
	frappe.db.commit()


def refresh_results():
	"""알리고가 카카오에 전달한 결과를 기록합니다. 최종 결과는 하루 안에 나옵니다."""
	frappe.db.set_value(
		LOG,
		{"status": "발송 대기", "creation": ("<", add_to_date(now_datetime(), hours=-1))},
		{"status": "실패", "result_message": "발송 작업이 실행되지 않았습니다. 필요하면 직접 안내하세요."},
	)
	frappe.db.commit()
	settings = frappe.get_single(SETTINGS)
	if not settings.enabled:
		return
	filters = {"status": "발송 요청됨", "creation": (">", add_to_date(now_datetime(), days=-3))}
	for log in frappe.get_all(LOG, filters, ["name", "mid", "receiver"]):
		try:
			rows = _call(settings, "/history/detail/", mid=log.mid).get("list") or []
		except AligoError:
			continue  # 이 메시지만 조회하지 못했습니다. 다음에 다시 확인합니다.
		except Exception:
			frappe.log_error("알림톡 결과 확인 실패", frappe.get_traceback(), reference_doctype=LOG, reference_name=log.name)
			return
		row = next((r for r in rows if local_digits(r.get("phone")) == log.receiver), None)
		if not row or str(row.get("msgid", "")).startswith("Q") or not row.get("rslt_message"):
			continue  # 아직 전송 중입니다.
		text = row["rslt_message"] + (" 대체 문자를 보냈습니다." if cint(row.get("smid")) else "")
		status = "발송 성공" if str(row.get("rslt")) == "0" else "실패"
		frappe.db.set_value(LOG, log.name, {"status": status, "result_code": row.get("rslt"), "result_message": text})
		frappe.db.commit()
