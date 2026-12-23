frappe.ui.form.on("Korea Card Transaction", {
	setup(frm) {
		frm.set_query("expense_account", () => ({ filters: { is_group: 0, company: frm.doc.company } }));
		frm.set_query("cost_center", () => ({ filters: { is_group: 0, company: frm.doc.company } }));
	},
	refresh(frm) {
		if (frm.is_new() || frm.doc.status === "전표 완료") return;
		const call = (method, args = {}) =>
			frappe
				.call({ method: `erpnext_korea.card.${method}`, args: { names: [frm.doc.name], ...args }, type: "POST", freeze: true })
				.then(({ message }) => {
					if (message?.errors?.length) frappe.msgprint(message.errors.join("<br>"));
					return frm.reload_doc();
				});
		if (frm.doc.status !== "미처리") {
			const label = frm.doc.status === "제외" ? "제외 취소" : "확인 완료";
			frm.add_custom_button(label, () => call("set_status", { status: "미처리" }));
			return;
		}
		frm.add_custom_button("전표 만들기", () =>
			frm.is_dirty() ? frappe.msgprint("먼저 저장하세요.") : call("make_journal_entries")
		).addClass("btn-primary");
		frm.add_custom_button("제외", () => call("set_status", { status: "제외" }));
	},
	deductible(frm) {
		// 부가세를 알려 주지 않는 카드사도 있어, 공제를 켜면 합계의 1/11로 채웁니다.
		if (frm.doc.deductible && !frm.doc.tax_amount) {
			frm.set_value("tax_amount", Math.round((frm.doc.total_amount - (frm.doc.service_charge || 0)) / 11));
		}
	},
});
