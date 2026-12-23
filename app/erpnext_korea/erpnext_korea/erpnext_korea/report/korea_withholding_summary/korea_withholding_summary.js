frappe.query_reports["Korea Withholding Summary"] = {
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
			fieldname: "month",
			label: "지급연월 (예: 2026-12)",
			fieldtype: "Data",
			default: moment().subtract(1, "month").format("YYYY-MM"),
			reqd: 1,
		},
	],
	formatter(value, row, column, data, default_formatter) {
		const text = default_formatter(value, row, column, data);
		return data?.bold ? `<b>${text}</b>` : text;
	},
};
