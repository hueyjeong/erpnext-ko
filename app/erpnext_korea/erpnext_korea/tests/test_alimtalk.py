"""알리고 응답은 문서의 예시와 같은 형식의 가짜 값입니다."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe
import requests

from erpnext_korea import alimtalk

CONTENT = "#{고객명}님, 청구 금액은 #{금액}원입니다.\r\n감사합니다."


def template(code="TT_1", inspection="APR", content=CONTENT, **values):
	return {
		"templtCode": code, "templtName": "청구 안내", "templtContent": content, "status": "R", "inspStatus": inspection, "templtTitle": "", "templtSubtitle": "",
		"buttons": [{"ordering": "1", "name": "보기", "linkType": "WL", "linkTypeName": "웹링크", "linkMo": "https://a.kr/#{문서}", "linkPc": "", "linkIos": "", "linkAnd": ""}],
		**values,
	}


def reply(**body):
	return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"code": 0, "message": "ok", **body})


class TestAlimtalk(unittest.TestCase):
	def setUp(self):
		settings = frappe.get_single(alimtalk.SETTINGS)
		settings.update({"enabled": 1, "test_mode": 0, "user_id": "u", "api_key": "secret-key", "sender_key": "secret-sender", "sender": "02-123-4567", "failover": 1})
		settings.save()
		self.sync(template())
		doc = frappe.get_doc(alimtalk.TEMPLATE, "TT_1")
		for row, value in zip(doc.variables, ("{{ doc.first_name }}", "{{ frappe.utils.fmt_money(1234567, precision=0) }}", "{{ doc.name }}")):
			row.value = value
		doc.save()
		self.person = frappe.get_doc(doctype="Contact", first_name="A&B상사", phone_nos=[{"phone": "010-1234-5678", "is_primary_mobile_no": 1}]).insert()

	def sync(self, *rows):
		with patch("requests.post", return_value=reply(list=list(rows))):
			return alimtalk.sync_templates()

	def notification(self, **values):
		return frappe.get_doc(
			doctype="Notification", name=frappe.generate_hash(), subject="x", document_type="Contact", event="New", channel="SMS", message="x",
			kr_alimtalk_template="TT_1", recipients=[{"receiver_by_document_field": "mobile_no"}], **values,
		)

	def send(self, response=None, error=None):
		"""알림을 실행하고, 대기 중인 발송 작업을 바로 처리합니다."""
		with patch("frappe.enqueue") as enqueue:
			self.notification().insert().send(self.person)
		log = frappe.get_last_doc(alimtalk.LOG)
		self.sent = None
		if enqueue.called:
			kwargs = enqueue.call_args.kwargs
			with patch("requests.post", return_value=response, side_effect=error) as post:
				for _ in range(2):  # 작업이 두 번 실행돼도 한 번만 보냅니다.
					alimtalk.deliver(log.name, kwargs["buttons"])
			self.assertEqual(post.call_count, 1)
			self.sent = post.call_args.kwargs["data"]
		log.reload()
		return log

	def test_send(self):
		log = self.send(reply(info={"mid": 77, "unit": 7.5, "scnt": 1, "fcnt": 0}))
		self.assertEqual((log.status, log.mid, log.unit_cost, log.reference_name), ("발송 요청됨", "77", 7.5, self.person.name))
		self.assertEqual(self.sent["message_1"], "A&B상사님, 청구 금액은 1,234,567원입니다.\r\n감사합니다.")
		self.assertEqual((self.sent["receiver_1"], self.sent["sender"], self.sent["testMode"], self.sent["failover"]), ("01012345678", "021234567", "N", "Y"))
		self.assertEqual(json.loads(self.sent["button_1"])["button"][0]["linkMo"], f"https://a.kr/{self.person.name}")

		sending = reply(list=[{"msgid": "Q1", "phone": "01012345678", "rslt": "", "rslt_message": ""}])
		done = reply(list=[{"msgid": "1", "phone": "01012345678", "rslt": "U", "rslt_message": "메시지가 템플릿과 일치하지않음", "smid": "5"}])
		for response, status in ((sending, "발송 요청됨"), (done, "실패")):
			with patch("requests.post", return_value=response):
				alimtalk.refresh_results()
			log.reload()
			self.assertEqual(log.status, status)
		self.assertIn("일치하지않음 대체 문자", log.result_message)

	def test_rejected_and_unknown(self):
		log = self.send(reply(code=-99, message="포인트가 부족합니다."))
		self.assertEqual(log.status, "실패")
		self.assertIn("포인트가 부족", log.result_message)
		self.assertEqual(self.send(error=requests.Timeout()).status, "확인 필요")
		self.assertFalse(frappe.db.exists("Error Log", {"error": ("like", "%secret-key%")}))

	def test_empty_or_broken_value_is_not_sent(self):
		for value in ("{{ doc.middle_name or '' }}", "{{ doc.middle_name }}", "{{ doc.no_such_field }}", "{{ customer_name }}"):
			doc = frappe.get_doc(alimtalk.TEMPLATE, "TT_1")
			doc.variables[0].value = value
			doc.save()
			log = self.send()
			self.assertIsNone(self.sent, value)
			self.assertIn("#{고객명}", log.result_message)

	def test_text_is_sent_as_written(self):
		doc = frappe.get_doc(alimtalk.TEMPLATE, "TT_1")
		doc.variables[0].value = "<b>{{ '<주>한국 R&D' }}</b>"
		doc.save()
		self.send(reply(info={"mid": 1}))
		self.assertEqual(self.sent["message_1"], "<주>한국 R&D님, 청구 금액은 1,234,567원입니다.\r\n감사합니다.")

	def test_highlighted_title(self):
		self.sync(template(templtTitle="#{금액}번", templtSubtitle="신청이 완료되었습니다."))
		log = self.send(reply(info={"mid": 1}))
		self.assertEqual((self.sent["emtitle_1"], log.title), ("1,234,567번", "1,234,567번"))
		self.assertTrue(self.sent["fmessage_1"].startswith("신청이 완료되었습니다.\n1,234,567번\nA&B상사님"))

	def test_removed_variable_row_comes_back(self):
		doc = frappe.get_doc(alimtalk.TEMPLATE, "TT_1")
		doc.variables = doc.variables[1:]
		doc.save()
		self.assertEqual([v.variable for v in doc.variables], ["#{고객명}", "#{금액}", "#{문서}"])

	def test_notification_can_be_disabled_after_rejection(self):
		notification = self.notification().insert()
		self.sync(template(inspection="REJ"))
		notification.reload()
		notification.enabled = 0
		notification.save()

	def test_one_failed_result_does_not_block_others(self):
		logs = [self.send(reply(info={"mid": mid, "scnt": 1})) for mid in (901, 902)]
		row = {"msgid": "1", "phone": "+82 10-1234-5678", "rslt": "0", "rslt_message": "전송완료"}

		def post(url, data, **kwargs):
			return reply(list=[row]) if str(data["mid"]) == "901" else reply(code=-1, message="x")

		with patch("requests.post", post):
			alimtalk.refresh_results()
		self.assertEqual([frappe.db.get_value(alimtalk.LOG, log.name, "status") for log in logs], ["발송 성공", "발송 요청됨"])

	def test_sync_keeps_values_and_marks_removed(self):
		self.sync(template(content=CONTENT + "#{추가}"), template("TT_2", "REJ"))
		doc = frappe.get_doc(alimtalk.TEMPLATE, "TT_1")
		self.assertEqual([bool(v.value) for v in doc.variables], [True, True, False, True])
		self.assertEqual(frappe.db.get_value(alimtalk.TEMPLATE, "TT_2", "status"), "반려")
		with self.assertRaisesRegex(frappe.ValidationError, "#{추가}"):
			self.notification().insert()
		self.sync(template("TT_2"))
		with self.assertRaisesRegex(frappe.ValidationError, "삭제됨"):
			self.notification().insert()

	def test_plain_sms_is_unchanged(self):
		notification = self.notification()
		notification.kr_alimtalk_template = None
		with patch("frappe.email.doctype.notification.notification.send_via_sms_gateway") as sms:
			notification.insert().send(self.person)
		self.assertEqual(sms.call_args.kwargs["receiver_list"], ["010-1234-5678"])
