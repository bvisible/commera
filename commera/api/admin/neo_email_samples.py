# //// Neoffice — added file (no upstream equivalent)
"""What the preview of an e-mail shows of the thing it tells: a parcel, a refund, a return, a payment that failed.

Upstream's `customer_emails.get_preview_args` gives the order alone. The template then stopped on « 'shipment' is undefined »
and the merchant read an error instead of the e-mail."""

import frappe
from frappe.utils.data import add_days, cint, flt, formatdate, getdate

from commera.checkout.recipients import greet
from commera.localization import StorefrontLanguages
from commera.notifications import EMAIL_CONTEXT
from commera.orders.return_papers import rename
from commera.shop import STAMP_FIELD, get_url

SAMPLE_PARCEL = {
	"carrier": "La Poste",
	"awb": "99.00.000000.00000000",
	"tracking_url": "https://www.post.ch/swisspost-tracking",
}
SAMPLE_RETURN = "RET-00001"
SAMPLE_DAYS = 30
RETURN_ANSWERS = ("return_accepted", "return_refused")


def add_event_sample(email: str, args: dict, sales_order):
	if email == "order_refunded":
		args["refund"] = {
			"amount": args["order"]["totals"]["total"],
			"refunded_on": formatdate(),
			"method": sales_order.custom_ecommerce_payment_mode,
		}
		return
	if email == "payment_failed":
		args["payment"] = {
			"amount": args["order"]["totals"]["total"],
			"method": sales_order.custom_ecommerce_payment_mode,
		}
		args["cart_url"] = get_cart_url(sales_order)
		return
	if email in RETURN_ANSWERS:
		# No request is read: a shop that never had one previews what it will answer.
		items = rename(args["order"]["line_items"][:1])
		greeting = greet(sales_order.contact_person)
		args["asked"] = {"name": SAMPLE_RETURN, "answer": None, "items": items, "greeting": greeting}
		if email == "return_accepted":
			add_accepted_sample(args, sales_order)
		return
	if not (add_context := EMAIL_CONTEXT.get(email)):
		return
	lines = [{"item_code": row.item_code, "qty": flt(row.qty)} for row in sales_order.items]
	add_context(args, sales_order, {**SAMPLE_PARCEL, "line_items": lines})
	if email == "order_returned" and not args["returned"]["name"]:
		args["returned"] = {
			"name": SAMPLE_RETURN,
			"received_on": formatdate(),
			"items": args["order"]["line_items"][:1],
		}


def add_accepted_sample(args: dict, sales_order):
	"""A refund, with the paper this shop gives: its label when it has one, else the slip."""
	from commera.orders.return_papers import NO_LABEL, SHOP, describe_answer, get_label_choices

	settings = frappe.get_cached_doc("Commera Settings")
	kind = settings.get("custom_return_label") or NO_LABEL
	has_label = kind != NO_LABEL and kind in get_label_choices()
	asked = args["asked"]
	request = frappe._dict(
		name=SAMPLE_RETURN,
		paid_by=SHOP if has_label else "Customer",
		label_kind=kind,
		label_url=SAMPLE_RETURN if has_label else None,
		send_back_by=add_days(getdate(), cint(settings.return_period) or SAMPLE_DAYS),
		amount=sum(flt(item["amount"]) for item in asked["items"]),
		lines=[frappe._dict(item_code=item["item_code"], qty=1, reason=None) for item in asked["items"]],
	)
	key, origin = sales_order.get("custom_order_access_key"), args["brand"]["url"]
	asked.update(describe_answer(request, asked["items"], key=key, origin=origin))


def get_cart_url(sales_order) -> str:
	languages = StorefrontLanguages.load()
	language = languages.find(sales_order.language) or languages.default
	return get_url(f"/{language.code.lower()}/cart", sales_order.get(STAMP_FIELD))
