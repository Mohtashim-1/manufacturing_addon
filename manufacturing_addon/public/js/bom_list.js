// BOM list: select BOMs → Actions → BOM Edit → Add / Remove / Replace → new versions.

const BOM_LIST_EDIT_API = "manufacturing_addon.manufacturing_addon.utils.bom_list_edit";

frappe.listview_settings["BOM"] = Object.assign(frappe.listview_settings["BOM"] || {}, {
	onload(listview) {
		if (!frappe.model.can_write("BOM")) {
			return;
		}
		listview.page.add_actions_menu_item(__("BOM Edit"), () => {
			const selected = listview.get_checked_items(true);
			if (!selected.length) {
				frappe.msgprint(__("Select at least one BOM"));
				return;
			}
			open_bom_edit_dialog(listview, selected);
		});
	},
});

function open_bom_edit_dialog(listview, boms) {
	const dialog = new frappe.ui.Dialog({
		title: __("BOM Edit"),
		size: "large",
		fields: [
			{
				fieldtype: "Select",
				fieldname: "operation",
				label: __("Operation"),
				options: "Add\nRemove\nReplace",
				reqd: 1,
				default: "Add",
				onchange() {
					refresh_operation_fields(dialog);
					load_preview(dialog, boms);
				},
			},
			{
				fieldtype: "Link",
				fieldname: "item_code",
				label: __("Item"),
				options: "Item",
				onchange() {
					fill_uom(dialog, "item_code", "uom");
					load_preview(dialog, boms);
				},
			},
			{
				fieldtype: "Link",
				fieldname: "new_item_code",
				label: __("Replace With"),
				options: "Item",
				depends_on: "eval:doc.operation=='Replace'",
				onchange() {
					fill_uom(dialog, "new_item_code", "uom");
					load_preview(dialog, boms);
				},
			},
			{
				fieldtype: "Float",
				fieldname: "qty",
				label: __("Qty"),
				depends_on: "eval:doc.operation=='Add'",
				default: 1,
			},
			{
				fieldtype: "Float",
				fieldname: "new_qty",
				label: __("New Qty"),
				description: __("Leave blank to keep the current qty"),
				depends_on: "eval:doc.operation=='Replace'",
			},
			{
				fieldtype: "Link",
				fieldname: "uom",
				label: __("UOM"),
				options: "UOM",
				depends_on: "eval:doc.operation=='Add' || doc.operation=='Replace'",
			},
			{ fieldtype: "HTML", fieldname: "preview" },
		],
		primary_action_label: __("Confirm"),
		primary_action(values) {
			confirm_bom_edit(dialog, listview, boms, values);
		},
	});

	dialog.show();
	refresh_operation_fields(dialog);
	load_preview(dialog, boms);
}

function refresh_operation_fields(dialog) {
	const op = dialog.get_value("operation");
	dialog.set_df_property("item_code", "label", op === "Replace" ? __("Current Item") : __("Item"));
	dialog.set_df_property("item_code", "reqd", 1);
	dialog.set_df_property("new_item_code", "reqd", op === "Replace" ? 1 : 0);
	dialog.set_df_property("qty", "reqd", op === "Add" ? 1 : 0);
}

function fill_uom(dialog, item_field, uom_field) {
	const item_code = dialog.get_value(item_field);
	if (!item_code) {
		return;
	}
	frappe.call({
		method: `${BOM_LIST_EDIT_API}.get_item_uom`,
		args: { item_code },
		callback(r) {
			if (r.message) {
				dialog.set_value(uom_field, r.message);
			}
		},
	});
}

function load_preview(dialog, boms) {
	const operation = dialog.get_value("operation");
	const item_code = dialog.get_value("item_code");
	const new_item_code = dialog.get_value("new_item_code");
	const $wrap = dialog.fields_dict.preview.$wrapper;
	$wrap.html(`<p class="text-muted">${__("Loading selected BOMs...")}</p>`);

	frappe.call({
		method: `${BOM_LIST_EDIT_API}.get_bom_edit_preview`,
		args: {
			boms,
			operation,
			item_code: item_code || "",
			new_item_code: new_item_code || "",
		},
		callback(r) {
			render_preview($wrap, (r && r.message) || { rows: [] });
		},
	});
}

function render_preview($wrap, data) {
	const esc = frappe.utils.escape_html;
	const rows = data.rows || [];
	const body = rows
		.map((row) => {
			const qty =
				row.current_qty === null || row.current_qty === undefined
					? ""
					: format_number(row.current_qty);
			return `<tr>
				<td>${esc(row.bom || "")}</td>
				<td>${esc(row.item_name || row.item || "")}</td>
				<td class="text-right">${esc(qty)}</td>
				<td>${esc(row.status || "")}</td>
				<td>${esc(row.detail || "")}</td>
			</tr>`;
		})
		.join("");

	$wrap.html(`
		<div style="margin-top:8px;">
			<div style="font-weight:600;margin-bottom:6px;">${__("Selected BOMs")} (${rows.length})</div>
			<div style="max-height:280px;overflow:auto;border:1px solid var(--border-color);">
				<table class="table table-bordered" style="margin:0;font-size:12px;">
					<thead>
						<tr>
							<th>${__("BOM")}</th>
							<th>${__("Item")}</th>
							<th class="text-right">${__("Current Qty")}</th>
							<th>${__("Status")}</th>
							<th>${__("Detail")}</th>
						</tr>
					</thead>
					<tbody>${body || `<tr><td colspan="5">${__("No BOMs")}</td></tr>`}</tbody>
				</table>
			</div>
		</div>
	`);
}

function confirm_bom_edit(dialog, listview, boms, values) {
	const operation = values.operation;
	if (!values.item_code) {
		frappe.msgprint(__("Select an item"));
		return;
	}
	if (operation === "Add" && flt(values.qty) <= 0) {
		frappe.msgprint(__("Qty must be greater than 0"));
		return;
	}
	if (operation === "Replace" && !values.new_item_code) {
		frappe.msgprint(__("Select the replacement item"));
		return;
	}

	const summary =
		operation === "Add"
			? __("Add {0} to {1} BOM(s) and create new versions?", [values.item_code, boms.length])
			: operation === "Remove"
				? __("Remove {0} from {1} BOM(s) and create new versions?", [values.item_code, boms.length])
				: __("Replace {0} with {1} on {2} BOM(s) and create new versions?", [
						values.item_code,
						values.new_item_code,
						boms.length,
				  ]);

	frappe.confirm(summary, () => {
		frappe.call({
			method: `${BOM_LIST_EDIT_API}.apply_bom_edit`,
			args: {
				boms,
				operation,
				item_code: values.item_code,
				qty: values.qty,
				uom: values.uom,
				new_item_code: values.new_item_code,
				new_qty: values.new_qty,
			},
			freeze: true,
			freeze_message: __("Creating new BOM versions..."),
			callback(r) {
				const msg = r.message || {};
				const created = msg.created || [];
				const skipped = msg.skipped || [];
				const lines = [];
				if (created.length) {
					lines.push(`<b>${__("Created")}</b><br>` + created.map((x) => frappe.utils.escape_html(`${x.bom} → ${x.new_bom}`)).join("<br>"));
				}
				if (skipped.length) {
					lines.push(`<b>${__("Skipped")}</b><br>` + skipped.map((x) => frappe.utils.escape_html(`${x.bom}: ${x.detail || ""}`)).join("<br>"));
				}
				frappe.msgprint({
					title: __("BOM Edit Result"),
					message: lines.join("<br><br>") || __("No BOM was updated"),
					indicator: created.length ? "green" : "orange",
				});
				dialog.hide();
				listview.refresh();
			},
		});
	});
}
