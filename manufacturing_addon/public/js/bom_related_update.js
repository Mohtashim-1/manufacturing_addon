// "Update Related BOMs": push this (new) sub-assembly BOM version into the parent
// BOMs that still use an older version of the same item. User picks the parents.
frappe.ui.form.on("BOM", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1 || !frm.doc.is_active || !frappe.model.can_write("BOM")) {
			return;
		}
		frm.add_custom_button(__("Update Related BOMs"), () => show_related_bom_dialog(frm));
	},
});

const RELATED_BOM_METHOD = "manufacturing_addon.manufacturing_addon.utils.bom_related_update";

function show_related_bom_dialog(frm) {
	frappe.call({
		method: `${RELATED_BOM_METHOD}.get_related_parent_boms`,
		args: { bom: frm.doc.name },
		freeze: true,
		callback(r) {
			const rows = r.message || [];
			if (!rows.length) {
				frappe.msgprint(
					__("No parent BOM uses another version of {0}.", [frm.doc.item.bold()])
				);
				return;
			}
			open_dialog(frm, rows);
		},
	});
}

function open_dialog(frm, rows) {
	const d = new frappe.ui.Dialog({
		title: __("Update Related BOMs"),
		size: "extra-large",
		fields: [
			{
				fieldtype: "HTML",
				fieldname: "intro",
				options: `<p class="text-muted">${__(
					"These BOMs use an older version of {0}. Selected BOMs will use {1}; their costs and exploded items (and those of BOMs above them) are recalculated.",
					[frappe.utils.escape_html(frm.doc.item).bold(), frappe.utils.escape_html(frm.doc.name).bold()]
				)}</p>`,
			},
			{ fieldtype: "Data", fieldname: "search", placeholder: __("Search BOM / Item...") },
			{ fieldtype: "HTML", fieldname: "list" },
		],
		primary_action_label: __("Update Selected"),
		primary_action() {
			const selected = $list
				.find("input.rb-row:checked")
				.map((i, el) => $(el).attr("data-bom"))
				.get();
			if (!selected.length) {
				frappe.msgprint(__("Select at least one BOM"));
				return;
			}
			frappe.confirm(
				__("Replace the old version with {0} in {1} BOM(s)?", [frm.doc.name, selected.length]),
				() => run_update(frm, d, selected)
			);
		},
	});

	const esc = frappe.utils.escape_html;
	const yes_no = (v) => (v ? __("Yes") : __("No"));
	const body = rows
		.map(
			(r) => `<tr data-search="${esc(
				`${r.parent_bom} ${r.parent_item} ${r.parent_item_name || ""}`.toLowerCase()
			)}">
				<td><input type="checkbox" class="rb-row" data-bom="${esc(r.parent_bom)}" ${
				r.is_active ? "checked" : ""
			}></td>
				<td><a href="${frappe.utils.get_form_link("BOM", r.parent_bom)}" target="_blank">${esc(r.parent_bom)}</a></td>
				<td>${esc(r.parent_item_name || r.parent_item)}</td>
				<td>${esc(r.current_bom)}</td>
				<td class="text-right">${format_number(r.qty)}</td>
				<td>${r.docstatus === 1 ? __("Submitted") : __("Draft")}</td>
				<td>${yes_no(r.is_active)}</td>
				<td>${yes_no(r.is_default)}</td>
			</tr>`
		)
		.join("");

	const $list = $(`
		<div style="max-height:55vh;overflow:auto;">
		<table class="table table-bordered table-condensed" style="font-size:12px;">
			<thead><tr>
				<th style="width:30px;"><input type="checkbox" class="rb-all"></th>
				<th>${__("Parent BOM")}</th><th>${__("Item")}</th><th>${__("Current Sub BOM")}</th>
				<th class="text-right">${__("Qty")}</th><th>${__("Status")}</th>
				<th>${__("Active")}</th><th>${__("Default")}</th>
			</tr></thead>
			<tbody>${body}</tbody>
		</table></div>
		<div class="text-muted small rb-count"></div>`).appendTo(d.fields_dict.list.$wrapper);

	const update_count = () => {
		const n = $list.find("input.rb-row:checked").length;
		$list.filter(".rb-count").text(__("{0} of {1} selected", [n, rows.length]));
	};

	// "select all" only touches rows visible under the current search
	$list.find("input.rb-all").on("change", function () {
		$list.find("tbody tr:visible input.rb-row").prop("checked", this.checked);
		update_count();
	});
	$list.on("change", "input.rb-row", update_count);

	d.fields_dict.search.$input.on("input", function () {
		const q = (this.value || "").toLowerCase().trim();
		$list.find("tbody tr").each(function () {
			$(this).toggle(!q || $(this).attr("data-search").includes(q));
		});
	});

	update_count();
	d.show();
}

function run_update(frm, d, selected) {
	frappe.call({
		method: `${RELATED_BOM_METHOD}.update_related_boms`,
		args: { bom: frm.doc.name, parent_boms: selected },
		freeze: true,
		freeze_message: __("Updating {0} BOM(s)...", [selected.length]),
		callback(r) {
			if (r.exc) return;
			d.hide();
			const res = r.message || {};
			if (res.queued) {
				frappe.msgprint(
					__(
						"Updating {0} BOM(s) in the background. You will get a message when it is done.",
						[res.count]
					)
				);
			} else {
				frappe.show_alert({
					message: __("{0} BOM(s) now use {1} ({2} recalculated)", [
						res.count,
						frm.doc.name,
						res.total,
					]),
					indicator: "green",
				});
			}
		},
	});
}
