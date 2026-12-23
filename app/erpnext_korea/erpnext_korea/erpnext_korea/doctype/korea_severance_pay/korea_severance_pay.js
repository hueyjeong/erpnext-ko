frappe.ui.form.on("Korea Severance Pay", {
	async employee(frm) {
		if (!frm.doc.employee) return;
		const { message } = await frappe.db.get_value("Employee", frm.doc.employee, ["date_of_joining", "relieving_date"]);
		frm.set_value({ start_date: message.date_of_joining, last_day: message.relieving_date });
	},
	refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus) return;
		frm.add_custom_button("급여명세서에서 다시 불러오기", async () => {
			frm.clear_table("wages");
			await frm.set_value({ annual_bonus: null, ordinary_daily_wage: null, irp_amount: null });
			frm.save();
		});
	},
});
