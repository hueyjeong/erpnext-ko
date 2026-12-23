// 급여 통화를 정하지 않은 직원은 통화 칸이 비어 저장되지 않습니다. 회사 통화를 넣습니다.
frappe.ui.form.on("Employee Advance", {
	refresh: (frm) => frm.trigger("company"),
	company: (frm) => {
		if (frm.is_new() && frm.doc.company && !frm.doc.currency) frm.set_value("currency", erpnext.get_currency(frm.doc.company));
	},
	employee: async (frm) => {
		if (!frm.doc.employee) return;
		const { message } = await frappe.db.get_value("Employee", frm.doc.employee, "salary_currency");
		await frm.set_value("currency", message?.salary_currency || erpnext.get_currency(frm.doc.company));
	},
});
