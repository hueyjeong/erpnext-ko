frappe.ui.form.on("Korea Alimtalk Settings", {
	refresh(frm) {
		if (!frm.doc.enabled) return;
		frm.add_custom_button("템플릿 가져오기", async () => {
			const { message } = await frappe.call({
				method: "erpnext_korea.alimtalk.sync_templates",
				type: "POST",
				freeze: true,
			});
			frappe.msgprint(`템플릿 ${message}개를 가져왔습니다. 각 템플릿에서 변수에 넣을 값을 정하세요.`);
		});
	},
});
