# //// Neoffice — added file (no upstream equivalent)
"""A size typed in Commera is the size of the ERP item: the one its Shipping Rules read."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.shipping.item_specs import get_shipping_specs, save_package_specs


class TestItemSizesOfTheErp(IntegrationTestCase):
	def setUp(self):
		# The size fields of an Item are our ERPNext fork's.
		if not frappe.get_meta("Item").has_field("length"):
			self.skipTest("this ERPNext's Item carries no size")
		for unit in ("Cm", "Millimeter"):
			if not frappe.db.exists("UOM", unit):
				frappe.get_doc({"doctype": "UOM", "uom_name": unit}).insert(ignore_permissions=True)

	def make_item(self, **fields) -> str:
		return (
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": f"_Test Size Item {frappe.generate_hash(length=6)}",
					"item_group": frappe.get_all("Item Group", {"is_group": 0}, pluck="name", limit=1)[0],
					"stock_uom": "Nos",
					"is_stock_item": 0,
					**fields,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def erp_size(self, item_code: str) -> tuple:
		fields = ["length", "width", "height", "dimensions_uom"]
		row = frappe.db.get_value("Item", item_code, fields, as_dict=True)
		return flt(row.length), flt(row.width), flt(row.height), row.dimensions_uom

	def test_a_size_typed_in_commera_is_on_the_erp_item(self):
		item = self.make_item()

		save_package_specs([item], {"length": 40, "width": 30, "height": 5})

		self.assertEqual(self.erp_size(item), (40.0, 30.0, 5.0, "Cm"))
		self.assertEqual(get_shipping_specs([item])[item]["length"], 40.0)

	def test_a_size_typed_in_the_erp_is_the_one_commera_shows(self):
		item = self.make_item(length=400, width=300, height=50, dimensions_uom="Millimeter")

		spec = get_shipping_specs([item])[item]

		self.assertEqual((spec["length"], spec["width"], spec["height"]), (40.0, 30.0, 5.0))

	def test_one_side_changed_in_commera_keeps_the_others_in_their_value(self):
		item = self.make_item(length=400, width=300, height=50, dimensions_uom="Millimeter")

		save_package_specs([item], {"length": 60})

		self.assertEqual(self.erp_size(item), (60.0, 30.0, 5.0, "Cm"))
