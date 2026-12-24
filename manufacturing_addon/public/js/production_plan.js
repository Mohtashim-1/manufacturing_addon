frappe.ui.form.on("Production Plan", {
	setup(frm) {
		console.log("[PP Custom] production_plan.js loaded for", frm.doc && frm.doc.name);
	},

	onload(frm) {
		frm.trigger("wrap_get_items_for_material_requests");
	},

	refresh(frm) {
		if (frm.doc.custom_order_sheet) {
			frm.add_custom_button(
				__("Order Sheet"),
				() => frappe.set_route("Form", "Order Sheet", frm.doc.custom_order_sheet),
				__("View")
			);
		}

		frm.trigger("wrap_get_items_for_material_requests");
		frm.trigger("render_excluded_mr_items");

		console.log("[PP Custom] refresh for", frm.doc && frm.doc.name, {
			docstatus: frm.doc && frm.doc.docstatus,
			status: frm.doc && frm.doc.status,
			po_items: frm.doc && frm.doc.po_items && frm.doc.po_items.length,
		});

		// Replace core button with custom button that asks for PO series
		setTimeout(() => {
			frm.page.remove_inner_button(__("Work Order / Subcontract PO"), __("Create"));
			frm.page.remove_inner_button(__("Work Order / Subcontract PO"), __("Create"));

			if (frm.doc.docstatus === 1 && frm.doc.po_items && frm.doc.status !== "Closed") {
				console.log("[PP Custom] adding custom Work Order / Subcontract PO button");
				frm.add_custom_button(
					__("Work Order / Subcontract PO"),
					() => {
						console.log("[PP Custom] make_work_order clicked for", frm.doc && frm.doc.name);
						frappe.model.with_doctype("Purchase Order", () => {
							console.log("[PP Custom] with_doctype callback entered");
							try {
								let meta = frappe.get_meta("Purchase Order");
								let docfield = null;
								if (meta && meta.get_field) {
									docfield = meta.get_field("naming_series");
								} else if (meta && meta.fields) {
									docfield = meta.fields.find((f) => f.fieldname === "naming_series");
								}
								console.log("[PP Custom] naming_series field:", docfield);
								let options = (docfield && docfield.options ? docfield.options.split("\n") : []).filter(Boolean);
								console.log("[PP Custom] options length:", options.length);

								if (!options.length) {
									console.log("[PP Custom] No PO naming series options found");
									frappe.msgprint(__("No naming series found for Purchase Order."));
									return;
								}

								console.log("[PP Custom] PO naming series options:", options);
								frappe.prompt(
									[
										{
											fieldname: "po_naming_series",
											label: __("Purchase Order Series"),
											fieldtype: "Select",
											options: options.join("\n"),
											reqd: 1,
										},
									],
									(values) => {
										console.log("[PP Custom] Selected PO series:", values && values.po_naming_series);
										frappe.call({
											method: "make_work_order",
											freeze: true,
											doc: frm.doc,
											args: { po_naming_series: values.po_naming_series },
											callback: function () {
												frm.reload_doc();
											},
										});
									},
									__("Select Purchase Order Series"),
									__("Create")
								);
								console.log("[PP Custom] Prompt opened");
							} catch (e) {
								console.error("[PP Custom] Error building prompt", e);
								frappe.msgprint(__("Error opening PO series prompt. Check console."));
							}
						});
					},
					__("Create")
				);
			} else {
				console.log("[PP Custom] conditions not met for custom button");
			}
		}, 0);
	},

	wrap_get_items_for_material_requests(frm) {
		if (frm._pp_mr_fetch_wrapped || !frm.events.get_items_for_material_requests) {
			return;
		}
		const original = frm.events.get_items_for_material_requests;
		frm.events.get_items_for_material_requests = function (frm, warehouses) {
			frappe.call({
				method:
					"erpnext.manufacturing.doctype.production_plan.production_plan.get_items_for_material_requests",
				freeze: true,
				args: {
					doc: frm.doc,
					warehouses: warehouses || [],
				},
				callback: function (r) {
					if (r.message) {
						const snapshot = (r.message || []).map((row) => ({
							item_code: row.item_code,
							item_name: row.item_name,
							quantity: row.quantity,
							uom: row.uom || row.stock_uom,
							warehouse: row.warehouse,
							material_request_type: row.material_request_type,
							description: row.description,
						}));
						frm.set_value("custom_mr_items_fetched_json", JSON.stringify(snapshot));
						frm.set_value("custom_excluded_mr_items_json", "[]");

						frm.set_value("mr_items", []);
						r.message.forEach((row) => {
							let d = frm.add_child("mr_items");
							for (let field in row) {
								if (field !== "name") {
									d[field] = row[field];
								}
							}
						});
					}
					refresh_field("mr_items");
					frm.trigger("render_excluded_mr_items");
				},
			});
		};
		// Keep a reference so we know we wrapped; original unused but intentional
		frm._pp_mr_fetch_original = original;
		frm._pp_mr_fetch_wrapped = true;
	},

	mr_items_remove(frm) {
		frm.trigger("render_excluded_mr_items");
	},

	mr_items_add(frm) {
		frm.trigger("render_excluded_mr_items");
	},

	render_excluded_mr_items(frm) {
		if (!frm.fields_dict.custom_excluded_mr_items_html) {
			return;
		}

		// Always show the section (including submitted / old plans)
		frm.set_df_property("custom_excluded_mr_items_html", "hidden", 0);
		frm.set_df_property("custom_excluded_mr_items_html", "depends_on", "");

		const wrapper = frm.fields_dict.custom_excluded_mr_items_html.$wrapper;
		wrapper.html(`<div class="text-muted" style="padding:8px 0;">${__("Loading removed purchase items...")}</div>`);

		frappe.call({
			method:
				"manufacturing_addon.manufacturing_addon.utils.production_plan_excluded_mr.get_excluded_mr_items_preview",
			args: { doc: frm.doc },
			callback: (r) => {
				if (!r.message) {
					wrapper.html(
						`<div class="text-muted">${__("Could not load removed purchase items.")}</div>`
					);
					return;
				}
				wrapper.html(r.message.html || "");
				if (r.message.used_live && r.message.fetched_count && !frm.doc.custom_mr_items_fetched_json) {
					// Keep client doc in sync after server persisted snapshot
					frm.refresh_field("custom_mr_items_fetched_json");
				}
				if (frm.fields_dict.custom_excluded_mr_items_json) {
					frm.doc.custom_excluded_mr_items_json = JSON.stringify(r.message.excluded || []);
				}
			},
			error: () => {
				wrapper.html(
					`<div class="text-danger">${__("Error loading removed purchase items.")}</div>`
				);
			},
		});
	},
});

function ensure_subassembly_dialog_style() {
	let style = document.getElementById("pp-subassembly-dialog-style");
	if (!style) {
		style = document.createElement("style");
		style.id = "pp-subassembly-dialog-style";
		document.head.appendChild(style);
	}
	style.textContent = `
		.pp-subassembly-dialog .modal-dialog { max-width: 96vw !important; width: 96vw !important; }
		.pp-subassembly-dialog .modal-body { max-height: 80vh; overflow: auto; }
		.pp-subassembly-dialog .pp-sa-toolbar { display: flex; gap: 12px; align-items: end; margin-bottom: 12px; }
		.pp-subassembly-dialog .pp-sa-toolbar .frappe-control { flex: 1; margin: 0; }
		.pp-subassembly-dialog .pp-sa-find { width: 280px; margin-bottom: 8px; }
		.pp-subassembly-dialog .pp-sa-wrap { max-height: 56vh; overflow: auto; border: 1px solid var(--table-border-color, #d1d8dd); border-radius: 8px; }
		.pp-subassembly-dialog .pp-sa-table { width: 100%; border-collapse: collapse; table-layout: fixed; background: #fff; }
		.pp-subassembly-dialog .pp-sa-table th { position: sticky; top: 0; z-index: 1; background: #f4f5f6; text-align: left; font-weight: 600; padding: 8px; border-bottom: 1px solid #d1d8dd; }
		.pp-subassembly-dialog .pp-sa-table td { padding: 6px 8px; border-bottom: 1px solid #eef0f2; vertical-align: middle; }
		.pp-subassembly-dialog .pp-sa-table .pp-sa-item { white-space: normal; line-height: 1.3; word-break: break-word; }
		.pp-subassembly-dialog .pp-sa-table select.pp-sa-type {
			appearance: auto !important;
			-webkit-appearance: menulist !important;
			width: 100%;
			height: 32px;
			padding: 0 8px;
			border: 1px solid #b8c0c8;
			border-radius: 6px;
			background: #fff;
			color: #1f272e;
			cursor: pointer;
		}
		.pp-subassembly-dialog .pp-sa-table select.pp-sa-type:disabled {
			background: #f4f5f6;
			color: #6c7680;
			cursor: not-allowed;
		}
		.pp-subassembly-dialog .pp-sa-table input[type="checkbox"] {
			width: 16px !important;
			height: 16px !important;
			margin: 0;
			cursor: pointer;
		}
		.pp-subassembly-dialog .pp-sa-supplier input,
		.pp-subassembly-dialog .pp-sa-supplier .control-value {
			width: 100%;
			min-height: 32px;
			border: 1px solid #b8c0c8;
			border-radius: 6px;
			background: #fff;
			padding: 4px 8px;
		}
		.pp-subassembly-dialog .pp-sa-table .frappe-control { margin: 0; }
		.pp-subassembly-dialog .pp-sa-changed td { background: #fff4ce; }
		.pp-subassembly-dialog .pp-sa-blocked td { background: #f8d7da; }
		.pp-subassembly-dialog .pp-sa-note { margin-top: 8px; color: #6c7680; }
		.pp-subassembly-dialog .col-check { width: 42px; text-align: center; }
		.pp-subassembly-dialog .col-qty { width: 90px; }
		.pp-subassembly-dialog .col-type { width: 170px; }
		.pp-subassembly-dialog .col-supplier { width: 230px; }
		.pp-subassembly-dialog .col-wo { width: 180px; }
	`;
}

function subassembly_row_changed(row) {
	if (row.manufacturing_type !== row.current_type) return true;
	if (row.manufacturing_type !== "Subcontract") return false;
	return (row.supplier || "") !== (row.original_supplier || "");
}

function paint_subassembly_row(dialog, row) {
	const tr = dialog.$wrapper.find(`tr[data-row="${row.row_name}"]`);
	tr.toggleClass("pp-sa-blocked", !!row.work_order);
	tr.toggleClass("pp-sa-changed", !row.work_order && subassembly_row_changed(row));
}

function render_subassembly_table(dialog) {
	const wrap = dialog.fields_dict.items_html.$wrapper;
	const rows = dialog._pp_rows || [];
	wrap.html(`
		<input type="text" class="form-control pp-sa-find" placeholder="${__("Find sub-assembly")}">
		<div class="pp-sa-wrap">
			<table class="pp-sa-table">
				<thead>
					<tr>
						<th class="col-check"><input type="checkbox" class="pp-sa-check-all"></th>
						<th>${__("Sub-Assembly")}</th>
						<th class="col-qty">${__("Qty")}</th>
						<th class="col-type">${__("Current Type")}</th>
						<th class="col-type">${__("New Type")}</th>
						<th class="col-supplier">${__("Supplier")}</th>
						<th class="col-wo">${__("Work Order")}</th>
					</tr>
				</thead>
				<tbody>
					${rows.map(row => `
						<tr data-row="${frappe.utils.escape_html(row.row_name)}">
							<td class="col-check"><input type="checkbox" class="pp-sa-check" ${row.work_order ? "disabled" : ""}></td>
							<td class="pp-sa-item">${frappe.utils.escape_html(row.idx + ". " + row.production_item)}</td>
							<td class="col-qty">${frappe.utils.escape_html(format_number(row.qty, null, 2))}</td>
							<td class="col-type">${frappe.utils.escape_html(row.current_type || "")}</td>
							<td class="col-type">
								<select class="pp-sa-type" ${row.work_order ? "disabled" : ""} title="${__("In House, Subcontract, Material Request")}">
									<option value="In House" ${row.manufacturing_type === "In House" ? "selected" : ""}>${__("In House")}</option>
									<option value="Subcontract" ${row.manufacturing_type === "Subcontract" ? "selected" : ""}>${__("Subcontract")}</option>
									<option value="Material Request" ${row.manufacturing_type === "Material Request" ? "selected" : ""}>${__("Material Request")}</option>
								</select>
							</td>
							<td class="col-supplier pp-sa-supplier"></td>
							<td class="col-wo">${frappe.utils.escape_html(row.work_order || "")}</td>
						</tr>
					`).join("")}
				</tbody>
			</table>
		</div>
		<div class="pp-sa-note">${__("Yellow rows are changed. Red rows have a Work Order and stay locked. Update saves the Sub-Assembly table and refreshes the linked draft Purchase Order or Material Request.")}</div>
	`);

	rows.forEach(row => {
		const tr = wrap.find(`tr[data-row="${row.row_name}"]`);
		const supplier = frappe.ui.form.make_control({
			df: {
				fieldtype: "Link",
				options: "Supplier",
				fieldname: "supplier",
				only_input: true,
				get_query: () => ({filters: {disabled: 0}}),
			},
			parent: tr.find(".pp-sa-supplier").get(0),
			only_input: true,
			render_input: true,
		});
		supplier.set_value(row.supplier || "");
		row._supplier = supplier;
		const bind_supplier = () => {
			supplier.$input?.off("change.ppentry").on("change.ppentry", () => {
				row.supplier = supplier.get_value() || "";
				paint_subassembly_row(dialog, row);
			});
		};
		const lock_supplier = () => {
			const locked = !!row.work_order || row.manufacturing_type !== "Subcontract";
			supplier.df.read_only = locked ? 1 : 0;
			supplier.refresh();
			supplier.$input?.prop("disabled", locked);
			bind_supplier();
		};
		lock_supplier();
		tr.find(".pp-sa-type").on("change", function () {
			row.manufacturing_type = this.value;
			if (row.manufacturing_type !== "Subcontract") {
				row.supplier = "";
				supplier.set_value("");
			} else if (!row.supplier) {
				row.supplier = row.original_supplier || "";
				supplier.set_value(row.supplier);
			}
			lock_supplier();
			paint_subassembly_row(dialog, row);
		});
		paint_subassembly_row(dialog, row);
	});

	wrap.find(".pp-sa-find").on("input", function () {
		const query = (this.value || "").toLowerCase();
		rows.forEach(row => {
			const text = `${row.idx} ${row.production_item} ${row.work_order || ""}`.toLowerCase();
			wrap.find(`tr[data-row="${row.row_name}"]`).toggle(!query || text.includes(query));
		});
	});
	wrap.find(".pp-sa-check-all").on("change", function () {
		const checked = this.checked;
		wrap.find("tbody tr:visible .pp-sa-check:not(:disabled)").prop("checked", checked);
	});
}

function highlight_updated_subassemblies(frm) {
	const key = "pp_subassembly_highlight_" + frm.doc.name;
	const names = JSON.parse(sessionStorage.getItem(key) || "[]");
	if (!names.length) return;
	sessionStorage.removeItem(key);
	const paint = () => {
		const grid = frm.fields_dict.sub_assembly_items?.grid;
		if (!grid) return;
		(grid.grid_rows || []).forEach(grid_row => {
			if (names.includes(grid_row.doc?.name)) {
				$(grid_row.row).css("background-color", "#fff4ce");
			}
		});
	};
	setTimeout(paint, 400);
	setTimeout(paint, 1200);
}

frappe.ui.form.on("Production Plan", {
	refresh(frm) {
		if (!frappe.user_roles.includes("System Manager")) return;
		if (frm.doc.docstatus !== 1 || ["Closed", "Completed"].includes(frm.doc.status)
			|| !frm.doc.sub_assembly_items?.length || !frm.perm[0]?.write || !frm.perm[0]?.submit) return;
		highlight_updated_subassemblies(frm);
		frm.add_custom_button(__("Update Sub-Assembly"), async () => {
			if (frm.is_dirty()) return frappe.msgprint(__("Save your changes first."));
			const modified = frm.doc.modified;
			await frappe.model.with_doctype("Purchase Order");
			const series = frappe.meta.get_docfield("Purchase Order", "naming_series")?.options || "";
			const loaded = await frappe.call({
				method: "manufacturing_addon.subassembly.get_subassembly_update_rows",
				args: {plan_name: frm.doc.name},
			});
			const source_rows = (loaded.message || []).map(r => ({
				...r,
				original_supplier: r.supplier || "",
			}));
			ensure_subassembly_dialog_style();
			const dialog = new frappe.ui.Dialog({
				title: __("Update Sub-Assembly"),
				size: "extra-large",
				fields: [
					{fieldname: "apply_type", label: __("Set Type for Selected"), fieldtype: "Select",
						options: "\nIn House\nSubcontract\nMaterial Request"},
					{fieldtype: "Column Break"},
					{fieldname: "apply_supplier", fieldtype: "Link", options: "Supplier", label: __("Set Supplier for Selected"),
						get_query: () => ({filters: {disabled: 0}})},
					{fieldtype: "Column Break"},
					{fieldname: "po_series", label: __("Purchase Order Series"), fieldtype: "Select",
						options: "\n" + series.trim()},
					{fieldtype: "Column Break"},
					{fieldname: "apply_selected", fieldtype: "Button", label: __("Apply to Selected Rows")},
					{fieldtype: "Section Break"},
					{fieldname: "items_html", fieldtype: "HTML"},
				],
				primary_action_label: __("Update"),
				primary_action() {
					const rows = dialog._pp_rows || [];
					rows.forEach(row => {
						if (row._supplier) row.supplier = row._supplier.get_value() || "";
					});
					const changed = rows.filter(subassembly_row_changed);
					if (!changed.length) return frappe.msgprint(__("No changes to update."));
					const blocked = changed.filter(r => r.work_order);
					if (blocked.length) {
						return frappe.msgprint(__("Resolve the linked Work Order before changing: {0}",
							[blocked.map(r => r.production_item).join(", ")]));
					}
					const missing_supplier = changed.filter(r => r.manufacturing_type === "Subcontract" && !r.supplier);
					if (missing_supplier.length) {
						return frappe.msgprint(__("Select a supplier for subcontract rows."));
					}
					if (changed.some(r => r.manufacturing_type === "Subcontract") && !dialog.get_value("po_series")) {
						return frappe.msgprint(__("Select a Purchase Order series."));
					}
					return frappe.call({
						method: "manufacturing_addon.subassembly.update_subassemblies",
						args: {
							plan_name: frm.doc.name,
							modified,
							po_series: dialog.get_value("po_series") || "",
							rows: changed.map(r => ({
								row_name: r.row_name,
								manufacturing_type: r.manufacturing_type,
								supplier: r.manufacturing_type === "Subcontract" ? r.supplier : "",
							})),
						},
						freeze: true,
						callback({message}) {
							dialog.hide();
							sessionStorage.setItem("pp_subassembly_highlight_" + frm.doc.name, JSON.stringify(message.changed || []));
							const created = (message.created || []).join(", ");
							frappe.show_alert({indicator: "green", message: created
								? __("Updated {0} rows. Created draft {1}", [changed.length, created])
								: __("Updated {0} rows", [changed.length])});
							frm.reload_doc();
						}
					});
				}
			});
			dialog._pp_rows = source_rows;
			dialog.fields_dict.apply_selected.$input.on("click", () => {
				const next_type = dialog.get_value("apply_type");
				const next_supplier = dialog.get_value("apply_supplier");
				const selected = dialog.$wrapper.find(".pp-sa-check:checked").closest("tr").map((_, tr) => tr.dataset.row).get();
				if (!selected.length) return frappe.msgprint(__("Tick the rows to update."));
				if (!next_type && !next_supplier) return frappe.msgprint(__("Set a type or supplier first."));
				source_rows.forEach(row => {
					if (!selected.includes(row.row_name) || row.work_order) return;
					if (next_type) row.manufacturing_type = next_type;
					if (next_supplier) row.supplier = next_supplier;
					if (row.manufacturing_type !== "Subcontract") row.supplier = "";
					const tr = dialog.$wrapper.find(`tr[data-row="${row.row_name}"]`);
					tr.find(".pp-sa-type").val(row.manufacturing_type);
					row._supplier?.set_value(row.supplier || "");
					const locked = row.manufacturing_type !== "Subcontract";
					if (row._supplier) {
						row._supplier.df.read_only = locked ? 1 : 0;
						row._supplier.refresh();
						row._supplier.$input?.prop("disabled", locked);
						row._supplier.$input?.off("change.ppentry").on("change.ppentry", () => {
							row.supplier = row._supplier.get_value() || "";
							paint_subassembly_row(dialog, row);
						});
					}
					paint_subassembly_row(dialog, row);
				});
			});
			dialog.$wrapper.addClass("pp-subassembly-dialog");
			dialog.$wrapper.find(".modal-dialog").addClass("pp-subassembly-dialog-wide");
			dialog.show();
			render_subassembly_table(dialog);
		});
	}
});
