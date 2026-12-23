frappe.ui.form.on("Korea Tax Invoice Settings", {
	refresh(frm) {
		frm.confirmed_provider = frm.doc.provider;
		if (!frm.is_new() && frm.doc.provider === "볼타" && (frm.doc.collect_purchases || frm.doc.collect_bank)) {
			frm.add_custom_button("지금 가져오기", () => frappe.call({ method: "erpnext_korea.collect.collect_now", args: { company: frm.doc.company }, freeze: true, type: "POST" }));
		}
	},
	provider(frm) {
		if (frm.doc.provider !== "팝빌" || frm.confirmed_provider === "팝빌") {
			frm.confirmed_provider = frm.doc.provider;
			return;
		}
		const previous = frm.confirmed_provider || "";
		frappe.confirm(
			"팝빌 연동은 실제 서비스로 <b>검증되지 않은 기능</b>입니다. 사용하시겠습니까?",
			() => (frm.confirmed_provider = "팝빌"),
			() => frm.set_value("provider", previous)
		);
	},
});
