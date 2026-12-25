# //// Neoffice — added file (no upstream equivalent)
"""The settings of the shop that the stock engine and the storefront read. The type came from the webshop on 2026-12-24
with its values; while the webshop is installed its own class extends this one (its hook `override_doctype_class`)."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

RESERVING_FIELDS = ("enable_stock_reservation", "auto_reserve_stock_for_sales_order_on_purchase")


class WebshopSettings(Document):
	def onload(self):
		self.get("__onload").quotation_series = frappe.get_meta("Quotation").get_options("naming_series")

	def validate(self):
		self.validate_multi_warehouse()
		self.switch_off_what_depends_on_it()
		frappe.clear_document_cache("Webshop Settings", "Webshop Settings")

	def switch_off_what_depends_on_it(self):
		if not self.enabled:
			self.enable_checkout = 0
		if not self.enable_checkout:
			self.enable_checkout_page = 0
		if not self.enable_checkout_page:
			self.enable_guest_cart = 0

	def validate_multi_warehouse(self):
		if not self.enable_multi_warehouse:
			return
		seen = set()
		for row in self.warehouse_sources or []:
			if row.warehouse in seen:
				frappe.throw(
					_("Warehouse Source row #{0}: warehouse {1} is listed twice").format(
						row.idx, row.warehouse
					)
				)
			seen.add(row.warehouse)
			self.validate_source(row)
		self.set_what_the_engine_needs()

	def validate_source(self, row):
		if row.stock_basis == "Item Field":
			meta = frappe.get_meta("Item")
			if not row.stock_field or not meta.has_field(row.stock_field):
				frappe.throw(
					_("Warehouse Source row #{0}: field {1} does not exist on Item").format(
						row.idx, row.stock_field or "?"
					)
				)
			fieldtype = meta.get_field(row.stock_field).fieldtype
			if fieldtype not in ("Int", "Float"):
				frappe.throw(
					_("Warehouse Source row #{0}: field {1} must be numeric (Int or Float), not {2}").format(
						row.idx, row.stock_field, fieldtype
					)
				)
		if row.order_day_of_month and not (1 <= cint(row.order_day_of_month) <= 28):
			frappe.throw(
				_("Warehouse Source row #{0}: Order Day of Month must be between 1 and 28").format(row.idx)
			)

	def set_what_the_engine_needs(self):
		"""Two lines of the same item, one a source, and the goods received kept for the customer's order."""
		for doctype in ("Selling Settings", "Buying Settings"):
			if not cint(frappe.db.get_single_value(doctype, "allow_multiple_items")):
				frappe.db.set_single_value(doctype, "allow_multiple_items", 1)
				frappe.msgprint(
					_(
						'Multi-warehouse: enabled "Allow Item to Be Added Multiple Times in a Transaction" in {0}'
					).format(_(doctype)),
					alert=True,
				)
		if not cint(self.reserve_stock_on_receipt):
			return
		meta = frappe.get_meta("Stock Settings")
		for fieldname in RESERVING_FIELDS:
			if not meta.has_field(fieldname):
				frappe.msgprint(
					_(
						"Stock reservation is not available in this ERPNext version; received goods will not be reserved."
					),
					alert=True,
				)
				return
			if not cint(frappe.db.get_single_value("Stock Settings", fieldname)):
				frappe.db.set_single_value("Stock Settings", fieldname, 1)
				frappe.msgprint(
					_("Multi-warehouse: enabled {0} in Stock Settings").format(meta.get_label(fieldname)),
					alert=True,
				)
