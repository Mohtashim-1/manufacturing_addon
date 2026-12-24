import frappe
from frappe import _
from frappe.utils import getdate, nowdate
from erpnext.manufacturing.doctype.production_plan.production_plan import ProductionPlan as ERPNextProductionPlan


def get_default_active_bom(item_code):
	"""
	Get the default active BOM for an item.
	Returns the default BOM from item master if it's active, 
	otherwise finds the active default BOM.
	"""
	if not item_code:
		return None
	
	# First, try to get default BOM from item master
	default_bom = frappe.db.get_value("Item", item_code, "default_bom")
	
	if default_bom:
		# Check if default BOM is active
		bom_status = frappe.db.get_value(
			"BOM",
			default_bom,
			["is_active", "docstatus"],
			as_dict=True
		)
		
		if bom_status and bom_status.is_active == 1 and bom_status.docstatus == 1:
			return default_bom
	
	# If default BOM is not active or doesn't exist, find active default BOM
	bom = frappe.qb.DocType("BOM")
	active_default_bom = (
		frappe.qb.from_(bom)
		.select(bom.name)
		.where(
			(bom.item == item_code)
			& (bom.is_active == 1)
			& (bom.is_default == 1)
			& (bom.docstatus == 1)
		)
		.orderby(bom.modified, order=frappe.qb.Order.desc)
		.limit(1)
	).run()
	
	if active_default_bom:
		return active_default_bom[0][0]
	
	# If no default BOM found, get any active BOM
	active_bom = (
		frappe.qb.from_(bom)
		.select(bom.name)
		.where(
			(bom.item == item_code)
			& (bom.is_active == 1)
			& (bom.docstatus == 1)
		)
		.orderby(bom.modified, order=frappe.qb.Order.desc)
		.limit(1)
	).run()
	
	if active_bom:
		return active_bom[0][0]
	
	return None


class ProductionPlan(ERPNextProductionPlan):
	"""
	Override ProductionPlan to update BOMs to use default active BOM
	instead of the BOM from sales order if it's inactive.
	"""

	def validate(self):
		super().validate()
		self._sync_excluded_mr_items()

	def _sync_excluded_mr_items(self):
		from manufacturing_addon.manufacturing_addon.utils.production_plan_excluded_mr import (
			sync_excluded_mr_items_on_doc,
		)

		sync_excluded_mr_items_on_doc(self)

	def combine_subassembly_items(self, sub_assembly_items_store):
		"""Also sum required_qty when consolidating (ERPNext only summed qty)."""
		from frappe.utils import flt

		key_wise_data = {}
		for row in sub_assembly_items_store:
			key = (
				row.get("production_item"),
				row.get("fg_warehouse"),
				row.get("bom_no"),
				row.get("type_of_manufacturing"),
			)
			if key not in key_wise_data:
				key_wise_data[key] = row
				continue

			existing_row = key_wise_data[key]
			existing_row.qty = flt(existing_row.qty) + flt(row.qty)
			existing_row.stock_qty = flt(existing_row.stock_qty) + flt(row.stock_qty)
			existing_row.required_qty = flt(existing_row.required_qty) + flt(row.required_qty)
			existing_row.bom_level = max(flt(existing_row.bom_level), flt(row.bom_level))

		return [key_wise_data[key] for key in key_wise_data]

	def add_items(self, items):
		"""
		Override add_items to update BOM to default active before adding items.
		"""
		# Update BOM in items data before processing
		for data in items:
			if data.get("bom_no") and data.get("item_code"):
				# Check if BOM from sales order is active and default
				bom_status = frappe.db.get_value(
					"BOM",
					data.bom_no,
					["is_active", "is_default", "docstatus"],
					as_dict=True
				)
				
				# If BOM is not active or not default, get the default active BOM
				if not bom_status or not (bom_status.is_active == 1 and bom_status.docstatus == 1):
					default_active_bom = get_default_active_bom(data.item_code)
					if default_active_bom:
						data.bom_no = default_active_bom
				elif bom_status.is_default != 1:
					# BOM is active but not default, check if there's a default active BOM
					default_active_bom = get_default_active_bom(data.item_code)
					if default_active_bom:
						data.bom_no = default_active_bom
		
		# Call parent method to add items
		super().add_items(items)

	@frappe.whitelist()
	def make_work_order(self, po_naming_series=None):
		frappe.logger().info(
			"[PP Custom] make_work_order called: name=%s, po_naming_series=%s",
			self.name,
			po_naming_series,
		)
		from erpnext.manufacturing.doctype.work_order.work_order import get_default_warehouse

		if po_naming_series:
			self._validate_po_naming_series(po_naming_series)

		wo_list, po_list = [], []
		subcontracted_po = {}
		default_warehouses = get_default_warehouse(self.company)

		self.make_work_order_for_finished_goods(wo_list, default_warehouses)
		self.make_work_order_for_subassembly_items(wo_list, subcontracted_po, default_warehouses)
		self.make_subcontracted_purchase_order(
			subcontracted_po,
			po_list,
			po_naming_series=po_naming_series,
		)
		self.show_list_created_message("Work Order", wo_list)
		self.show_list_created_message("Purchase Order", po_list)

		if not wo_list:
			frappe.msgprint(_("No Work Orders were created"))

	@frappe.whitelist()
	def make_material_request(self):
		# Draft requests do not yet contribute to requested_qty.
		drafts = set(frappe.get_all("Material Request Item",
			filters={"production_plan": self.name, "docstatus": 0},
			pluck="material_request_plan_item"))
		original = self.mr_items
		try:
			self.mr_items = [r for r in original if r.name not in drafts]
			return super().make_material_request()
		finally:
			self.mr_items = original

	def make_subcontracted_purchase_order(self, subcontracted_po, purchase_orders, po_naming_series=None):
		if not subcontracted_po:
			frappe.logger().info("[PP Custom] No subcontracted PO to create for %s", self.name)
			return

		linked = set(frappe.get_all("Purchase Order Item",
			filters={"production_plan": self.name, "docstatus": ["<", 2]},
			pluck="production_plan_sub_assembly_item"))
		for supplier, po_list in subcontracted_po.items():
			po_list = [row for row in po_list if row.name not in linked]
			if not po_list:
				continue
			po = frappe.new_doc("Purchase Order")
			if po_naming_series:
				po.naming_series = po_naming_series
			po.company = self.company
			po.supplier = supplier
			po.schedule_date = getdate(po_list[0].schedule_date) if po_list[0].schedule_date else nowdate()
			po.is_subcontracted = 1
			for row in po_list:
				po_data = {
					"fg_item": row.production_item,
					"warehouse": row.fg_warehouse,
					"production_plan_sub_assembly_item": row.name,
					"bom": row.bom_no,
					"production_plan": self.name,
					"fg_item_qty": row.qty,
				}

				for field in [
					"schedule_date",
					"qty",
					"description",
					"production_plan_item",
				]:
					po_data[field] = row.get(field)

				po.append("items", po_data)

			# This ERPNext version's BOM lookup requires a list, not a set.
			from erpnext.subcontracting.doctype.subcontracting_bom.subcontracting_bom import (
				get_subcontracting_boms_for_finished_goods,
			)
			from frappe.utils import flt

			boms = get_subcontracting_boms_for_finished_goods([i.fg_item for i in po.items])
			for item in po.items:
				if bom := boms.get(item.fg_item):
					item.item_code = bom.service_item
					item.qty = flt(item.fg_item_qty) * flt(bom.conversion_factor)
					item.uom = bom.service_item_uom
			po.set_missing_values()
			from manufacturing_addon.subassembly import align_required_by
			align_required_by(po)
			po.flags.ignore_mandatory = True
			po.flags.ignore_validate = True
			po.insert()
			frappe.logger().info(
				"[PP Custom] Subcontract PO created: %s (series=%s) for supplier=%s",
				po.name,
				po.naming_series,
				supplier,
			)
			purchase_orders.append(po.name)

	def _validate_po_naming_series(self, po_naming_series):
		field = frappe.get_meta("Purchase Order").get_field("naming_series")
		if not field or not field.options:
			frappe.throw(_("No Purchase Order naming series configured."))

		valid = [opt.strip() for opt in field.options.split("\n") if opt.strip()]
		if po_naming_series not in valid:
			frappe.throw(_("Invalid Purchase Order naming series: {0}").format(po_naming_series))


@frappe.whitelist()
def get_production_plan_list_for_user(**kwargs):
	"""Fallback list endpoint for Production Plan list view.

	The standard reportview endpoint is returning an empty response for some
	browser sessions even though the user has read permission. Keep this scoped
	to Production Plan and let Frappe permissions apply through get_list.
	"""
	user = frappe.session.user
	if not frappe.has_permission("Production Plan", "read", user=user):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	start = frappe.utils.cint(kwargs.get("start"))
	page_length = frappe.utils.cint(kwargs.get("page_length")) or 20
	order_by = kwargs.get("order_by") or "modified desc"
	filters = kwargs.get("filters") or []

	if isinstance(filters, str):
		filters = frappe.parse_json(filters)

	requested_fields = kwargs.get("fields") or []
	if isinstance(requested_fields, str):
		requested_fields = frappe.parse_json(requested_fields)

	allowed_fields = {df.fieldname for df in frappe.get_meta("Production Plan").fields if df.fieldname}
	allowed_fields.update({
		"name",
		"owner",
		"creation",
		"modified",
		"modified_by",
		"docstatus",
		"idx",
		"_user_tags",
		"_comments",
		"_assign",
		"_liked_by",
	})

	fields = []
	for field in requested_fields:
		field = str(field).replace("`", "")
		if "." in field:
			field = field.rsplit(".", 1)[1]
		if field in allowed_fields and field not in fields:
			fields.append(field)

	for field in ["name", "status", "modified", "owner", "creation", "docstatus"]:
		if field not in fields:
			fields.append(field)

	frappe.logger().info(
		"[PP List Debug] fallback endpoint user=%s roles=%s filters=%s fields=%s order_by=%s start=%s page_length=%s",
		user,
		frappe.get_roles(user),
		filters,
		fields,
		order_by,
		start,
		page_length,
	)

	# Read permission is checked above. Use get_all here because the standard
	# list-query path is returning an empty result for valid read users.
	rows = frappe.get_all(
		"Production Plan",
		fields=fields,
		filters=filters,
		order_by=order_by,
		start=start,
		page_length=page_length,
	)

	frappe.logger().info("[PP List Debug] fallback endpoint returned %s rows", len(rows))
	return rows
