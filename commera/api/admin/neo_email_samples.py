# //// Neoffice — added file (no upstream equivalent)
"""What the preview of an e-mail shows of the thing it tells: a parcel, a refund, a return, a payment that failed.

Upstream's `customer_emails.get_preview_args` gives the order alone. The template then stopped on « 'shipment' is undefined »
and the merchant read an error instead of the e-mail."""

from frappe.utils.data import flt, formatdate

from commera.localization import StorefrontLanguages
from commera.notifications import EMAIL_CONTEXT
from commera.shop import STAMP_FIELD, get_url

SAMPLE_PARCEL = {
	"carrier": "La Poste",
	"awb": "99.00.000000.00000000",
	"tracking_url": "https://www.post.ch/swisspost-tracking",
}
SAMPLE_RETURN = "RET-00001"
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
		args["asked"] = {"name": SAMPLE_RETURN, "answer": None, "items": args["order"]["line_items"][:1]}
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


def get_cart_url(sales_order) -> str:
	languages = StorefrontLanguages.load()
	language = languages.find(sales_order.language) or languages.default
	return get_url(f"/{language.code.lower()}/cart", sales_order.get(STAMP_FIELD))
