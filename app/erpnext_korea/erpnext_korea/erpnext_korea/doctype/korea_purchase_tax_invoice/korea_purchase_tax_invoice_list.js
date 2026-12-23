frappe.listview_settings["Korea Purchase Tax Invoice"] = {
	add_fields: ["status"],
	onload(listview) {
		listview.page.add_inner_button("지금 가져오기", async () => {
			await frappe.call({ method: "erpnext_korea.collect.collect_now", args: { company: frappe.defaults.get_user_default("Company") }, freeze: true, type: "POST" });
			listview.refresh();
		});
	},
};
