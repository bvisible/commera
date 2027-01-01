# //// Neoffice — added file (no upstream equivalent)
"""A payment with several methods: who settles it, when the provider is asked again."""

import frappe
from frappe import _
from frappe.utils import getdate
from frappe.utils.data import cstr, flt

from commera.catalog.variants import get_listed_items
from commera.checkout import lines_at_zero
from commera.checkout.charges import get_charge_amount
from commera.checkout.prices import describe_items
from commera.checkout.refusals import refuse_paid_cart
from commera.commera.doctype.commera_cart.commera_cart import get_session_cart_meta
from commera.commera_b2b.customizations import VIA_API_FIELD
from commera.commera_b2b.offline import GIFT_CARD, LOYALTY
from commera.commera_loyalty.cart import is_paid_by_gift_card
from commera.commera_loyalty.orders import get_amount_paid_by_card
from commera.commera_loyalty.points import is_paid_by_points
from commera.platform.session import system_user_session
from commera.unplaced_payments import NoPlaceLeft, forget_queued_since, queued_for_commit, undo_to
from commera.webshop_catalog import order_warehouses, takeover
from commera.webshop_catalog.website_items import get_unsold_in_the_former_shop, get_variants_off_sale

CLOSED_PAYMENT_READ_SECONDS = 5  # see may_ask_again


def validate_lines(quotation) -> None:
	refuse_withdrawn([row.item_code for row in quotation.items if not row.is_free_item])
	lines_at_zero.refuse_lost_prices(quotation)
	order_warehouses.refuse_what_the_erp_would(quotation)


def refuse_withdrawn(item_codes) -> None:
	"""Refuse to sell what the shop took off sale while it waited in a cart: a product unpublished, a size of it unticked.
	Upstream judges a line when it is added, and a visitor's cart: the cart of an account kept the product, and sold it. An item
	no page carries (a line the seller wrote on the buyer's quotation) was never withdrawn, unless it waits in the cart; one whose
	page is a draft is refused with the rest."""
	codes = [cstr(item_code) for item_code in item_codes if item_code]
	if takeover.is_between_two_shops():
		# The pages leave with this shop (way_back.py): the former one says what it sells.
		withdrawn = get_unsold_in_the_former_shop(codes)
	else:
		filters = {"parenttype": "Style Attribute Variant", "item_code": ("in", codes)}
		carried = {cstr(code) for code in frappe.get_all("Color Size Item", filters, pluck="item_code")}
		for_sale = get_listed_items(codes, sellable_only=True) - get_variants_off_sale(codes)
		withdrawn = carried - for_sale | find_withdrawn_in_the_cart(set(codes) - carried)
	if withdrawn:
		message = _("{0} is no longer for sale. Remove it from your cart to check out.")
		frappe.throw(message.format(describe_items(withdrawn)), title=_("Not Available"))


def find_withdrawn_in_the_cart(item_codes: set) -> set:
	"""Of items without a page, those the buyer put in the cart while one sold them: the page was deleted since, or the size
	unticked in a shop taken over, whose page then loses its row. The cart is asked and not the quotation, made at the checkout
	and made again later: a page may be deleted days before it. What a seller wrote is not in the cart."""
	cart = get_session_cart_meta(["name", "creation"]) if item_codes else None
	if not cart:
		return set()
	lines = {"parent": cart.name, "item_code": ("in", list(item_codes))}
	waiting = {cstr(code) for code in frappe.get_all("Commera Cart Line", lines, pluck="item_code")}
	if not waiting:
		return set()
	filters = {"deleted_doctype": "Style Attribute Variant", "creation": (">=", cart.creation)}
	pages = [frappe.parse_json(data) for data in frappe.get_all("Deleted Document", filters, pluck="data")]
	deleted = {cstr(size.get("item_code")) for page in pages for size in page.get("sizes") or []}
	return waiting & (deleted | get_variants_off_sale(list(waiting)))


# What a gift card or the shopper's points paid in full has no gateway to choose (commera_loyalty).
def get_settling_method(quotation) -> str | None:
	if is_paid_by_gift_card(quotation):
		return GIFT_CARD
	return LOYALTY if is_paid_by_points(quotation) else None


def take_up(requests, gateway: str, amount: float):
	"""The payment this buyer left open, to be finished, where its provider has no way to close it (Wallee): the cart was held
	until Wallee gave it up, 37 minutes later. The others close one, or keep it because the money may be on its way."""
	from commera.commera_swiss_payments.actions import get_connector_settings

	if not getattr(get_connector_settings(gateway), "closes_no_payment", False):
		return None
	for request in requests:
		if (request.gateway, flt(request.amount, 2)) != (gateway, flt(amount, 2)):
			continue
		if request.release_if_unpaid() or request.status in ("Cancelled", "Expired", "Not Paid"):
			continue
		if request.status == "Pending" and not request.gateway_transaction_ref:
			return request
		# It was paid meanwhile: the order is kept past the refusal.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		refuse_paid_cart()


# A guest who collects types no address: ERPNext then fills the cart with the one of an earlier
# buyer with the same e-mail, which is not theirs to send to a payment provider.
def get_gateway_address(quotation) -> str | None:
	if quotation.custom_guest_cart_key and quotation.custom_is_store_pickup:
		return None
	return quotation.customer_address


# An order the partner API sent: marked, with the program's reference and the day it asked for.
def mark_partner_order(sales_order, partner_order: dict) -> None:
	sales_order.set(VIA_API_FIELD, 1)
	# A draft submitted later is settled by its hook, not this one; a dry run is undone, its number must not be reused.
	sales_order.flags.partner_order_placed = True
	if partner_order["dry_run"]:
		sales_order.name = f"DRY-{frappe.generate_hash(length=12)}"
		sales_order.flags.name_set = True
	if partner_order.get("reference"):
		sales_order.po_no = partner_order["reference"]
		sales_order.po_date = getdate()
	if day := partner_order.get("delivery_date"):
		sales_order.delivery_date = day
		for row in sales_order.items:
			row.delivery_date = day


# Upstream compares the total to charge with 0. A gift card sold as money leaves the order at its full
# price and pays it by journal (commera_loyalty): what it took is not due, before or after the rounding of the total.
def is_money_due(sales_order) -> bool:
	total = min(flt(sales_order.grand_total), get_charge_amount(sales_order))
	return flt(total - get_amount_paid_by_card(sales_order), sales_order.precision("grand_total")) > 0


def sync_or_wait(payment_request) -> None:
	"""What the provider says of an open payment. Where the order of a paid one finds no place for its jobs, the payment stays
	open and the page of the buyer goes on asking, as it does while the provider weighs."""
	queued = queued_for_commit()
	frappe.db.savepoint("commera_sync")
	try:
		payment_request.sync_status()
	except NoPlaceLeft:
		undo_to("commera_sync")
		forget_queued_since(queued)
		payment_request.reload()


# The page can be opened again and again, by anybody who holds its address.
def ask_again_now_and_then(payment_request):
	key = f"commera:closed_payment_read:{payment_request.name}"
	if not frappe.cache.get_value(key):
		ask_again(payment_request)
		frappe.cache.set_value(key, 1, expires_in_sec=CLOSED_PAYMENT_READ_SECONDS)


# The invoice page asks too (invoice_payments.py).
def ask_again(request) -> str | None:
	"""What the provider says now of a payment that closed without money: another card may have paid on its page
	since. None when it cannot be read, which stops nobody from paying another way."""
	with system_user_session():
		try:
			result = request.get_payment_result()
		except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
			raise
		except frappe.TimestampMismatchError as error:
			# Its webhook wrote the payment while the provider answered: the request starts again and reads it.
			frappe.clear_messages()
			raise frappe.QueryDeadlockError(f"{request.name} was written while it was read") from error
		except Exception:
			frappe.clear_messages()
			frappe.log_error(title="A closed payment could not be read at its provider", defer_insert=True)
			return None
		if result.status == "Paid":
			request.take_late_payment(result.transaction_ref)
	return result.status
