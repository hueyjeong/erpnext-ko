const KAKAO_POSTCODE = "https://t1.kakaocdn.net/mapjsapi/bundle/postcode/prod/postcode.v2.js";

frappe.ui.form.on("Address", {
	refresh(frm) {
		if (!frm.perm[0].write) return;
		frm.add_custom_button("주소 검색", () => search_address(frm));
	},
});

async function search_address(frm) {
	if (!window.kakao?.Postcode && !window.daum?.Postcode) {
		try {
			await $.ajax({ url: KAKAO_POSTCODE, dataType: "script", cache: true });
		} catch {
			frappe.msgprint("주소 검색 서비스에 연결하지 못했습니다. 주소를 직접 입력하세요.");
			return;
		}
	}
	const Postcode = window.kakao?.Postcode || window.daum.Postcode;
	const dialog = new frappe.ui.Dialog({ title: "주소 검색" });
	const holder = $('<div style="height: 460px">').appendTo(dialog.body)[0];
	const postcode = new Postcode({
		shorthand: false,
		width: "100%",
		height: "100%",
		async oncomplete(data) {
			dialog.hide();
			const full = data.userSelectedType === "J" ? data.jibunAddress : data.roadAddress || data.autoRoadAddress || data.address;
			const region = [data.sido, data.sigungu].filter(Boolean).join(" ");
			const detail = full.startsWith(region) ? full.slice(region.length).trim() : full;
			const building = [data.bname, data.buildingName].filter(Boolean).join(", ");
			await frm.set_value({
				country: "Korea, Republic of",
				pincode: data.zonecode,
				state: data.sigungu ? data.sido : "",
				city: data.sigungu || data.sido, // 세종시는 시/군/구가 없습니다.
				address_line1: building && data.userSelectedType === "R" ? `${detail} (${building})` : detail,
			});
			frm.scroll_to_field("address_line2");
		},
	});
	dialog.on_page_show = () => postcode.embed(holder); // 창이 화면에 나온 뒤에만 검색 화면을 넣을 수 있습니다.
	dialog.show();
}
