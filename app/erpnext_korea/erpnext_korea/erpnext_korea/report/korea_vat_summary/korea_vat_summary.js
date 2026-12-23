frappe.query_reports["Korea VAT Summary"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{ fieldname: "side", label: "구분", fieldtype: "Select", options: "매출\n매입", default: "매출", reqd: 1 },
		{
			fieldname: "tax_type",
			label: "과세 유형",
			fieldtype: "Select",
			options: "세금계산서 (과세·영세율)\n계산서 (면세)",
			default: "세금계산서 (과세·영세율)",
			reqd: 1,
		},
		{
			fieldname: "from_date",
			label: "시작일",
			fieldtype: "Date",
			default: moment().startOf("quarter").format("YYYY-MM-DD"),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: "종료일",
			fieldtype: "Date",
			default: moment().endOf("quarter").format("YYYY-MM-DD"),
			reqd: 1,
		},
	],
	formatter(value, row, column, data, default_formatter) {
		const text = default_formatter(value, row, column, data);
		return data?.bold ? `<b>${text}</b>` : text;
	},
};
