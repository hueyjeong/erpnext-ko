frappe.ui.form.on("Korea Tax Invoice Settings", {
	refresh(frm) {
		// 팝빌은 검증하기 전이라 고를 수 없게 합니다.
		if (frm.doc.provider !== "팝빌") frm.set_df_property("provider", "options", ["볼타", "바로빌"]);
		if (frm.is_new()) return;
		if (frm.doc.purchase_provider || frm.doc.bank_provider) {
			frm.add_custom_button("지금 가져오기", () =>
				frappe.call({
					method: "erpnext_korea.collect.collect_now",
					args: { company: frm.doc.company },
					freeze: true,
					type: "POST",
				})
			);
		}
		if (frm.doc.card_provider) {
			frm.add_custom_button("카드 내역 가져오기", () =>
				frappe.call({ method: "erpnext_korea.card.collect_now", args: { company: frm.doc.company }, freeze: true, type: "POST" })
			);
		}
		const { doc } = frm;
		const pages = [
			["공동인증서 등록", "certificate", [doc.provider]],
			["홈택스 연결", "hometax", [doc.purchase_provider]],
			["계좌 등록", "bank", [doc.bank_provider]],
			["카드 등록", "card", [doc.card_provider]],
		];
		for (const [label, kind, providers] of pages) {
			if (providers.includes("바로빌")) frm.add_custom_button(label, () => open_barobill(frm, kind), "바로빌");
		}
	},
});

function open_barobill(frm, kind) {
	const page = window.open("", "_blank"); // 응답을 기다린 뒤에 열면 브라우저가 팝업으로 보고 막습니다.
	frappe
		.call({
			method: "erpnext_korea.collect.barobill_url",
			args: { company: frm.doc.company, kind },
			type: "POST",
		})
		.then(({ message }) => (page.location = message))
		.catch(() => page.close());
}
