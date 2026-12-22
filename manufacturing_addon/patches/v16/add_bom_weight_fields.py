# Copyright (c) 2026, manufacturing_addon contributors

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	create_custom_fields(
		{
			"BOM": [
				{
					"fieldname": "custom_gross_weight",
					"label": "Gross Weight (KGS)",
					"fieldtype": "Float",
					"precision": "3",
					"insert_after": "custom_carton_item",
					"allow_on_submit": 1,
				},
				{
					"fieldname": "custom_net_weight",
					"label": "Net Weight (KGS)",
					"fieldtype": "Float",
					"precision": "3",
					"insert_after": "custom_gross_weight",
					"allow_on_submit": 1,
				},
			]
		},
		update=True,
	)
	frappe.clear_cache(doctype="BOM")
