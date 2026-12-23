# //// Neoffice — added file (no upstream equivalent)
"""Swiss Post as one more carrier of the shop. It makes labels and stamps (commera/shipping/swiss_post.py) from an order's
parcel (commera/orders/labels.py); it prices nothing at checkout, where the shop's own delivery options and rules do."""

from math import isfinite

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.data import cint, cstr, flt

from commera.shipping import swiss_post
from commera.shipping.base_class import RateRequest, ShippingProviderBase


class SwissPostShippingSettings(Document, ShippingProviderBase):
	label = swiss_post.CARRIER
	blurb = "Parcel labels and stamps, with the tracking number."
	docs_url = "https://developer.apis.post.ch/"

	def validate(self):
		self.label_size = self.label_size or swiss_post.DEFAULT_LABEL_SIZE
		self.own_prices = frappe.as_json(self.get_valid_prices(), indent=None)

	def get_valid_prices(self) -> dict:
		"""{service: {heaviest parcel in kg: price}}, only what the merchant wrote himself."""
		valid = {}
		for service, prices in frappe.parse_json(self.own_prices or "{}").items():
			if service not in swiss_post.SERVICES:
				frappe.throw(_("Unknown Swiss Post service: {0}").format(cstr(service)))
			for up_to, written in prices.items():
				price = read_price(written)
				if price < 0:
					frappe.throw(_("A price cannot be negative."))
				if price:
					valid.setdefault(service, {})[cstr(cint(up_to))] = price
		return valid

	def get_rates(self, request: RateRequest) -> list[dict]:
		return []

	def create_shipment(self, shipment: dict) -> dict:
		return swiss_post.book_label(shipment)

	def cancel_shipment(
		self, order_ref: str, shipment_ref: str | None = None, awb: str | None = None
	) -> dict:
		# Swiss Post takes no cancellation from a distance: a label that is never posted is thrown away.
		return {"status": "Label cancelled"}


def read_price(written) -> float:
	"""« 7,5 » is seven and a half, where flt() drops the comma and reads 75."""
	try:
		price = float(cstr(written).strip().replace(",", ".") or 0)
	except ValueError:
		price = None
	if price is None or not isfinite(price):
		frappe.throw(_('{0} "{1}" is not a number.').format(_("Price"), cstr(written)))
	return flt(price, 2)
