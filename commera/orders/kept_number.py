# //// Neoffice — added file (no upstream equivalent)
"""A deleted order of the shop keeps its number. Frappe takes the counter back when the last one is deleted, and the next order
read what the shop holds by the number alone: the note of a gift card, the text of a refund, a return request, an event."""

from commera.sdk import STORE_ORDER_TYPE


def put_the_series_aside(doc, method=None):
	"""on_trash: delete_doc looks for the series on the document just after. It finds none, and leaves the counter alone."""
	if doc.order_type == STORE_ORDER_TYPE:
		doc.flags.kept_series, doc.naming_series = doc.naming_series, None


def give_the_series_back(doc, method=None):
	"""after_delete: what Frappe puts in the bin is the whole order. Without its series, it could not be restored."""
	if series := doc.flags.pop("kept_series", None):
		doc.naming_series = series
