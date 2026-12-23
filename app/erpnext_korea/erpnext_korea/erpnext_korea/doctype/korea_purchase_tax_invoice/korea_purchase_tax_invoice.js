frappe.ui.form.on("Korea Purchase Tax Invoice", {
	refresh(frm) {
		if (frm.doc.purchase_invoice || !frappe.model.can_create("Purchase Invoice")) return;
		const call = (method, args = {}) =>
			frappe.call({ method: `erpnext_korea.collect.${method}`, args: { name: frm.doc.name, ...args }, freeze: true });

		if (frm.doc.status === "제외") {
			frm.add_custom_button("제외 취소", () => call("set_excluded", { excluded: 0 }).then(() => frm.reload_doc()));
			return;
		}
		const make = async (create_supplier) => {
			const { message } = await call("make_purchase_invoice", { create_supplier });
			frappe.set_route("Form", "Purchase Invoice", message);
		};
		frm.add_custom_button("매입 청구서 만들기", async () => {
			const { message: supplier } = await call("find_supplier");
			if (supplier) return make(0);
			frappe.confirm(
				`사업자등록번호가 같은 공급업체가 없습니다. <b>${frappe.utils.escape_html(
					frm.doc.supplier_name
				)}</b>을(를) 공급업체로 등록하고 청구서를 만드시겠습니까?`,
				() => make(1)
			);
		}).addClass("btn-primary");
		frm.add_custom_button("기존 청구서에 연결", () =>
			frappe.prompt(
				{
					fieldname: "purchase_invoice",
					label: "매입 청구서",
					fieldtype: "Link",
					options: "Purchase Invoice",
					reqd: 1,
					get_query: () => ({
						filters: { company: frm.doc.company, docstatus: 1, base_net_total: frm.doc.supply_amount },
					}),
				},
				(values) => call("link_purchase_invoice", values).then(() => frm.reload_doc()),
				"기존 청구서에 연결"
			)
		);
		frm.add_custom_button("제외", () => call("set_excluded", { excluded: 1 }).then(() => frm.reload_doc()));
	},
});
