frappe.ui.form.on("Korea Year End Settlement", {
	onload(frm) {
		if (!frm.is_new() || frm.doc.year) return;
		const year = moment().subtract(6, "months").year();
		frm.set_value({ year, payroll_date: moment([year + 1, 1, 1]).endOf("month").format("YYYY-MM-DD") });
	},
});
