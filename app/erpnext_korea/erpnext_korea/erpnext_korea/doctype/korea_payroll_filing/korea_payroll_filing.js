const KR_FILES = {
	withholding: "원천징수이행상황신고서",
	wage: "간이지급명세서 (근로소득)",
	freelancer: "간이지급명세서 (사업소득)",
	insurance: "4대보험 취득·상실 신고",
	severance: "퇴직소득 지급명세서 (1년분)",
};

frappe.ui.form.on("Korea Payroll Filing", {
	onload(frm) {
		if (!frm.is_new() || frm.doc.month) return;
		const month = moment().subtract(1, "month").format("YYYY-MM");
		frm.set_value({ month, attribution: month });
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button("다시 계산", () => {
			frm.dirty();
			frm.save();
		});
		for (const [kind, label] of Object.entries(KR_FILES)) {
			frm.add_custom_button(label, () => kr_download(frm, kind), "파일 만들기");
		}
	},
});

async function kr_download(frm, kind) {
	if (frm.is_dirty()) await frm.save();
	const year = kind === "severance" ? await kr_ask_year(frm) : undefined;
	const { message } = await frappe.call({
		method: "erpnext_korea.filing.make_file",
		args: { name: frm.doc.name, kind, year },
		freeze: true,
	});
	if (!message) return;
	const bytes = Uint8Array.from(atob(message.content), (c) => c.charCodeAt(0));
	const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
	Object.assign(document.createElement("a"), { href: url, download: message.file_name }).click();
	setTimeout(() => URL.revokeObjectURL(url), 1000);
	frappe.show_alert({ message: "주민등록번호가 들어 있는 파일입니다. 올린 뒤에는 지우세요.", indicator: "orange" }, 10);
	frm.reload_doc();
}

function kr_ask_year(frm) {
	// 다음 해 3월 10일까지 내므로 지급연월이 1~3월이면 지난해를 먼저 보여 줍니다.
	const [year, month] = frm.doc.month.split("-").map(Number);
	return new Promise((resolve) => {
		frappe.prompt(
			{ fieldname: "year", label: "퇴직한 해", fieldtype: "Int", reqd: 1, default: month <= 3 ? year - 1 : year },
			(values) => resolve(values.year),
			"퇴직소득 지급명세서",
			"파일 만들기"
		);
	});
}
