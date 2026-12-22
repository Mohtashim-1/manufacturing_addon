# Copyright (c) 2026, Manufacturing Addon contributors
# License: MIT
"""Bulk BOM list edit: add, remove, or replace a raw material by creating a new BOM version."""

import json

import frappe
from frappe import _
from frappe.utils import cstr, flt


def _parse_boms(boms):
	if isinstance(boms, str):
		boms = json.loads(boms)
	names = []
	for name in boms or []:
		name = cstr(name).strip()
		if name and name not in names:
			names.append(name)
	return names


def _item_details(item_code):
	item_code = cstr(item_code).strip()
	if not item_code:
		return None
	return frappe.db.get_value(
		"Item",
		item_code,
		["name", "item_name", "stock_uom", "disabled", "is_stock_item"],
		as_dict=True,
	)


def _bom_rows(bom_name):
	return frappe.get_all(
		"BOM Item",
		filters={"parent": bom_name, "parenttype": "BOM"},
		fields=["name", "item_code", "qty", "uom", "idx"],
		order_by="idx asc",
	)


def _matching_qty(rows, item_code):
	qty = 0
	found = False
	for row in rows:
		if row.item_code == item_code:
			found = True
			qty += flt(row.qty)
	return found, qty


@frappe.whitelist()
def get_bom_edit_preview(boms, operation, item_code=None, new_item_code=None):
	"""Return selected BOMs and whether the chosen operation can run on each."""
	frappe.has_permission("BOM", "read", throw=True)
	operation = cstr(operation).strip().lower()
	if operation not in ("add", "remove", "replace"):
		frappe.throw(_("Operation must be Add, Remove, or Replace"))

	names = _parse_boms(boms)
	if not names:
		frappe.throw(_("Select at least one BOM"))

	item_code = cstr(item_code).strip()
	new_item_code = cstr(new_item_code).strip()
	preview = []
	common_items = {}

	for name in names:
		bom = frappe.db.get_value(
			"BOM",
			name,
			["name", "item", "item_name", "docstatus", "is_active", "is_default", "quantity"],
			as_dict=True,
		)
		if not bom:
			preview.append({"bom": name, "status": "Missing", "can_apply": 0, "detail": _("BOM not found")})
			continue

		rows = _bom_rows(name)
		for row in rows:
			common_items[row.item_code] = common_items.get(row.item_code, 0) + 1

		status = "Ready"
		detail = ""
		can_apply = 1
		current_qty = None

		if bom.docstatus != 1:
			status, can_apply, detail = "Skip", 0, _("Only submitted BOMs can get a new version")
		elif not bom.is_active:
			status, can_apply, detail = "Skip", 0, _("BOM is inactive")
		elif operation == "add" and item_code:
			found, current_qty = _matching_qty(rows, item_code)
			if found:
				status, can_apply, detail = "Skip", 0, _("Item already exists on this BOM")
		elif operation == "remove" and item_code:
			found, current_qty = _matching_qty(rows, item_code)
			if not found:
				status, can_apply, detail = "Skip", 0, _("Item is not on this BOM")
		elif operation == "replace" and item_code:
			found, current_qty = _matching_qty(rows, item_code)
			if not found:
				status, can_apply, detail = "Skip", 0, _("Item is not on this BOM")
			elif new_item_code and new_item_code != item_code:
				new_found, _new_qty = _matching_qty(rows, new_item_code)
				if new_found:
					status, can_apply, detail = "Skip", 0, _("New item already exists on this BOM")

		preview.append(
			{
				"bom": bom.name,
				"item": bom.item,
				"item_name": bom.item_name,
				"is_default": bom.is_default,
				"current_qty": current_qty,
				"status": status,
				"can_apply": can_apply,
				"detail": detail,
			}
		)

	items = [
		{"item_code": code, "bom_count": count}
		for code, count in sorted(common_items.items(), key=lambda x: (-x[1], x[0]))
	]
	return {"rows": preview, "items": items}


def _copy_bom_version(old_bom):
	src = frappe.get_doc("BOM", old_bom)
	new_bom = frappe.copy_doc(src)
	new_bom.name = None
	new_bom.docstatus = 0
	new_bom.amended_from = None
	new_bom.is_active = 1
	new_bom.is_default = 1
	return new_bom


def _apply_one(bom_name, operation, item_code, qty, uom, new_item_code, new_qty):
	preview = get_bom_edit_preview([bom_name], operation, item_code, new_item_code)["rows"][0]
	if not preview.get("can_apply"):
		return {"bom": bom_name, "ok": 0, "detail": preview.get("detail") or preview.get("status")}

	new_bom = _copy_bom_version(bom_name)

	if operation == "add":
		new_bom.append(
			"items",
			{
				"item_code": item_code,
				"qty": qty,
				"uom": uom or None,
			},
		)
	elif operation == "remove":
		kept = [row for row in new_bom.items if row.item_code != item_code]
		if not kept:
			return {"bom": bom_name, "ok": 0, "detail": _("Cannot remove the last raw material")}
		new_bom.set("items", kept)
	elif operation == "replace":
		for row in new_bom.items:
			if row.item_code != item_code:
				continue
			row.item_code = new_item_code
			row.item_name = None
			row.description = None
			if new_qty:
				row.qty = new_qty
			if uom:
				row.uom = uom
			# Force item fetch on validate
			row.rate = 0
			row.bom_no = None

	new_bom.insert()
	new_bom.submit()
	return {"bom": bom_name, "ok": 1, "new_bom": new_bom.name, "detail": _("Created {0}").format(new_bom.name)}


@frappe.whitelist()
def apply_bom_edit(boms, operation, item_code=None, qty=None, uom=None, new_item_code=None, new_qty=None):
	"""Create a new submitted default BOM version for each selected BOM."""
	frappe.has_permission("BOM", "write", throw=True)
	frappe.has_permission("BOM", "create", throw=True)
	frappe.has_permission("BOM", "submit", throw=True)

	operation = cstr(operation).strip().lower()
	if operation not in ("add", "remove", "replace"):
		frappe.throw(_("Operation must be Add, Remove, or Replace"))

	names = _parse_boms(boms)
	if not names:
		frappe.throw(_("Select at least one BOM"))
	if len(names) > 100:
		frappe.throw(_("Select 100 BOMs or fewer"))

	item_code = cstr(item_code).strip()
	new_item_code = cstr(new_item_code).strip()
	qty = flt(qty)
	new_qty = flt(new_qty)
	uom = cstr(uom).strip()

	if operation in ("add", "remove", "replace") and not item_code:
		frappe.throw(_("Select an item"))
	if operation == "add":
		if qty <= 0:
			frappe.throw(_("Qty must be greater than 0"))
		item = _item_details(item_code)
		if not item or item.disabled:
			frappe.throw(_("Item {0} is missing or disabled").format(item_code))
		if not uom:
			uom = item.stock_uom
	if operation == "replace":
		if not new_item_code:
			frappe.throw(_("Select the replacement item"))
		if new_item_code == item_code:
			frappe.throw(_("Replacement item must be different"))
		item = _item_details(new_item_code)
		if not item or item.disabled:
			frappe.throw(_("Item {0} is missing or disabled").format(new_item_code))
		if not uom:
			uom = item.stock_uom

	results = []
	for name in names:
		try:
			results.append(
				_apply_one(name, operation, item_code, qty, uom, new_item_code, new_qty)
			)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			results.append({"bom": name, "ok": 0, "detail": frappe.get_traceback().splitlines()[-1]})
			frappe.log_error(frappe.get_traceback(), f"BOM list edit failed: {name}")

	return {
		"created": [r for r in results if r.get("ok")],
		"skipped": [r for r in results if not r.get("ok")],
		"results": results,
	}


@frappe.whitelist()
def get_item_uom(item_code):
	item = _item_details(item_code)
	return (item.stock_uom if item else "") or ""
