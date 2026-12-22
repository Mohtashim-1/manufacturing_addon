# Copyright (c) 2026, manufacturing_addon
# License: MIT
"""Push a new sub-assembly BOM version into selected parent BOMs.

Same mechanics as ERPNext's BOM Update Tool (replace bom_no, refresh exploded
items and cost up the tree, keep a Version entry), but limited to the parent
BOMs the user picks on the BOM form.
"""

import copy
import json

import frappe
from frappe import _

from erpnext.manufacturing.doctype.bom_update_log.bom_updation_utils import (
	get_ancestor_boms,
	get_bom_unit_cost,
)

# Above this many BOMs (selected + their ancestors) the update runs as a background job
SYNC_LIMIT = 25


def _other_versions(bom):
	item = frappe.db.get_value("BOM", bom, "item")
	return frappe.get_all(
		"BOM",
		filters={"item": item, "name": ["!=", bom], "docstatus": ["<", 2]},
		pluck="name",
	)


@frappe.whitelist()
def get_related_parent_boms(bom):
	"""Parent BOMs that still use another version of this BOM's item."""
	frappe.has_permission("BOM", "read", bom, throw=True)
	old_boms = _other_versions(bom)
	if not old_boms:
		return []

	return frappe.db.sql(
		"""
		SELECT
			p.name AS parent_bom, p.item AS parent_item, p.item_name AS parent_item_name,
			p.docstatus, p.is_active, p.is_default,
			GROUP_CONCAT(DISTINCT bi.bom_no ORDER BY bi.bom_no SEPARATOR ', ') AS current_bom,
			SUM(bi.qty) AS qty
		FROM `tabBOM Item` bi
		INNER JOIN `tabBOM` p ON p.name = bi.parent
		WHERE bi.parenttype = 'BOM' AND bi.bom_no IN %(old)s
			AND p.docstatus < 2 AND p.name != %(bom)s
		GROUP BY p.name
		ORDER BY p.is_active DESC, p.is_default DESC, p.modified DESC
		""",
		{"old": old_boms, "bom": bom},
		as_dict=True,
	)


@frappe.whitelist()
def update_related_boms(bom, parent_boms):
	"""Replace older versions of `bom` with `bom` in the selected parent BOMs."""
	frappe.has_permission("BOM", "write", throw=True)
	if isinstance(parent_boms, str):
		parent_boms = json.loads(parent_boms)

	new_bom = frappe.db.get_value("BOM", bom, ["docstatus", "is_active"], as_dict=True)
	if not new_bom or new_bom.docstatus != 1 or not new_bom.is_active:
		frappe.throw(_("BOM {0} must be submitted and active").format(bom))

	allowed = {r.parent_bom for r in get_related_parent_boms(bom)}
	parent_boms = [p for p in dict.fromkeys(parent_boms or []) if p in allowed]
	if not parent_boms:
		frappe.throw(_("Select at least one related BOM"))

	if len(_bom_update_order(parent_boms)) > SYNC_LIMIT:
		frappe.enqueue(
			_run_update,
			queue="long",
			timeout=3600,
			enqueue_after_commit=True,
			bom=bom,
			parent_boms=parent_boms,
			notify_user=frappe.session.user,
		)
		return {"queued": True, "count": len(parent_boms)}

	updated = _run_update(bom, parent_boms)
	return {"queued": False, "count": len(parent_boms), "total": updated}


def _bom_update_order(parent_boms):
	"""Selected BOMs plus their ancestors, each placed after the BOMs below it."""
	order = []
	for parent in parent_boms:
		for name in [parent, *get_ancestor_boms(parent, [])]:
			if name in order:
				order.remove(name)
			order.append(name)
	return order


def _run_update(bom, parent_boms, notify_user=None):
	old_boms = set(_other_versions(bom))
	unit_cost = get_bom_unit_cost(bom)
	selected = set(parent_boms)
	frappe.cache().delete_key("bom_children")

	try:
		order = _bom_update_order(parent_boms)
		for name in order:
			doc = frappe.get_doc("BOM", name, for_update=True)
			doc._doc_before_save = copy.deepcopy(doc)

			if name in selected:
				for row in doc.items:
					if row.bom_no in old_boms:
						row.bom_no = bom
						row.rate = unit_cost

			doc.update_exploded_items()  # rewrites BOM Explosion Item rows in the db
			doc.calculate_cost()
			doc.update_parent_cost()
			doc.db_update()
			for row in doc.items:
				row.db_update()
			doc.flags.updater_reference = {
				"doctype": "BOM",
				"docname": bom,
				"label": _("via Update Related BOMs"),
			}
			doc.save_version()
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		if not notify_user:
			raise
		frappe.log_error(title=_("Update Related BOMs failed for {0}").format(bom))
		frappe.publish_realtime(
			"msgprint",
			_("Update Related BOMs for {0} failed. See Error Log.").format(bom),
			user=notify_user,
		)
		return 0

	if notify_user:
		frappe.publish_realtime(
			"msgprint",
			_("{0} BOM(s) now use {1} ({2} BOMs recalculated).").format(len(parent_boms), bom, len(order)),
			user=notify_user,
		)
	return len(order)
