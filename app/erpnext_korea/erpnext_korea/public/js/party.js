["Customer", "Supplier"].forEach((doctype) =>
	frappe.ui.form.on(doctype, {
		refresh(frm) {
			if (frm.is_new() || !frm.doc.tax_id || !frm.perm[0].write) return;
			const args = { doctype, name: frm.doc.name };
			frm.add_custom_button(
				"휴폐업 확인",
				async () => {
					const { message } = await frappe.call({
						method: "erpnext_korea.collect.check_business_status",
						args,
						freeze: true,
					});
					await frm.reload_doc();
					frappe.msgprint({
						title: "사업자등록 상태",
						message: message.status,
						indicator: message.active ? "green" : "red",
					});
				},
				"사업자 조회"
			);
			frm.add_custom_button(
				"사업자 정보 채우기",
				() =>
					frappe.confirm(
						"사업자등록번호로 대표자명, 업태, 종목, 주소를 찾아 비어 있는 칸을 채웁니다. 볼타 포인트가 차감됩니다. 계속하시겠습니까?",
						async () => {
							const { message } = await frappe.call({
								method: "erpnext_korea.collect.fill_business_profile",
								args,
								freeze: true,
							});
							await frm.reload_doc();
							const filled = message.filled.join(", ") || "없음";
							const masked = message.masked.length
								? `<br>일부가 가려져 있어 직접 입력할 항목: ${message.masked.join(", ")}`
								: "";
							frappe.msgprint(
								`조회한 상호: ${frappe.utils.escape_html(message.organization || "")}<br>채운 항목: ${filled}${masked}`
							);
						}
					),
				"사업자 조회"
			);
		},
	})
);
