# //// Neoffice — added file (no upstream equivalent)
"""Which documents count a use of a discount besides a web order, and which give it back: a desk invoice, a till sale, a
cancelled or deleted order, a full return."""

import frappe
from frappe import _
from frappe.utils.data import cint, flt

from commera.discounts import records
from commera.discounts import usage as upstream
from commera.discounts.neo_codes import get_coupon
from commera.platform.db import latest_committed_reads


def get_counted_discount(name: str) -> records.ShopDiscount:
	"""The discount an order was priced with. A code given back to the ERP (webshop_catalog/way_back.py) is no longer the shop's,
	and an order paid with it meanwhile still counts its use."""
	return records.ShopDiscount(records.as_values(frappe.get_cached_doc(records.RULE, name)))


# Upstream refuses here the second use of a code it generated, counted on a record of its own.
def get_code_breach(code: str, earlier_orders: list[str], *, for_update: bool) -> str | None:
	"""Why no other order may use this code. The till counts on the same coupon, so its uses bind the shop too."""
	coupon = get_coupon(code, for_update=for_update)
	uses = cint(coupon.used) - upstream.get_earlier_usage({"code": code}, earlier_orders)[0]
	if coupon.custom_shop_generated and uses > 0:
		return _("{0} is a single-use code and another order has used it.").format(code)
	if cint(coupon.maximum_use) and uses >= cint(coupon.maximum_use):
		return _("{0} has been used up by other orders.").format(code)
	return None


# A sale billed straight at the desk is a use too.
def record_uses_on_invoice(invoice, method=None):
	# One that continues an order was counted there.
	# a till sale counts too: one priced without the shop's discounts has no allocation and counts nothing.
	if invoice.is_return:
		return
	if not any(item.get("sales_order") or item.get("delivery_note") for item in invoice.items):
		upstream.record_discount_uses(invoice)


# An order typed at the desk is a draft in the making; its uses count when it is confirmed.
def record_uses_on_placement(sales_order, method=None):
	if sales_order.order_type == "Shopping Cart" or any(
		item.get("prevdoc_docname") for item in sales_order.items
	):
		upstream.record_discount_uses(sales_order)


def record_uses_on_submit(sales_order, method=None):
	if not frappe.db.exists("Commera Discount Use", {"sales_order": sales_order.name}):
		upstream.record_discount_uses(sales_order)


# A cancelled or deleted order gives its uses back, as ERPNext gives back its coupon's.
@latest_committed_reads()
def release_discount_uses(document, method=None):
	use = frappe.qb.DocType("Commera Discount Use")
	column = use.sales_invoice if document.doctype == "Sales Invoice" else use.sales_order
	# A locking read: two cancellations of one order give a use back once.
	rows = (
		frappe.qb.from_(use)
		.select(use.name, use.discount, use.code, use.base_amount, use.base_order_total)
		.where(column == document.name)
		.for_update()
		.run(as_dict=True)
	)
	if not rows:
		return
	rule = frappe.qb.DocType("Pricing Rule")
	for name in {row.discount for row in rows}:
		own = [row for row in rows if row.discount == name]
		(
			frappe.qb.update(rule)
			.set(rule.custom_shop_times_used, rule.custom_shop_times_used - 1)
			.set(
				rule.custom_shop_discount_given,
				rule.custom_shop_discount_given - sum(flt(row.base_amount) for row in own),
			)
			.set(rule.custom_shop_sales, rule.custom_shop_sales - flt(own[0].base_order_total))
			.where((rule.name == name) & (rule.custom_shop_times_used > 0))
		).run()
		frappe.clear_document_cache("Pricing Rule", name)
	coupon = frappe.qb.DocType("Coupon Code")
	for code in {row.code for row in rows if row.code}:
		# The counter ERPNext itself counts on, and like it never below zero.
		(
			frappe.qb.update(coupon)
			.set(coupon.used, coupon.used - 1)
			.where((coupon.coupon_code == code) & (coupon.used > 0))
		).run()
	frappe.db.delete("Commera Discount Use", {"name": ("in", [row.name for row in rows])})


# A till sale that is returned in full gives its uses back, as its cancellation does. A part of it
# returned leaves them: the customer kept the rest, and with it the discount.
def release_uses_on_full_return(invoice, method=None):
	if not (invoice.get("is_return") and invoice.get("return_against")):
		return
	original = frappe.db.get_value(
		"Sales Invoice", invoice.return_against, ["name", "is_pos", "docstatus"], as_dict=True
	)
	if (
		not original
		or not original.is_pos
		or original.docstatus != 1
		or not is_returned_in_full(original.name)
	):
		return
	release_discount_uses(frappe._dict(doctype="Sales Invoice", name=original.name))


def is_returned_in_full(invoice: str) -> bool:
	sold = {}
	for row in frappe.get_all("Sales Invoice Item", filters={"parent": invoice}, fields=["item_code", "qty"]):
		sold[row.item_code] = sold.get(row.item_code, 0) + flt(row.qty)
	returns = frappe.get_all(
		"Sales Invoice", filters={"return_against": invoice, "is_return": 1, "docstatus": 1}, pluck="name"
	)
	returned = {}
	for row in frappe.get_all(
		"Sales Invoice Item", filters={"parent": ["in", returns or [""]]}, fields=["item_code", "qty"]
	):
		returned[row.item_code] = returned.get(row.item_code, 0) + abs(flt(row.qty))
	return bool(sold) and all(flt(returned.get(item_code)) >= qty for item_code, qty in sold.items())
