from decimal import Decimal

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from manufacturing_addon.manufacturing_addon.utils.component_plan_qty import component_plan_qty

CARTON = "Carton"


def _num(value):
	return f"{flt(value, 3):,.3f}".rstrip("0").rstrip(".")


@frappe.whitelist()
def get_carton_style_rate(style, order_sheet=None, date=None):
	"""Rate per carton for a Carton Style: its Rate Trail (order sheet row first), else its Default Rate."""
	from contractor_management.contractor_management.doctype.style.style import get_effective_style_rate

	frappe.has_permission("Style", "read", doc=style, throw=True)
	rate = get_effective_style_rate(style, on_date=date, operation=CARTON, order_sheet=order_sheet)
	return flt(rate) or flt(frappe.db.get_value("Style", style, "default_rate"))


def _component_rows(item_code):
	item = frappe.get_cached_doc("Item", item_code)
	components = item.get("custom_product_combo_item") or []
	if not components:
		size = next(
			(row.attribute_value for row in item.get("attributes") or [] if (row.attribute or "").upper() == "SIZE"),
			None,
		)
		if size and frappe.db.exists("Stitching Size", size):
			components = frappe.get_cached_doc("Stitching Size", size).combo_detail
	return {row.item: flt(row.pcs) or 1 for row in components or [] if row.item} or {None: 1}


def _plan(sheet):
	planned = {}
	for row in sheet.order_sheet_ct:
		if not row.so_item or flt(row.planned_qty) <= 0:
			continue
		for combo, pcs in _component_rows(row.so_item).items():
			key = (row.so_item, combo)
			line = planned.setdefault(key, frappe._dict(
				so_item=row.so_item, combo_item=combo, pcs=pcs, customer=sheet.customer,
				colour=row.colour, article=row.stitching_article_no, design=row.design,
				ean=row.ean, finished_size=row.size, qty_ctn=row.qty_ctn, order_qty=0,
				planned_qty=Decimal(0),
			))
			line.order_qty += flt(row.order_qty)
			line.planned_qty += Decimal(str(component_plan_qty(row.planned_qty, pcs)))
	return planned


class AdditionalManufacturingReport(Document):
	def _order_sheet(self, *, for_update=False):
		sheet = frappe.get_doc("Order Sheet", self.order_sheet, for_update=for_update)
		if sheet.docstatus == 2:
			frappe.throw(_("Select an active Order Sheet."))
		return sheet

	def _set_header(self, sheet):
		self.company = frappe.db.get_value("Sales Order", sheet.sales_order, "company")
		if not self.company:
			frappe.throw(_("The Order Sheet must be linked to a Sales Order with a Company."))
		self.customer = sheet.customer
		self.shipment_date = sheet.shipment_date

	@frappe.whitelist()
	def get_data1(self):
		if self.docstatus != 0:
			frappe.throw(_("Get Data is available for draft reports."))
		self.check_permission("create" if self.is_new() else "write")
		if not self.order_sheet or not self.operation:
			frappe.throw(_("Select a Type and an Order Sheet first."))
		sheet = self._order_sheet()
		sheet.check_permission("read")
		if self.operation == CARTON:
			self._set_header(sheet)
			self._update_cartons(sheet)
			return
		plan = _plan(sheet)
		if not plan:
			frappe.throw(_("This Order Sheet has no items with a planned quantity."))
		previous_entries = {
			(row.so_item, row.combo_item or None): row.qty for row in self.items
		}
		self.set("items", [])
		for key, line in plan.items():
			self.append("items", {**line, "qty": previous_entries.get(key, 0)})
		self._set_header(sheet)
		self._update_quantities(plan, self._completed_quantities(), enforce=False)

	def validate(self):
		sheet = self._order_sheet(for_update=self.docstatus == 1)
		self._set_header(sheet)
		if self.operation == CARTON:
			self._update_cartons(sheet)
			return
		self.set("cartons", [])
		self.set("carton_allocation", [])
		self.total_cartons = self.total_carton_amount = 0
		if self.style and frappe.db.get_value("Style", self.style, "operation") != self.operation:
			frappe.throw(_("Style {0} must belong to Operation {1}.").format(self.style, self.operation))
		if self.docstatus == 1:
			if not any(flt(row.qty) > 0 for row in self.items):
				frappe.throw(_("Enter a new quantity on at least one row."))
			if flt(self.rate) <= 0:
				frappe.throw(_("Enter a rate per unit greater than zero."))
		self._update_quantities(_plan(sheet), self._completed_quantities(), enforce=True)

	def _update_cartons(self, sheet):
		self.set("items", [])
		self.style = None
		self.rate = self.ordered_qty = self.ready_qty = self.percentage = 0
		self.total_cartons = self.total_carton_amount = 0
		for row in self.cartons:
			if row.style and not frappe.db.get_value("Style", row.style, "is_carton_style"):
				frappe.throw(_("Carton row {0}: Style {1} is not a Carton Style.").format(row.idx, row.style))
			if row.style and not flt(row.rate):
				row.rate = get_carton_style_rate(row.style, self.order_sheet, self.date)
			if flt(row.qty) < 0 or flt(row.rate) < 0:
				frappe.throw(_("Carton row {0}: No. of Cartons and Rate per Carton cannot be negative.").format(row.idx))
			row.amount = flt(flt(row.qty) * flt(row.rate), row.precision("amount"))
			self.total_cartons += flt(row.qty)
			self.total_carton_amount += row.amount
		if self.docstatus == 1 and (
			not self.cartons or any(flt(row.qty) <= 0 or flt(row.rate) <= 0 for row in self.cartons)
		):
			frappe.throw(_("Enter No. of Cartons and Rate per Carton greater than zero on every carton row."))
		self._validate_carton_limit(sheet)
		self._allocate_carton_cost(sheet)

	def _validate_carton_limit(self, sheet):
		"""Submitted Carton reports for an Order Sheet, with this one, cannot exceed its Total Order Carton.

		On submit the Order Sheet row is already locked by validate, so two reports cannot both pass.
		"""
		allowed = flt(sheet.total_cartoon)
		used = flt(frappe.db.sql(
			"""
			SELECT COALESCE(SUM(total_cartons), 0) FROM `tabAdditional Manufacturing Report`
			WHERE order_sheet = %s AND operation = %s AND docstatus = 1 AND name != %s
			""",
			(self.order_sheet, CARTON, self.name or ""),
		)[0][0])
		if used + flt(self.total_cartons) > allowed + 0.001:
			frappe.throw(_(
				"Total Cartons {0} is more than Order Sheet {1} allows: {2} ordered cartons, {3} already used "
				"by submitted Carton reports, so at most {4} more."
			).format(
				frappe.bold(_num(self.total_cartons)), frappe.bold(self.order_sheet), _num(allowed),
				_num(used), frappe.bold(_num(max(0, allowed - used))),
			), title=_("Too Many Cartons"))

	def _allocate_carton_cost(self, sheet):
		"""Spread the Total Amount over the Order Sheet's products in proportion to their Order Qty."""
		self.set("carton_allocation", [])
		lines = {}
		for line in sheet.order_sheet_ct:
			if not line.so_item or flt(line.order_qty) <= 0:
				continue
			row = lines.setdefault(line.so_item, frappe._dict(
				so_item=line.so_item, article=line.stitching_article_no, colour=line.colour, qty=0,
			))
			row.qty += flt(line.order_qty)
		if not lines:
			frappe.throw(_("Order Sheet {0} has no items with an Order Qty.").format(self.order_sheet))
		total_qty = sum(line.qty for line in lines.values())
		remaining = flt(self.total_carton_amount)
		for i, line in enumerate(lines.values()):
			row = self.append("carton_allocation", line)
			precision = row.precision("allocated_amount")
			if i == len(lines) - 1:
				# The last row takes the rounding remainder so the rows add up to the total.
				row.allocated_amount = flt(remaining, precision)
			else:
				row.allocated_amount = flt(self.total_carton_amount * row.qty / total_qty, precision)
				remaining -= row.allocated_amount
			row.cost_per_unit = row.allocated_amount / row.qty

	def _completed_quantities(self):
		results = frappe.db.sql(
			"""
			SELECT item.so_item, item.combo_item, item.qty
			FROM `tabAdditional Manufacturing Report` AS report
			JOIN `tabAdditional Manufacturing Report Item` AS item ON item.parent = report.name
			LEFT JOIN `tabStyle` AS style ON style.name = report.style
			WHERE report.order_sheet = %s AND report.docstatus = 1 AND report.name != %s
				AND COALESCE(NULLIF(report.operation, ''), style.operation) = %s
			""" + (" FOR UPDATE" if self.docstatus == 1 else ""),
			(self.order_sheet, self.name or "", self.operation),
		)
		completed = {}
		for item, combo, qty in results:
			key = (item, combo or None)
			completed[key] = completed.get(key, Decimal(0)) + Decimal(str(qty or 0))
		return completed

	def _update_quantities(self, plan, completed, *, enforce):
		self.ordered_qty = self.ready_qty = 0
		seen = set()
		for row in self.items:
			key = (row.so_item, row.combo_item or None)
			line = plan.get(key)
			if not line or key in seen:
				frappe.throw(_("Row {0} is duplicated or absent from the Order Sheet plan. Use Get Data to reload it.").format(row.idx))
			seen.add(key)
			for field, value in line.items():
				row.set(field, value)
			pcs = Decimal(str(row.pcs))
			previous = completed.get(key, Decimal(0))
			if row.combo_item:
				previous += completed.get((row.so_item, None), Decimal(0)) * pcs
			qty = Decimal(str(flt(row.qty, row.precision("qty"))))
			remaining = line.planned_qty - previous
			if enforce and (qty < 0 or (qty > 0 and qty > remaining)):
				frappe.throw(_("Row {0}: New Qty must be between zero and {1} for {2}.").format(
					row.idx, max(0, remaining), self.operation
				))
			row.qty = float(qty)
			row.previous_qty = float(previous)
			row.component_qty = row.planned_qty = float(line.planned_qty)
			row.total_copy1 = float(previous + qty)
			row.planned_percentage_copy = row.total_copy1 / row.planned_qty * 100
			order_units = flt(row.order_qty) * flt(row.pcs)
			row.qty_percentage_copy = row.total_copy1 / order_units * 100 if order_units else 0
			row.percentage_copy = row.qty_percentage_copy
			self.ordered_qty += row.planned_qty
			self.ready_qty += row.total_copy1
		self.percentage = self.ready_qty / self.ordered_qty * 100 if self.ordered_qty else 0

	def before_cancel(self):
		link_field = "additional_manufacturing_report"
		if frappe.db.table_exists("Contractor Settlement Item") and frappe.db.has_column(
			"Contractor Settlement Item", link_field
		):
			settlement = frappe.db.get_value(
				"Contractor Settlement Item", {link_field: self.name, "docstatus": 1},
				"parent", for_update=True,
			)
			if settlement:
				frappe.throw(_("Cancel Contractor Settlement {0} before cancelling this report.").format(settlement))
