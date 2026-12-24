import frappe
from frappe import _
from frappe.utils import getdate, nowdate
from erpnext.stock.utils import get_or_make_bin


def align_required_by(doc):
	doc_date = getdate(doc.get("transaction_date") or nowdate())
	for item in doc.get("items") or []:
		if not item.schedule_date or getdate(item.schedule_date) < doc_date:
			item.schedule_date = doc_date
	dates = [getdate(item.schedule_date) for item in doc.get("items") or [] if item.schedule_date]
	if dates and doc.meta.has_field("schedule_date"):
		doc.schedule_date = min(dates)


def _remove_draft_line(doctype, filters):
	links = frappe.get_all(doctype + " Item", filters={**filters, "docstatus": ["<", 2]},
		fields=["parent", "name"])
	if not links:
		return
	if len(links) != 1:
		frappe.throw(_("Multiple linked documents found. Resolve them before updating."))
	doc = frappe.get_doc(doctype, links[0].parent, for_update=True)
	doc.check_permission("write")
	if doc.docstatus or (doctype == "Purchase Order" and not doc.is_subcontracted):
		frappe.throw(_("Cannot change {0} {1}. Review and cancel it first.").format(doctype, doc.name))
	line = next((i for i in doc.items if i.name == links[0].name), None)
	if not line or any(line.get(k) != v for k, v in filters.items()):
		frappe.throw(_("Linked items changed. Reload and retry."))
	if len(doc.items) == 1:
		doc.check_permission("delete")
		doc.delete()
	else:
		doc.remove(line)
		align_required_by(doc)
		# These drafts were created with validation skipped, so a normal save
		# rejects dates and blank service items that were already on the draft.
		doc.flags.ignore_validate = True
		doc.flags.ignore_mandatory = True
		if hasattr(doc, "calculate_taxes_and_totals"):
			doc.calculate_taxes_and_totals()
		doc.save()
	return doc.name


def _request_row(plan, row):
	items = [i for i in plan.mr_items if i.item_code == row.production_item]
	if not items:
		return
	matches = [i for i in items if i.sub_assembly_item_reference == row.name]
	if len(matches) == 1:
		return matches[0]
	if (len(items) == 1 and not items[0].sub_assembly_item_reference
		and row.type_of_manufacturing == "Material Request"
		and sum(i.production_item == row.production_item for i in plan.sub_assembly_items) == 1
		and items[0].quantity == row.qty and items[0].warehouse == row.fg_warehouse):
		return items[0]
	frappe.throw(_("Cannot uniquely match the material requirement for this sub-assembly."))


def _linked_work_order(plan_name, row_name):
	return frappe.db.get_value(
		"Work Order",
		{"production_plan": plan_name, "production_plan_sub_assembly_item": row_name, "docstatus": ["<", 2]},
		"name",
	)


def _apply_row_change(plan, row, manufacturing_type, supplier):
	if manufacturing_type not in ("Subcontract", "In House", "Material Request"):
		frappe.throw(_("Invalid sub-assembly or manufacturing type."))
	if manufacturing_type == "Subcontract":
		if not supplier or not frappe.db.exists("Supplier", {"name": supplier, "disabled": 0}):
			frappe.throw(_("Select an active supplier for {0}.").format(row.production_item))
		frappe.get_doc("Supplier", supplier).check_permission("read")
	else:
		supplier = ""
	old = row.type_of_manufacturing
	if old == manufacturing_type and (row.supplier or "") == supplier:
		return None
	if plan.reserve_stock or row.qty <= 0 or row.stock_reserved_qty or row.wo_produced_qty or row.get("received_qty") or row.get("ordered_qty"):
		frappe.throw(_("Check stock reservations, ordered quantities and received quantities first."))
	work_order = _linked_work_order(plan.name, row.name)
	if work_order:
		frappe.throw(_("Resolve Work Order {0} before changing {1}.").format(work_order, row.production_item))
	if "Material Request" in (old, manufacturing_type):
		item = _request_row(plan, row)
		if item:
			if item.requested_qty or item.stock_reserved_qty or item.ordered_qty:
				frappe.throw(_("This requirement has already been requested, reserved or ordered."))
			_remove_draft_line("Material Request", {"production_plan": plan.name,
				"material_request_plan_item": item.name, "item_code": row.production_item})
			plan.remove(item)
	_remove_draft_line("Purchase Order", {
		"production_plan": plan.name,
		"production_plan_sub_assembly_item": row.name,
		"fg_item": row.production_item,
	})
	row.type_of_manufacturing = manufacturing_type
	row.supplier = supplier or None
	created_item = None
	if manufacturing_type == "Material Request":
		created_item = plan.append("mr_items", dict(item_code=row.production_item, item_name=row.item_name,
			description=row.description, quantity=row.qty, required_bom_qty=row.qty,
			warehouse=row.fg_warehouse, uom=frappe.get_cached_value("Item", row.production_item, "stock_uom"),
			conversion_factor=1, material_request_type="Purchase", sales_order=row.get("sales_order"),
			sub_assembly_item_reference=row.name, schedule_date=max(getdate(row.schedule_date), getdate())))
	return {"row": row, "old": old, "item": created_item, "supplier": supplier}


def _lock_plan(plan_name, modified):
	if "System Manager" not in frappe.get_roles():
		frappe.throw(_("Only System Managers can update sub-assemblies."), frappe.PermissionError)
	plan = frappe.get_doc("Production Plan", plan_name, for_update=True)
	plan.check_permission("write")
	plan.check_permission("submit")
	if plan.docstatus != 1 or plan.status in ("Closed", "Completed") or str(plan.modified) != modified:
		frappe.throw(_("Reload an open, submitted Production Plan before updating."))
	return plan


def _refresh_bins(plan, changes):
	for change in changes:
		row = change["row"]
		if row.fg_warehouse and "In House" in (change["old"], row.type_of_manufacturing):
			bin_name = get_or_make_bin(row.production_item, row.fg_warehouse)
			frappe.get_doc("Bin", bin_name, for_update=True).update_reserved_qty_for_for_sub_assembly()


def _create_follow_on_docs(plan, changes, po_series):
	created = []
	subcontracted = {}
	request_items = []
	for change in changes:
		row = change["row"]
		if row.type_of_manufacturing == "Subcontract":
			subcontracted.setdefault(change["supplier"], []).append(row)
		elif row.type_of_manufacturing == "Material Request" and change["item"]:
			request_items.append(change["item"])
	if subcontracted:
		if not po_series:
			frappe.throw(_("Select a Purchase Order series."))
		plan._validate_po_naming_series(po_series)
		orders = []
		plan.make_subcontracted_purchase_order(subcontracted, orders, po_series)
		created.extend(orders)
	if request_items:
		request = frappe.new_doc("Material Request")
		request.update(dict(company=plan.company, material_request_type="Purchase", transaction_date=nowdate()))
		for item in request_items:
			request.append("items", dict(item_code=item.item_code, qty=item.quantity, uom=item.uom,
				warehouse=item.warehouse, schedule_date=item.schedule_date, sales_order=item.sales_order,
				production_plan=plan.name, material_request_plan_item=item.name))
		request.run_method("set_missing_values")
		align_required_by(request)
		request.insert()
		created.append(request.name)
	return created


@frappe.whitelist()
def get_subassembly_update_rows(plan_name: str):
	if "System Manager" not in frappe.get_roles():
		frappe.throw(_("Only System Managers can update sub-assemblies."), frappe.PermissionError)
	plan = frappe.get_doc("Production Plan", plan_name)
	plan.check_permission("read")
	rows = []
	for row in plan.sub_assembly_items:
		work_order = _linked_work_order(plan.name, row.name)
		rows.append({
			"row_name": row.name,
			"idx": row.idx,
			"production_item": row.production_item,
			"qty": row.qty,
			"current_type": row.type_of_manufacturing,
			"manufacturing_type": row.type_of_manufacturing,
			"supplier": row.supplier or "",
			"work_order": work_order or "",
		})
	return rows


@frappe.whitelist(methods=["POST"])
def update_subassembly(plan_name: str, modified: str, row_name: str, manufacturing_type: str,
		supplier: str = "", po_series: str = ""):
	result = update_subassemblies(plan_name, modified, [{
		"row_name": row_name,
		"manufacturing_type": manufacturing_type,
		"supplier": supplier,
	}], po_series)
	created = result.get("created") or []
	return created[0] if created else None


@frappe.whitelist(methods=["POST"])
def update_subassemblies(plan_name: str, modified: str, rows, po_series: str = ""):
	if isinstance(rows, str):
		rows = frappe.parse_json(rows)
	if not rows:
		frappe.throw(_("No changes to update."))
	plan = _lock_plan(plan_name, modified)
	by_name = {row.name: row for row in plan.sub_assembly_items}
	changes = []
	for entry in rows:
		row = by_name.get(entry.get("row_name"))
		if not row:
			frappe.throw(_("Invalid sub-assembly or manufacturing type."))
		change = _apply_row_change(plan, row, entry.get("manufacturing_type"), entry.get("supplier") or "")
		if change:
			changes.append(change)
	if not changes:
		frappe.throw(_("No changes to update."))
	plan.set_status()
	plan.flags.ignore_validate_update_after_submit = True
	plan.save()
	_refresh_bins(plan, changes)
	created = _create_follow_on_docs(plan, changes, po_series)
	return {
		"changed": [change["row"].name for change in changes],
		"created": created,
	}
