frappe.ui.form.on("Sales Invoice", {
	async refresh(frm) {
		if (frm.doc.docstatus !== 1 || !frappe.user.has_role("Accounts User")) return;
		const group = "현금영수증";
		const { message: state } = await frappe.call("erpnext_korea.cash_receipt.get_state", {
			sales_invoice: frm.doc.name,
		});
		if (state.name) {
			const color = { "발행 완료": "green", "발행 실패": "red", "취소 완료": "gray" }[state.status] || "orange";
			frm.dashboard.add_indicator(`현금영수증: ${state.status}${state.is_test ? " (테스트)" : ""}`, color);
			frm.add_custom_button(
				"발행 내역 보기",
				() => frappe.set_route("Form", "Korea Cash Receipt", state.name),
				group
			);
		}
		if (state.can_issue) frm.add_custom_button("발행", () => issue_cash_receipt(frm), group);
	},
});

async function issue_cash_receipt(frm) {
	const { message: p } = await frappe.call({
		method: "erpnext_korea.cash_receipt.preview",
		args: { sales_invoice: frm.doc.name },
		freeze: true,
	});
	if (!p) return;
	const won = (value) => format_currency(value, "KRW");
	const kinds = ["소득공제 (휴대폰)", "지출증빙 (휴대폰)", "지출증빙 (사업자등록번호)", "자진발급"];
	const default_number = (kind) => (kind === kinds[2] ? p.tax_id : p.phone) || "";
	const unpaid = p.outstanding > 0 ? `<p class="text-danger">아직 받지 않은 금액이 ${won(p.outstanding)} 있습니다.</p>` : "";
	const dialog = new frappe.ui.Dialog({
		title: "현금영수증 발행",
		fields: [
			{
				fieldname: "notice",
				fieldtype: "HTML",
				options: `<p>${
					p.test_mode ? "테스트 환경입니다. 국세청에는 신고되지 않습니다." : "<b>국세청에 실제로 신고되는 현금영수증을 발행합니다.</b>"
				}</p>${unpaid}<p>공급가액 ${won(p.supply)}, 부가세 ${won(p.tax)}, 면세 ${won(p.exempt)}<br><b>합계 ${won(p.total)}</b>${p.adjusted ? " (반품과 단가 조정을 반영한 금액)" : ""}</p>`,
			},
			{
				fieldname: "kind",
				fieldtype: "Select",
				label: "발급 유형",
				options: kinds,
				default: kinds[0],
				reqd: 1,
				onchange: () => dialog.set_value("number", default_number(dialog.get_value("kind"))),
			},
			{
				fieldname: "number",
				fieldtype: "Data",
				label: "휴대폰 번호 또는 사업자등록번호",
				default: default_number(kinds[0]),
				depends_on: "eval:doc.kind!=='자진발급'",
				mandatory_depends_on: "eval:doc.kind!=='자진발급'",
			},
		],
		primary_action_label: "발행",
		async primary_action(values) {
			dialog.hide();
			const { message: result } = await frappe.call({
				method: "erpnext_korea.cash_receipt.issue",
				args: { sales_invoice: frm.doc.name, test_mode: p.test_mode, ...values },
				freeze: true,
				freeze_message: "현금영수증을 발행하는 중입니다.",
			});
			frappe.msgprint({
				title: result.status,
				message: frappe.utils.escape_html(result.message || "발행을 요청했습니다. 결과는 발행 내역에서 확인하세요."),
				indicator: ["발행 실패", "확인 필요"].includes(result.status) ? "red" : "green",
			});
			frm.reload_doc();
		},
	});
	dialog.show();
}
