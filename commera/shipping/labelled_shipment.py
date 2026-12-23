# //// Neoffice — added file (no upstream equivalent)
"""The Shipment of a parcel being packed.

ERPNext takes a Shipment for a submitted Delivery Note only: the goods have left. A label is made before that, and submitting
the note is precisely what says that the parcel left (orders/picking.py). The Shipment of a label therefore takes the note
while it is a draft. Every other Shipment keeps ERPNext's rule."""

import frappe


class LabelledShipment:
	def validate_delivery_note_row(self, row):
		if not self.get("custom_label_details"):
			return super().validate_delivery_note_row(row)
		docstatus, value = frappe.db.get_value(
			"Delivery Note",
			row.delivery_note,
			["docstatus", "base_grand_total"],
			for_update=self.docstatus == 1,
		)
		if docstatus != 0:
			return super().validate_delivery_note_row(row)
		row.grand_total = value
