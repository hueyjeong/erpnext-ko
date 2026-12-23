frappe.ui.form.on("Korea Tax Invoice Settings", {
	refresh(frm) {
		frm.confirmed_provider = frm.doc.provider;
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
