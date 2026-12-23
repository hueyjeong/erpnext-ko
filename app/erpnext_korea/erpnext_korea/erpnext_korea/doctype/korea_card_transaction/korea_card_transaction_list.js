frappe.listview_settings["Korea Card Transaction"] = {
	add_fields: ["status"],
	onload(listview) {
		const names = () => listview.get_checked_items(true);
		const call = (method, args) =>
			frappe.call({ method: `erpnext_korea.card.${method}`, args, type: "POST", freeze: true });
		const done = () => {
			listview.clear_checked_items();
			listview.refresh();
		};

		listview.page.add_inner_button("카드 내역 가져오기", () =>
			call("collect_now", { company: frappe.defaults.get_user_default("Company") }).then(done)
		);
		listview.page.add_action_item("계정과목 정하기", () =>
			frappe.prompt(
				[
					{
						fieldname: "expense_account",
						label: "계정과목",
						fieldtype: "Link",
						options: "Account",
						reqd: 1,
						get_query: () => ({
							filters: { is_group: 0, company: frappe.defaults.get_user_default("Company") },
						}),
					},
					{
						fieldname: "deductible",
						label: "부가세 공제",
						fieldtype: "Select",
						options: ["", "공제", "불공제"],
						description: "비워 두면 지금 값을 유지합니다.",
					},
				],
				(values) => call("set_account", { names: names(), ...values }).then(done),
				"계정과목 정하기"
			)
		);
		listview.page.add_action_item("전표 만들기", () => {
			const selected = names();
			frappe.confirm(`선택한 카드 내역 ${selected.length}건으로 전표를 만들어 확정하시겠습니까?`, async () => {
				const { message } = await call("make_journal_entries", { names: selected });
				frappe.msgprint({
					title: "전표 만들기",
					message: [`전표 ${message.made}건을 만들었습니다.`, ...message.errors].join("<br>"),
					indicator: message.errors.length ? "orange" : "green",
				});
				done();
			});
		});
		listview.page.add_action_item("제외", () => call("set_status", { names: names(), status: "제외" }).then(done));
		listview.page.add_action_item("미처리로 바꾸기", () =>
			call("set_status", { names: names(), status: "미처리" }).then(done)
		);
	},
};
