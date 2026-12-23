frappe.ui.form.on("Sales Invoice", {
	async refresh(frm) {
		if (frm.doc.docstatus !== 1 || !frappe.user.has_role("Accounts User")) return;
		const { message: state } = await frappe.call("erpnext_korea.tax_invoice.get_state", {
			sales_invoice: frm.doc.name,
		});
		if (!state.configured && !state.name) return;
		if (state.name) {
			const color = { "전송 성공": "green", "발행 실패": "red", "전송 실패": "red" }[state.status] || "orange";
			const test = state.is_test ? " (테스트)" : "";
			frm.dashboard.add_indicator(`전자세금계산서: ${state.status}${test}`, color);
			frm.add_custom_button(
				"발행 내역 보기",
				() => frappe.set_route("Form", "Korea Tax Invoice", state.name),
				"전자세금계산서"
			);
		}
		if (!state.can_issue) return;
		if (!state.amends) {
			frm.add_custom_button("발행", () => issue_tax_invoice(frm), "전자세금계산서");
			return;
		}
		frm.add_custom_button(
			"수정발행",
			() =>
				frappe.prompt(
					{
						fieldname: "reason",
						label: "수정 사유",
						fieldtype: "Select",
						options: ["환입", "계약의 해제", "공급가액 변동"],
						default: frm.doc.is_return ? "환입" : "공급가액 변동",
						reqd: 1,
						description:
							"환입: 물건을 돌려받은 경우<br>계약의 해제: 거래 전체를 취소한 경우<br>공급가액 변동: 금액만 늘거나 준 경우",
					},
					({ reason }) => issue_tax_invoice(frm, reason),
					"수정세금계산서 발행"
				),
			"전자세금계산서"
		);
	},
});

async function issue_tax_invoice(frm, reason) {
	const { message: p } = await frappe.call({
		method: "erpnext_korea.tax_invoice.preview",
		args: { sales_invoice: frm.doc.name, reason },
		freeze: true,
	});
	if (!p) return;
	const won = (value) => format_currency(value, "KRW");
	const notice = p.test_mode
		? "테스트 환경입니다. 국세청에는 신고되지 않습니다."
		: "<b>국세청에 실제로 신고되는 세금계산서를 발행합니다.</b>";
	const rows = [
		["공급받는자", frappe.utils.escape_html(p.buyer)],
		["작성일자", frappe.datetime.str_to_user(p.date)],
		...(p.reason ? [["수정 사유", p.reason], ["당초 승인번호", frappe.utils.escape_html(p.original)]] : []),
		["과세 형태", p.tax_type],
		["공급가액", won(p.supply)],
		["세액", won(p.tax)],
	];
	const table = rows.map(([k, v]) => `<tr><td>${k}</td><td class="text-right">${v}</td></tr>`).join("");
	frappe.confirm(`<p>${notice}</p><table class="table table-bordered">${table}</table>`, async () => {
		const { message: result } = await frappe.call({
			method: "erpnext_korea.tax_invoice.issue",
			args: { sales_invoice: frm.doc.name, test_mode: p.test_mode, reason },
			freeze: true,
			freeze_message: "전자세금계산서를 발행하는 중입니다.",
		});
		frappe.msgprint({
			title: result.status,
			message: frappe.utils.escape_html(result.message || "발행을 요청했습니다."),
			indicator: ["발행 실패", "확인 필요"].includes(result.status) ? "red" : "green",
		});
		frm.reload_doc();
	});
}
