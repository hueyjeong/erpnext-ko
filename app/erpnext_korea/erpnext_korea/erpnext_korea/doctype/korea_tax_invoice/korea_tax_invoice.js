frappe.ui.form.on("Korea Tax Invoice", {
	refresh(frm) {
		if (["발행 요청", "확인 필요", "전송 중"].includes(frm.doc.status)) {
			frm.add_custom_button("상태 확인", () =>
				frm.call({
					method: "erpnext_korea.tax_invoice.refresh",
					args: { name: frm.doc.name },
					freeze: true,
				}).then(() => frm.reload_doc())
			);
		}
		if (frm.doc.status === "확인 필요" && frappe.user.has_role("Accounts Manager")) {
			frm.add_custom_button("실패로 처리", () =>
				frappe.confirm(
					"발행 서비스 사이트에서 이 세금계산서가 <b>발행되지 않은 것을 직접 확인</b>했습니까? 이미 발행됐다면 두 번 신고될 수 있습니다.",
					() =>
						frappe
							.call({
								method: "erpnext_korea.tax_invoice.mark_failed",
								args: { name: frm.doc.name },
								freeze: true,
							})
							.then(() => frm.reload_doc())
				)
			);
		}
	},
});
