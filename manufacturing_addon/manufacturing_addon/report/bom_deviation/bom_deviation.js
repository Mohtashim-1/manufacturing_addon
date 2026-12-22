const BOM_DEVIATION_COLORS = {
	Added: "#1d4ed8",
	Removed: "#b91c1c",
	Increased: "#b45309",
	Decreased: "#b45309",
	Same: "#15803d",
};

frappe.query_reports["BOM Deviation"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "group_by",
			label: __("View"),
			fieldtype: "Select",
			options: ["Stock Entry", "Item"],
			default: "Stock Entry",
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "MultiSelectList",
			get_data: () =>
				["Added", "Removed", "Increased", "Decreased", "Same"].map((s) => ({ value: s, description: "" })),
		},
		{
			fieldname: "changed_only",
			label: __("Changed Only"),
			fieldtype: "Check",
			default: 1,
		},
		{ fieldname: "order_sheet", label: __("Order Sheet"), fieldtype: "Link", options: "Order Sheet" },
		{
			fieldname: "delivery_note",
			label: __("Delivery Note"),
			fieldtype: "Link",
			options: "Delivery Note",
			get_query: () => ({ filters: { docstatus: 1 } }),
		},
		{ fieldname: "stock_entry_type", label: __("Stock Entry Type"), fieldtype: "Link", options: "Stock Entry Type" },
		{ fieldname: "bom_no", label: __("BOM"), fieldtype: "Link", options: "BOM" },
		{ fieldname: "finished_item", label: __("Finished Item"), fieldtype: "Link", options: "Item" },
		{ fieldname: "item_code", label: __("Raw Material"), fieldtype: "Link", options: "Item" },
		{ fieldname: "stock_entry", label: __("Stock Entry"), fieldtype: "Link", options: "Stock Entry" },
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (!data) return value;
		if (column.fieldname === "status" && BOM_DEVIATION_COLORS[data.status]) {
			return `<span style="color:${BOM_DEVIATION_COLORS[data.status]};font-weight:600;">${value}</span>`;
		}
		if (column.fieldname === "difference" && data.difference) {
			const color = data.difference > 0 ? "#b45309" : "#b91c1c";
			const sign = data.difference > 0 ? "+" : "";
			return `<div style="text-align:right;color:${color};font-weight:600;">${sign}${format_number(data.difference, null, 3)}</div>`;
		}
		return value;
	},
};
