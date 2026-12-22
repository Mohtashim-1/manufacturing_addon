import frappe
from frappe import _
from frappe.utils import flt

from stock_addon.stock_addon.doctype.stock_entry.bom_comparison import compare_with_bom, get_bom_qty_per_unit

STATUSES = ("Added", "Removed", "Increased", "Decreased", "Same")


def execute(filters=None):
	filters = frappe._dict(filters or {})
	rows, entry_status = get_comparison_rows(filters)
	if filters.group_by == "Item":
		return item_columns(), group_by_item(rows), None, None, summary(rows, entry_status)
	return entry_columns(), rows, None, None, summary(rows, entry_status)


def get_comparison_rows(filters):
	conditions = {"docstatus": 1, "bom_no": ["is", "set"], "fg_completed_qty": [">", 0]}
	if filters.company:
		conditions["company"] = filters.company
	if filters.from_date and filters.to_date:
		conditions["posting_date"] = ["between", [filters.from_date, filters.to_date]]
	for field in ("bom_no", "stock_entry_type"):
		if filters.get(field):
			conditions[field] = filters.get(field)
	if filters.stock_entry:
		conditions["name"] = filters.stock_entry
	if filters.finished_item:
		conditions["bom_no"] = ["in", frappe.get_all("BOM", {"item": filters.finished_item}, pluck="name") or [""]]

	or_filters = None
	sales_orders = get_filter_sales_orders(filters)
	if sales_orders is not None:
		cost_centers = frappe.get_all(
			"Sales Order", {"name": ["in", sales_orders or [""]], "cost_center": ["is", "set"]}, pluck="cost_center"
		)
		or_filters = {
			"custom_against_sales_order": ["in", sales_orders or [""]],
			"custom_cost_center": ["in", cost_centers or [""]],
		}

	entries = frappe.get_list(
		"Stock Entry", filters=conditions, or_filters=or_filters, order_by="posting_date desc, name desc",
		fields=["name", "posting_date", "stock_entry_type", "bom_no", "company", "fg_completed_qty",
			"use_multi_level_bom", "custom_against_sales_order", "custom_cost_center"],
	)
	if not entries:
		return [], {}
	so_by_cost_center = dict(frappe.get_all(
		"Sales Order",
		{"docstatus": 1, "cost_center": ["in", list({e.custom_cost_center for e in entries if e.custom_cost_center}) or [""]]},
		["cost_center", "name"], as_list=True,
	))
	details = {}
	for row in frappe.get_all(
		"Stock Entry Detail", filters={"parent": ["in", [e.name for e in entries]], "parenttype": "Stock Entry"},
		fields=["parent", "item_code", "s_warehouse", "qty", "transfer_qty", "conversion_factor",
			"is_finished_item", "secondary_item_type"],
		order_by="idx",
	):
		details.setdefault(row.parent, []).append(row)

	boms, rows, entry_status = {}, [], {}
	wanted = set(filters.status or []) or (set(STATUSES) - {"Same"} if filters.changed_only else set(STATUSES))
	for entry in entries:
		key = (entry.bom_no, entry.company, entry.use_multi_level_bom)
		if key not in boms:
			boms[key] = get_bom_qty_per_unit(*key)
		compared = compare_with_bom(boms[key], flt(entry.fg_completed_qty), details.get(entry.name, []))
		entry_status[entry.name] = all(r.status == "Same" for r in compared)
		for r in compared:
			if r.status not in wanted or (filters.item_code and r.item_code != filters.item_code):
				continue
			r.update(stock_entry=entry.name, posting_date=entry.posting_date, stock_entry_type=entry.stock_entry_type,
				bom_no=entry.bom_no, fg_qty=entry.fg_completed_qty,
				sales_order=entry.custom_against_sales_order or so_by_cost_center.get(entry.custom_cost_center))
			rows.append(r)
	return rows, entry_status


def get_filter_sales_orders(filters):
	"""Sales Orders selected through the Order Sheet / Delivery Note filters, or None when neither is set."""
	sales_orders = None
	if filters.order_sheet:
		sales_orders = {frappe.db.get_value("Order Sheet", filters.order_sheet, "sales_order")} - {None, ""}
	if filters.delivery_note:
		dn_orders = set(frappe.get_all(
			"Delivery Note Item", {"parent": filters.delivery_note, "against_sales_order": ["is", "set"]},
			pluck="against_sales_order",
		))
		sales_orders = dn_orders if sales_orders is None else sales_orders & dn_orders
	return None if sales_orders is None else list(sales_orders)


def group_by_item(rows):
	grouped = {}
	for r in rows:
		g = grouped.setdefault(r.item_code, frappe._dict(
			item_code=r.item_code, stock_uom=r.stock_uom, entries=set(), bom_qty=0, entry_qty=0, difference=0,
			**{s.lower(): 0 for s in STATUSES},
		))
		g.entries.add(r.stock_entry)
		g.bom_qty += r.bom_qty
		g.entry_qty += r.entry_qty
		g.difference += r.difference
		g[r.status.lower()] += 1
	out = []
	for g in sorted(grouped.values(), key=lambda g: -abs(g.difference)):
		g.entries = len(g.entries)
		g.difference_pct = g.difference / g.bom_qty * 100 if g.bom_qty else None
		out.append(g)
	return out


def summary(rows, entry_status):
	changed = sum(1 for same in entry_status.values() if not same)
	counts = {s: sum(1 for r in rows if r.status == s) for s in STATUSES}
	return [
		{"label": _("Entries Checked"), "value": len(entry_status), "datatype": "Int", "indicator": "Blue"},
		{"label": _("No Change"), "value": len(entry_status) - changed, "datatype": "Int", "indicator": "Green"},
		{"label": _("With Changes"), "value": changed, "datatype": "Int", "indicator": "Red" if changed else "Green"},
		{"label": _("Added (+)"), "value": counts["Added"], "datatype": "Int", "indicator": "Blue"},
		{"label": _("Removed (−)"), "value": counts["Removed"], "datatype": "Int", "indicator": "Red"},
		{"label": _("Qty Increased"), "value": counts["Increased"], "datatype": "Int", "indicator": "Orange"},
		{"label": _("Qty Decreased"), "value": counts["Decreased"], "datatype": "Int", "indicator": "Orange"},
	]


def entry_columns():
	return [
		{"label": _("Stock Entry"), "fieldname": "stock_entry", "fieldtype": "Link", "options": "Stock Entry", "width": 170},
		{"label": _("Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 95},
		{"label": _("Type"), "fieldname": "stock_entry_type", "fieldtype": "Data", "width": 110},
		{"label": _("Sales Order"), "fieldname": "sales_order", "fieldtype": "Link", "options": "Sales Order", "width": 160},
		{"label": _("BOM"), "fieldname": "bom_no", "fieldtype": "Link", "options": "BOM", "width": 220},
		{"label": _("FG Qty"), "fieldname": "fg_qty", "fieldtype": "Float", "width": 90},
		{"label": _("Item"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 260},
		{"label": _("BOM Qty"), "fieldname": "bom_qty", "fieldtype": "Float", "precision": 3, "width": 110},
		{"label": _("Entry Qty"), "fieldname": "entry_qty", "fieldtype": "Float", "precision": 3, "width": 110},
		{"label": _("Difference"), "fieldname": "difference", "fieldtype": "Float", "precision": 3, "width": 110},
		{"label": _("UOM"), "fieldname": "stock_uom", "fieldtype": "Link", "options": "UOM", "width": 70},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 110},
	]


def item_columns():
	return [
		{"label": _("Item"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 280},
		{"label": _("UOM"), "fieldname": "stock_uom", "fieldtype": "Link", "options": "UOM", "width": 70},
		{"label": _("Entries"), "fieldname": "entries", "fieldtype": "Int", "width": 80},
		{"label": _("BOM Qty"), "fieldname": "bom_qty", "fieldtype": "Float", "precision": 3, "width": 120},
		{"label": _("Entry Qty"), "fieldname": "entry_qty", "fieldtype": "Float", "precision": 3, "width": 120},
		{"label": _("Difference"), "fieldname": "difference", "fieldtype": "Float", "precision": 3, "width": 120},
		{"label": _("Difference %"), "fieldname": "difference_pct", "fieldtype": "Percent", "width": 105},
		{"label": _("Added"), "fieldname": "added", "fieldtype": "Int", "width": 75},
		{"label": _("Removed"), "fieldname": "removed", "fieldtype": "Int", "width": 85},
		{"label": _("Increased"), "fieldname": "increased", "fieldtype": "Int", "width": 90},
		{"label": _("Decreased"), "fieldname": "decreased", "fieldtype": "Int", "width": 90},
		{"label": _("Same"), "fieldname": "same", "fieldtype": "Int", "width": 70},
	]
