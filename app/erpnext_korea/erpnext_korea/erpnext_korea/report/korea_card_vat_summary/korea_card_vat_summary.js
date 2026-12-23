frappe.query_reports["Korea Card VAT Summary"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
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
