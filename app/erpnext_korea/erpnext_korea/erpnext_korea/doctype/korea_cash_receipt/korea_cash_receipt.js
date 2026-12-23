frappe.ui.form.on("Korea Cash Receipt", {
	refresh(frm) {
		const call = (method) =>
			frappe
				.call({ method: `erpnext_korea.cash_receipt.${method}`, args: { name: frm.doc.name }, type: "POST", freeze: true })
				.then(() => frm.reload_doc());
		if (["발행 요청", "확인 필요", "전송 중", "취소 중", "발행 완료"].includes(frm.doc.status)) {
			frm.add_custom_button("상태 확인", () => call("refresh"));
		}
		// 바로빌은 국세청에 전송하기 전에도 취소할 수 있습니다.
		if (frm.doc.status === "발행 완료" || (frm.doc.status === "전송 중" && frm.doc.provider === "바로빌")) {
			frm.add_custom_button("발행 취소", () =>
				frappe.confirm("이 현금영수증을 전액 취소하시겠습니까? 일부 취소는 지원하지 않습니다.", () => call("cancel"))
			);
		}
	},
});
