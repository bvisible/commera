import base64  # //// Neoffice — see place_pictures
import re
from urllib.parse import quote, urljoin

import frappe
from frappe import _, _lt
from frappe.contacts.doctype.address.address import get_company_address
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.translate import print_language
from frappe.utils import add_to_date, flt, formatdate, get_url, now_datetime, strip_html  # //// Neoffice
from frappe.utils.jinja import get_email_from_template

from commera import account_papers, shop  # //// Neoffice — several shops (shop.py)
from commera.branding import get_configured_brand_assets
from commera.cart_charges import get_charge_amount
from commera.checkout.recipients import (  # //// Neoffice — not « Shop Shipping Address - … », nor a family name for a first
	read_first_name,
	read_name,
)
from commera.commera_b2b.offline import (  # //// Neoffice
	TRANSFER,
	get_method_name,  # //// Neoffice — it knows our methods itself
	get_payment_detail,
)
from commera.core import COD_PAYMENT_MODE, get_user_email
from commera.discounts.allocations import get_price_discount_rows
from commera.localization import Language, StorefrontLanguages
from commera.localization.formatter import Formatter
from commera.localization.market_prices import MarketPrices
from commera.neo_cart_charges import get_first_words, has_nothing_to_ship, tax_label  # //// Neoffice
from commera.order_access import get_order_email_origin, get_order_link, set_order_access_key
from commera.orders.early_discount import list_early_payment  # //// Neoffice
from commera.shop_name import write_sender  # //// Neoffice
from commera.storefront_access import get_store_name
from commera.utils import get_item_images

EMAIL_SUBJECTS = {
	"order_confirmation": _lt("Order {order_number} confirmed"),
	"order_cancelled": _lt("Order {order_number} is cancelled"),
	"back_in_stock": _lt("{item_name} is back in stock"),
	"order_link": _lt("Your link to order {order_number}"),
	"sign_in_code": _lt("Your {store_name} sign-in code"),
	# //// Neoffice — the double opt-in mail of the newsletter (see commera/sdk/shop.py).
	"newsletter_confirmation": _lt("Confirm your {store_name} newsletter subscription"),
	# //// Neoffice — an order collected in store: the only mail between its confirmation and its pickup (orders/pickup.py).
	"order_ready_for_pickup": _lt("Your order {order_number} is ready"),
	"order_shipped": _lt("Your order {order_number} has shipped"),
	"order_delivered": _lt("Your order {order_number} was delivered"),
	"order_refunded": _lt("Your refund for order {order_number} is on its way"),
	"order_returned": _lt("We received your return for order {order_number}"),
	# //// Neoffice — the store's answer to a return request (orders/return_requests.py).
	"return_accepted": _lt("Your return for order {order_number} is accepted"),
	"return_refused": _lt("Your return request for order {order_number}"),
	"payment_failed": _lt("Your payment to {store_name} didn't go through"),
	"quote_ready": _lt("Your quote {quote_id} is ready"),
	"quote_requested": _lt(
		"Your quote request {quote_id}"
	),  # //// Neoffice — the buyer's copy (b2b/quote_emails.py)
	"abandoned_checkout": _lt("You left items in your cart at {store_name}"),
	# //// Neoffice — the gift card bought, and what is left on the one that paid (commera_loyalty/emails.py).
	"gift_card": _lt("Your {store_name} gift card"),
	"gift_card_balance": _lt("Your {store_name} gift card: {left} left"),
	# //// Neoffice — the shop's answer to a question about a product (product_questions.py).
	"question_answered": _lt("The answer to your question"),
}
EMAIL_LABELS = {
	"order_confirmation": {
		"label": _lt("Order confirmation"),
		"description": _lt("Sent when a shopper places an order."),
	},
	"order_cancelled": {
		"label": _lt("Order cancelled"),
		"description": _lt("Sent when an order is cancelled."),
	},
	"back_in_stock": {
		"label": _lt("Back in stock"),
		"description": _lt("Sent to shoppers waiting on a product when it is restocked."),
	},
	"order_link": {
		"label": _lt("Order link"),
		"description": _lt("Sent when a guest asks for the link to their order."),
	},
	"sign_in_code": {
		"label": _lt("Sign-in code"),
		"description": _lt("Sent when a shopper signs in with their email address."),
	},
	# //// Neoffice — label of the newsletter double opt-in mail.
	"newsletter_confirmation": {
		"label": _lt("Newsletter confirmation"),
		"description": _lt("Sent when someone subscribes to your newsletter, to confirm their address."),
	},
	# //// Neoffice — label of the pickup's mail.
	"order_ready_for_pickup": {
		"label": _lt("Order ready for pickup"),
		"description": _lt("Sent when you mark an order as ready at its pickup place."),
	},
	"order_shipped": {
		"label": _lt("Order shipped"),
		"description": _lt("Sent when a parcel leaves your store, with its tracking."),
	},
	"order_delivered": {
		"label": _lt("Order delivered"),
		"description": _lt("Sent when the carrier confirms delivery."),
	},
	"order_refunded": {
		"label": _lt("Refund issued"),
		"description": _lt("Sent when you refund all or part of an order."),
	},
	"order_returned": {
		"label": _lt("Return received"),
		"description": _lt("Sent when returned items reach your store."),
	},
	# //// Neoffice — labels of the two answers to a return request.
	"return_accepted": {
		"label": _lt("Return accepted"),
		"description": _lt("Sent when you accept a customer's return request."),
	},
	"return_refused": {
		"label": _lt("Return refused"),
		"description": _lt("Sent when you refuse a customer's return request."),
	},
	"payment_failed": {
		"label": _lt("Payment failed"),
		"description": _lt("Sent when a shopper's card payment does not go through."),
	},
	"quote_ready": {
		"label": _lt("Quote ready"),
		# //// Neoffice — upstream: "a wholesale quote"; any buyer may ask here
		"description": _lt("Sent when a quote is ready for the buyer to review and pay."),
	},
	# //// Neoffice — the buyer's copy of their request.
	"quote_requested": {
		"label": _lt("Quote request received"),
		"description": _lt("Sent when a buyer asks for a quote, as a copy of their request."),
	},
	"abandoned_checkout": {
		"label": _lt("Abandoned checkout"),
		"description": _lt("Sent when a shopper leaves checkout before completing their order."),
	},
	# //// Neoffice — labels of the gift card's e-mails.
	"gift_card": {
		"label": _lt("Gift card"),
		"description": _lt("Sent to the buyer of a gift card, with the card and its code."),
	},
	"gift_card_balance": {
		"label": _lt("Gift card balance"),
		"description": _lt("Sent when a gift card pays an order, with what is left on it."),
	},
	# //// Neoffice — label of the answer to a question.
	"question_answered": {
		"label": _lt("Answer to a question"),
		"description": _lt("Sent when you answer a question about a product."),
	},
}
CUSTOMER_EMAILS = tuple(EMAIL_SUBJECTS)
# //// Neoffice — three more cannot be turned off: nobody could subscribe to the newsletter without its mail, the
# //// code of a gift card is what its buyer paid for, and an answer is what the merchant has just written.
ALWAYS_ON_EMAILS = ("order_link", "sign_in_code", "newsletter_confirmation", "gift_card", "question_answered")
DEFAULT_OFF_EMAILS = ("abandoned_checkout",)
EVENT_EMAILS = {
	"order_placed": "order_confirmation",
	"order_cancelled": "order_cancelled",
	"order_shipment_dispatched": "order_shipped",
	"order_delivered": "order_delivered",
	"order_refunded": "order_refunded",
	"order_returned": "order_returned",
}
PAYMENT_FAILED_STATUSES = ("Not Paid",)
PAYMENT_FAILED_EMAIL_INTERVAL_HOURS = 1
INVOICE_PRINT_FORMAT = "Commera Invoice"
ATTACHED_INVOICES = {"order_confirmation": False, "order_refunded": True}
EMAIL_WRAPPER = "templates/emails/commera_document.html"
# //// Neoffice — the shop's frame around words that bring no page of their own, see `put_in_shop_frame`.
EMAIL_FRAME = "commera_automation_email"


def get_template_name(email: str) -> str:
	return f"commera_{email}"


def seed_customer_emails():
	settings = frappe.get_single("Commera Settings")
	existing = {row.email for row in settings.customer_emails}
	added = False
	for email in CUSTOMER_EMAILS:
		if email not in existing:
			settings.append(
				"customer_emails",
				{
					"email": email,
					"enabled": 0 if email in DEFAULT_OFF_EMAILS else 1,
					"template": get_template_name(email),
				},
			).db_insert()
			added = True
	if added:
		frappe.clear_document_cache("Commera Settings", "Commera Settings")


def validate_customer_emails(settings):
	seen = set()
	for row in settings.customer_emails:
		if row.email in seen:
			frappe.throw(_("The {0} email is listed twice.").format(row.email))
		seen.add(row.email)
		row.template = get_template_name(row.email)
		if row.email in ALWAYS_ON_EMAILS and not row.enabled:
			frappe.throw(
				_(
					"The {0} email cannot be turned off: shoppers need it to sign in or open their order."
				).format(row.email)
			)


def get_customer_email_setting(email: str):
	settings = frappe.get_cached_doc("Commera Settings")
	return next((row for row in settings.customer_emails if row.email == email), None)


def is_customer_email_enabled(email: str) -> bool:
	setting = get_customer_email_setting(email)
	return not setting or bool(setting.enabled)


def send_customer_email(
	email: str,
	recipients: list[str],
	args: dict,
	reference=None,
	language: str | None = None,
	now: bool = False,
	attachments: list[dict] | None = None,
	message_id: str | None = None,
):
	if not is_customer_email_enabled(email):
		return
	deliver_customer_email(
		email, recipients, args, reference, language, now, attachments, message_id=message_id
	)


def deliver_customer_email(
	email: str,
	recipients: list[str],
	args: dict,
	reference=None,
	language: str | None = None,
	now: bool = False,
	attachments: list[dict] | None = None,
	template_override: str | None = None,
	message_id: str | None = None,
	subject: str | None = None,  # //// Neoffice — the one that ties an answer to its question
	reply_to: str | None = None,  # //// Neoffice
):
	with print_language(language):
		args = {**args, "language": frappe.local.lang}
		setting = get_customer_email_setting(email)
		if template_override:
			setting = frappe._dict(email_template=template_override)
		args, pictures = place_pictures(args, sent=True)  # //// Neoffice — the drawing of a gift card
		content = get_email_content(email, setting, args)
		if subject:  # //// Neoffice
			content["subject"] = subject
		frappe.sendmail(
			recipients=recipients,
			sender=write_sender((args.get("brand") or {}).get("name")),  # //// Neoffice — the shop's name
			message_id=message_id,
			reply_to=reply_to,  # //// Neoffice
			**content,
			inline_images=pictures or None,  # //// Neoffice
			wrapper=EMAIL_WRAPPER,
			add_css=False,
			add_unsubscribe_link=False,
			attachments=attachments,
			print_letterhead=bool(attachments),  # //// Neoffice — the header of an ERP format
			reference_doctype=reference.doctype if reference else None,
			reference_name=reference.name if reference else None,
			now=now,
		)


def send_account_exists_email(email: str, login_url: str, *, origin: str | None = None):
	"""Sent in place of a signup code when the email already has an account."""
	brand = get_brand_context(origin=origin)
	frappe.sendmail(
		recipients=[email],
		sender=write_sender(brand["name"]),  # //// Neoffice — the shop's name
		subject=_("You already have an account at {0}").format(brand["name"]),
		template="commera_account_exists",
		args={"brand": brand, "login_url": login_url, "language": frappe.local.lang},
		wrapper=EMAIL_WRAPPER,
		add_css=False,
		add_unsubscribe_link=False,
		now=True,
	)


def put_in_shop_frame(message: str, subject: str, brand: dict | None = None) -> str:
	"""//// Neoffice — `message` in the shop's frame (logo, card, footer), the only one a customer sees around an e-mail
	of the shop. A message that is a whole page already stays as it was written."""
	if re.search(r"<html[\s>]", message or "", re.IGNORECASE):
		return message
	args = {
		"subject": subject,
		"language": frappe.local.lang,
		"brand": brand or get_brand_context(),
		"message_html": message,
	}
	return get_email_from_template(EMAIL_FRAME, args)[0]


def send_in_shop_frame(recipient: str, subject: str, message: str, *, brand: dict | None = None, **more):
	"""//// Neoffice — words written by the merchant or by a method, sent to a customer as the other e-mails of the shop."""
	more.setdefault("sender", write_sender((brand or {}).get("name")))
	frappe.sendmail(
		recipients=[recipient],
		subject=subject,
		message=put_in_shop_frame(message, subject, brand),
		wrapper=EMAIL_WRAPPER,
		add_css=False,
		add_unsubscribe_link=False,
		**more,
	)


def get_email_content(email: str, setting, args: dict) -> dict:
	if setting and setting.email_template:
		try:
			# //// Neoffice — a template is often a few words: upstream sent them bare, the ERP's frame hid it.
			written = frappe.get_doc("Email Template", setting.email_template).get_formatted_email(dict(args))
			framed = put_in_shop_frame(written["message"], written["subject"], args.get("brand"))
			return {**written, "message": framed}
		except Exception as error:
			if email not in ALWAYS_ON_EMAILS:
				raise
			# A sign-in template traceback can include the code in its render context.
			frappe.log_error(
				title=_("Custom {0} email failed, sent the built-in one").format(email),
				# //// Neoffice — nor the code of a gift card: it is money.
				message=type(error).__name__ if email in ("sign_in_code", "gift_card") else None,
			)
	return {
		"subject": str(EMAIL_SUBJECTS[email]).format(**args),
		"template": get_template_name(email),
		"args": args,
	}


def place_pictures(args: dict, *, sent: bool) -> tuple[dict, list[dict]]:
	"""//// Neoffice — the images an e-mail draws itself, `args["pictures"]` by file name: a part of the message when it
	is sent, in the page when it is previewed. The template writes `<img {{ pictures["name.png"] }}>`."""
	drawn = {name: content for name, content in (args.get("pictures") or {}).items() if content}
	if not drawn:
		return {**args, "pictures": {}}, []
	places = {
		name: f'embed="{name}"'
		if sent
		else f'src="data:image/png;base64,{base64.b64encode(content).decode()}"'
		for name, content in drawn.items()
	}
	parts = [{"filename": name, "filecontent": content} for name, content in drawn.items()]
	return {**args, "pictures": places}, parts if sent else []


def render_customer_email(email: str, args: dict) -> dict:
	args, _parts = place_pictures(args, sent=False)  # //// Neoffice
	content = get_email_content(email, get_customer_email_setting(email), args)
	if "message" in content:
		return {"subject": content["subject"], "html": content["message"]}
	html = get_email_from_template(content["template"], content["args"])[0]
	return {"subject": content["subject"], "html": html}


def send(event):
	if not frappe.flags.mute_emails and not EmailAccount.find_outgoing():
		return
	# //// Neoffice — the order may be deleted by the time its event is read: upstream failed, then tried again for hours.
	if not frappe.db.exists("Sales Order", event.reference_name):
		return
	# //// Neoffice — and its number given to the next order: that buyer is never told what became of the deleted one.
	from commera.neo_plugin_events import is_of_a_deleted_order  # //// Neoffice

	if is_of_a_deleted_order(event.created_at, event.reference_name):
		return
	email = EVENT_EMAILS[event.name]
	sales_order = frappe.get_doc("Sales Order", event.reference_name)
	# //// Neoffice — an order collected in store is neither shipped nor delivered to anyone.
	if email in ("order_shipped", "order_delivered") and sales_order.get("custom_is_store_pickup"):
		return
	if email == "order_refunded":
		from commera.plugin_events import gateway_refund_status

		if gateway_refund_status(event.data.get("payment_entry")) != "Processed":
			return
	recipient = get_order_recipient(sales_order)
	if recipient:
		send_order_email(email, sales_order, [recipient], event.data)


def get_order_recipient(sales_order) -> str | None:
	return sales_order.contact_email or get_portal_user_email(sales_order.customer)


def get_portal_user_email(customer: str) -> str | None:
	portal_users = frappe.get_all("Portal User", {"parent": customer}, pluck="user", limit=1)
	return get_user_email(portal_users[0]) if portal_users else None


def send_order_email(
	email: str,
	sales_order,
	recipients: list[str],
	event_data: dict | None = None,
	*,
	message_id: str | None = None,
):
	if not is_customer_email_enabled(email):
		return
	with print_language(sales_order.language):
		context = get_order_context(sales_order)
		if add_context := EMAIL_CONTEXT.get(email):
			add_context(context, sales_order, event_data or {})
		send_customer_email(
			email,
			recipients,
			context,
			reference=sales_order,
			language=sales_order.language,
			attachments=get_order_attachments(email, sales_order),
			message_id=message_id,
		)


def add_shipped_context(context: dict, sales_order, event_data: dict):
	shipped_lines = event_data.get("line_items")
	order = context["order"]
	if shipped_lines:
		order["parcel_items"] = get_parcel_items(sales_order, order["line_items"], shipped_lines)
		shipped_qty = sum(flt(line.get("qty")) for line in shipped_lines)
		order["partial"] = shipped_qty < sum(flt(row.qty) for row in sales_order.items)
	else:
		order["parcel_items"] = []
		order["partial"] = sales_order.get("custom_ecommerce_status") == "Partially Shipped"
	context["shipment"] = {
		"carrier": event_data.get("carrier"),
		"awb": event_data.get("awb"),
		"tracking_url": event_data.get("tracking_url"),
	}


def add_ready_for_pickup_context(context: dict, sales_order, event_data: dict):
	"""//// Neoffice — the place, its hours, what is ready and what is left to pay there."""
	from commera.orders.pickup import add_ready_context

	add_ready_context(context, sales_order, event_data)


def get_parcel_items(sales_order, order_items: list[dict], shipped_lines: list[dict]) -> list[dict]:
	ordered_qty = {}
	for row in sales_order.items:
		ordered_qty[row.item_code] = ordered_qty.get(row.item_code, 0) + flt(row.qty)
	items_by_code = {item["item_code"]: item for item in order_items}
	parcel_items = []
	for line in shipped_lines:
		item = items_by_code.get(line.get("item_code"))
		if not item or not ordered_qty.get(item["item_code"]):
			continue
		share = flt(line.get("qty")) / ordered_qty[item["item_code"]]
		parcel_items.append(
			{
				**item,
				"qty": f"{flt(line.get('qty')):g}",
				"amount": item["amount"] * share,
				"was_amount": item["was_amount"] * share if item["was_amount"] else None,
			}
		)
	return parcel_items


def add_delivered_context(context: dict, sales_order, event_data: dict):
	from commera.orders.return_window import get_next_return_by, get_return_coverage
	from commera.orders.returns import read_return_windows

	windows = read_return_windows(sales_order.name)
	return_by = get_next_return_by(windows)
	formatter = Formatter(Language.from_code(frappe.local.lang))
	order = context["order"]
	order["return_by"] = formatter.date(return_by, "long") if return_by else None
	order["return_coverage"] = get_return_coverage(windows)
	item_names = {
		item["item_code"]: ", ".join(part for part in (item["item_name"], item["variant"]) if part)
		for item in order["line_items"]
	}
	order["return_dates"] = [
		{
			"items": " · ".join(
				f"{item_names.get(item_code, item_code)} ({qty:g})"
				for item_code, qty in window["items"].items()
			),
			"return_by": formatter.date(window["return_by"], "long"),
		}
		for window in windows
		if window["is_open"]
	]


def add_refunded_context(context: dict, sales_order, event_data: dict):
	payment_entry = frappe.db.get_value(
		"Payment Entry", event_data.get("payment_entry"), ["posting_date", "mode_of_payment"], as_dict=True
	)
	context["refund"] = {
		"amount": flt(event_data.get("amount")),
		"refunded_on": formatdate(payment_entry.posting_date) if payment_entry else None,
		"method": get_method_name(payment_entry.mode_of_payment) if payment_entry else None,  # //// Neoffice
	}


def add_returned_context(context: dict, sales_order, event_data: dict):
	note = event_data.get("delivery_note")
	return_lines = frappe.get_all(
		"Delivery Note Item",
		filters={
			"against_sales_order": sales_order.name,
			"parenttype": "Delivery Note",
			"docstatus": 1,
			"qty": ("<", 0),
			**({"parent": note} if note else {}),
		},
		fields=["parent", "item_code", "item_name", "qty", "creation"],
		order_by="creation desc",
	)
	latest_return = return_lines[0].parent if return_lines else None
	received_on = return_lines[0].creation if return_lines else None
	context["returned"] = {
		"name": latest_return,
		"received_on": formatdate(received_on) if received_on else None,
		"items": get_parcel_items(
			sales_order,
			context["order"]["line_items"],
			[
				{"item_code": line.item_code, "qty": abs(flt(line.qty))}
				for line in return_lines
				if line.parent == latest_return
			],
		),
	}


# //// Neoffice — what the buyer asked to send back, and what the store answered.
def add_answered_return_context(context: dict, sales_order, event_data: dict):
	from commera.orders.return_papers import tell_answer

	context["asked"] = tell_answer(event_data["return_request"], sales_order, context, get_parcel_items)


EMAIL_CONTEXT = {
	"order_ready_for_pickup": add_ready_for_pickup_context,  # //// Neoffice
	"return_accepted": add_answered_return_context,  # //// Neoffice
	"return_refused": add_answered_return_context,  # //// Neoffice
	"order_shipped": add_shipped_context,
	"order_delivered": add_delivered_context,
	"order_refunded": add_refunded_context,
	"order_returned": add_returned_context,
}


def send_payment_failed_email(payment_request):
	if payment_request.status not in PAYMENT_FAILED_STATUSES or payment_request.ref_doctype != "Quotation":
		return
	before_save = payment_request.get_doc_before_save()
	if before_save and before_save.status in PAYMENT_FAILED_STATUSES:
		return
	if has_recent_payment_failure(payment_request):
		return
	quotation = frappe.get_doc("Quotation", payment_request.ref_docname)
	recipient = quotation.contact_email or payment_request.customer_email
	if not recipient or not is_customer_email_enabled("payment_failed"):
		return
	with print_language(quotation.language):
		send_customer_email(
			"payment_failed",
			[recipient],
			get_payment_failed_context(quotation, payment_request),
			reference=quotation,
			language=quotation.language,
		)


def has_recent_payment_failure(payment_request) -> bool:
	"""A shopper who tries again after a failed prompt gets one email per hour, not one per attempt."""
	return bool(
		frappe.db.exists(
			payment_request.doctype,
			{
				"ref_doctype": payment_request.ref_doctype,
				"ref_docname": payment_request.ref_docname,
				"status": ("in", PAYMENT_FAILED_STATUSES),
				"name": ("!=", payment_request.name),
				"modified": (">", add_to_date(now_datetime(), hours=-PAYMENT_FAILED_EMAIL_INTERVAL_HOURS)),
			},
		)
	)


def get_payment_failed_context(quotation, payment_request) -> dict:
	items = get_order_items(quotation)
	total = get_charge_amount(quotation)
	languages = StorefrontLanguages.load()
	language = languages.find(quotation.language) or languages.default
	return {
		# //// Neoffice — several shops: the e-mail carries the address of the cart's shop.
		"brand": get_brand_context(
			quotation.company, origin=shop.get_origin(quotation.get(shop.STAMP_FIELD))
		),
		"store_name": get_store_name(),
		"first_name": read_first_name(quotation),  # //// Neoffice
		# //// Neoffice — several shops: back to the cart of its shop.
		"cart_url": shop.get_url(f"/{language.code.lower()}/cart", quotation.get(shop.STAMP_FIELD)),
		"payment": {
			"amount": flt(payment_request.amount),
			"method": get_method_name(payment_request.gateway),
		},
		"order": {
			"name": quotation.name,
			"currency": quotation.currency,
			"line_items": items,
			"totals": get_order_totals(quotation, items, total),
		},
	}


def get_quote_path(quotation) -> str:
	"""The buyer's page for one quote, in the language the quote was requested in."""
	languages = StorefrontLanguages.load()
	language = languages.find(quotation.language) or languages.default
	return f"/{language.code.lower()}/account/quotes/detail?id={quote(quotation.name)}"


def send_quote_ready_email(quotation):
	recipient = quotation.contact_email
	if not recipient or not is_customer_email_enabled("quote_ready"):
		return
	# //// Neoffice — what it says is in b2b/quote_emails.py: the link carries the quote's key (upstream's buyer signs in),
	# //// each line its unit price, and the merchant's word is told. Several shops: the shop the quote was asked in.
	from commera.b2b.quote_emails import get_ready_args

	with print_language(quotation.language):
		send_customer_email(
			"quote_ready",
			[recipient],
			get_ready_args(quotation),  # //// Neoffice — see above
			reference=quotation,
			language=quotation.language,
		)


def get_invoice_print_format() -> str:
	return account_papers.get_invoice_print_format()  # //// Neoffice — the ERP's own first


def get_order_attachments(email: str, sales_order) -> list[dict]:
	is_return = ATTACHED_INVOICES.get(email)
	if is_return is None or (not is_return and sales_order.custom_ecommerce_payment_mode == COD_PAYMENT_MODE):
		return []
	invoices = frappe.get_all(
		"Sales Invoice",
		filters=[
			["Sales Invoice Item", "sales_order", "=", sales_order.name],
			["docstatus", "=", 1],
			["is_return", "=", int(is_return)],
		],
		pluck="name",
		# //// Neoffice — the filters join Sales Invoice Item: Frappe 16 qualifies a bare order_by column, Frappe 15 leaves it ambiguous (MySQL 1052).
		order_by="`tabSales Invoice`.creation desc",
		limit=1,
	)
	# //// Neoffice — a transfer order has no invoice before the money: its buyer gets the order, with its QR bill.
	if not invoices and not is_return and sales_order.custom_ecommerce_payment_mode == TRANSFER:
		return [account_papers.attach_order(sales_order.name)]
	return [
		{
			"print_format_attachment": 1,
			"doctype": "Sales Invoice",
			"name": invoice,
			"print_format": account_papers.get_format_of_invoice(invoice),  # //// Neoffice
			"lang": frappe.local.lang,
		}
		for invoice in invoices
	]


def get_brand_context(company: str | None = None, *, origin: str | None = None) -> dict:
	company = company or frappe.get_cached_doc("Commera Settings").company
	name = get_store_name() or company or ""
	logo = get_configured_brand_assets()["logo"]
	origin = origin or get_url()
	company_address = get_company_address(company).get("company_address_display") if company else None
	return {
		"name": name,
		"initial": name[:1].upper(),
		"logo": urljoin(origin, logo) if logo else None,
		"url": origin,
		"legal_name": company,
		"address": ", ".join(get_address_lines(company_address)),
		"tax_id": frappe.get_cached_value("Company", company, "tax_id") if company else None,
	}


def get_order_context(sales_order) -> dict:
	set_order_access_key(sales_order)
	order_link = get_order_link(sales_order)
	total = get_charge_amount(sales_order)
	items = get_order_items(sales_order)
	# //// Neoffice — several shops: the order's e-mail carries its shop's address.
	origin = get_order_email_origin(sales_order.get(shop.STAMP_FIELD))
	return {
		"brand": get_brand_context(sales_order.company, origin=origin),
		"order_number": sales_order.name,
		"store_name": get_store_name(),
		"first_name": read_first_name(sales_order),  # //// Neoffice
		"order": {
			"name": sales_order.name,
			"transaction_date": formatdate(sales_order.transaction_date),
			"currency": sales_order.currency,
			"line_items": items,
			"totals": get_order_totals(sales_order, items, total),
			"paid_amount": flt(sales_order.advance_paid),
			"payment_mode": sales_order.custom_ecommerce_payment_mode,
			# //// Neoffice — the refund of a cancelled order goes back to « Credit Card », not to « Stripe »
			"payment_name": get_method_name(sales_order.custom_ecommerce_payment_mode, sales_order),
			"contact_mobile": sales_order.contact_mobile,
			"tax_id": sales_order.tax_id,
			**get_order_addresses(sales_order),
			"facts": get_order_facts(sales_order, total),
			"no_parcel": has_nothing_to_ship(sales_order) and get_first_words(sales_order),  # //// Neoffice
			"pickup_place": get_pickup_place(sales_order),  # //// Neoffice — collected in store: where
			"link": order_link,
			"links": [{"label": _("Track order"), "url": order_link}] if order_link else [],
		},
	}


def get_order_items(sales_order) -> list[dict]:
	item_codes = [row.item_code for row in sales_order.items]
	images = get_item_images(item_codes)
	variants = get_variant_labels(item_codes)
	items = []
	for row in sales_order.items:
		amount = flt(row.amount) + flt(row.get("custom_code_discount")) * flt(row.qty)
		was_amount = flt(row.price_list_rate) * flt(row.qty)
		image = images.get(row.item_code) or row.image
		items.append(
			{
				"item_code": row.item_code,
				"item_name": row.item_name,
				"variant": variants.get(row.item_code),
				"qty": f"{flt(row.qty):g}",
				"uom": row.uom,  # //// Neoffice — "2 boxes" (macros.html)
				"amount": amount,
				"was_amount": was_amount if was_amount > amount else None,
				"image": get_url(image) if image else None,
			}
		)
	return items


def get_variant_labels(item_codes: list[str]) -> dict:
	if not item_codes:
		return {}
	attribute = frappe.qb.DocType("Item Variant Attribute")
	rows = (
		frappe.qb.from_(attribute)
		.select(attribute.parent, attribute.attribute_value)
		.where(
			(attribute.parenttype == "Item")
			& attribute.parent.isin(item_codes)
			& (attribute.attribute_value.notnull())
			& (attribute.attribute_value != "")
		)
		.orderby(attribute.idx)
	).run(as_dict=True)
	values_by_item = {}
	for row in rows:
		values_by_item.setdefault(row.parent, []).append(row.attribute_value)
	return {item_code: ", ".join(values) for item_code, values in values_by_item.items()}


def get_order_totals(sales_order, items: list[dict], total: float) -> dict:
	# //// Neoffice — a VAT row that takes nothing is not listed, the others read their rate alone
	# //// Neoffice — a discount on the order lowers its VAT: the figure after it is the one owed.
	rows = [
		tax
		for tax in sales_order.taxes
		if tax.charge_type == "Actual" or flt(tax.tax_amount_after_discount_amount, 2)
	]
	charges = [tax for tax in rows if not tax.included_in_print_rate]
	included = [tax for tax in rows if tax.included_in_print_rate]
	return {
		"subtotal": sum(item["amount"] for item in items),
		"discounts": get_price_discount_rows(sales_order),
		# //// Neoffice — a VAT line reads its rate alone
		"charges": [
			{
				"label": tax_label(tax.description or tax.account_head),
				"amount": flt(tax.tax_amount_after_discount_amount),
			}
			for tax in charges
		],
		# //// Neoffice — a VAT line reads its rate alone
		"included_taxes": [
			{
				"label": tax_label(tax.description or tax.account_head),
				"amount": flt(tax.tax_amount_after_discount_amount),
			}
			for tax in included
		],
		"total": total,
	}


def get_order_addresses(sales_order) -> dict:
	address_names = {sales_order.shipping_address_name, sales_order.customer_address} - {None, ""}
	titles = dict(
		frappe.get_all(
			"Address",
			filters={"name": ("in", list(address_names))},
			fields=["name", "address_title"],
			as_list=True,
		)
		if address_names
		else ()
	)
	titles = {key: read_name(title, sales_order.customer) for key, title in titles.items()}  # //// Neoffice
	shipping_lines = get_address_lines(sales_order.shipping_address)
	shipping = (
		{
			"name": titles.get(sales_order.shipping_address_name) or sales_order.customer_name,
			"lines": shipping_lines,
		}
		if shipping_lines
		else None
	)
	billing = None
	if sales_order.customer_address and sales_order.customer_address != sales_order.shipping_address_name:
		billing = {
			"name": titles.get(sales_order.customer_address) or sales_order.customer_name,
			"lines": get_address_lines(sales_order.address_display),
		}
	# //// Neoffice — "Shipping to" for what no parcel carries, and for an order nobody ships
	if has_nothing_to_ship(sales_order) or sales_order.get("custom_is_store_pickup"):
		return {"shipping": None, "billing": billing or shipping}
	return {"shipping": shipping, "billing": billing}


def get_address_lines(address_display: str | None) -> list[str]:
	lines = re.split(r"<br\s*/?>|\n", address_display or "")
	cleaned_lines = (strip_html(line).strip().strip(",") for line in lines)
	return [line for line in cleaned_lines if line]


def get_order_facts(sales_order, total: float) -> list[dict]:
	payment_mode = sales_order.custom_ecommerce_payment_mode
	if payment_mode == COD_PAYMENT_MODE:
		payment_detail = _("Pay on delivery")
	elif flt(sales_order.advance_paid) and flt(sales_order.advance_paid) >= flt(total):
		payment_detail = _("Paid")
	else:  # //// Neoffice — how this order is to be paid (commera_b2b)
		payment_detail = get_payment_detail(payment_mode, sales_order)
	delivery = (
		_("Store pickup")
		if sales_order.get("custom_is_store_pickup")
		else sales_order.get("custom_delivery_option")
	)
	place = get_pickup_place(sales_order)  # //// Neoffice — the buyer reads where, not only « store pickup »
	facts = []
	if name := get_method_name(payment_mode, sales_order):  # //// Neoffice
		facts.append({"label": _("Payment"), "title": name, "detail": payment_detail})
	elif flt(total) <= 0:  # //// Neoffice — an order that asks for nothing says it
		facts.append({"label": _("Payment"), "title": _("No payment due"), "detail": None})
	facts += list_early_payment(
		sales_order
	)  # //// Neoffice — what settles it for less while its terms say so
	if place:  # //// Neoffice
		facts.append({"label": delivery, "title": place["name"], "detail": ", ".join(place["lines"]) or None})
	elif delivery:
		facts.append({"label": _("Delivery"), "title": delivery, "detail": None})
	return facts


# //// Neoffice — added function
def get_pickup_place(sales_order) -> dict | None:
	"""The name and the address of the place an order is collected from; None when it is delivered, or when the place is gone."""
	if not sales_order.get("custom_is_store_pickup"):
		return None
	from commera.pickup_places import describe_place

	place = describe_place(sales_order.get("custom_store"))
	return {"name": place["title"], "lines": place["lines"]} if place else None


def get_back_in_stock_context(item_code: str, style_attribute_variant) -> dict:
	prices = MarketPrices.of(None)
	sale, compare_at = prices.get_shown_rates([item_code])  # //// Neoffice — see shown_prices.py
	price = prices.price(sale.get(item_code), compare_at.get(item_code))
	image = get_item_images([item_code]).get(item_code)
	return {
		"brand": get_brand_context(),
		"store_name": get_store_name(),
		"item_name": style_attribute_variant.display_name,
		"currency": prices.currency,
		"product": {
			"item_name": style_attribute_variant.display_name,
			"variant": get_variant_labels([item_code]).get(item_code),
			"price": price,
			"was_price": prices.compare_at(price, compare_at.get(item_code)),
			"image": get_url(image) if image else None,
		},
	}


def get_abandoned_checkout_context(
	checkout,
	*,
	live_items: list[dict] | None = None,
	live_total: float | None = None,
	currency: str | None = None,
) -> dict:
	from commera.abandoned_checkout.recovery import (
		MAX_EMAIL_LINE_ITEMS,
		get_live_recovery_items,
		get_recovery_url,
		get_unsubscribe_url,
	)

	if live_items is None or live_total is None or currency is None:
		live_items, live_total, currency = get_live_recovery_items(checkout)
	visible_items = live_items[:MAX_EMAIL_LINE_ITEMS]
	remaining_count = max(len(live_items) - MAX_EMAIL_LINE_ITEMS, 0)
	first_name = (checkout.customer_name or "").strip().split(" ")[0]
	# //// Neoffice — several shops: the reminder leads back to the shop the cart was filled in.
	origin = get_order_email_origin(shop.get_stamp("Quotation", checkout.get("quotation")))
	return {
		"brand": get_brand_context(origin=origin),
		"store_name": get_store_name(),
		"first_name": first_name,
		"recovery_url": get_recovery_url(checkout),
		"unsubscribe_url": get_unsubscribe_url(checkout.email, checkout.language),
		"remaining_products_count": remaining_count,
		"cart": {
			"name": checkout.name,
			"currency": currency,
			"line_items": visible_items,
			"totals": {
				"subtotal": flt(live_total),
				"discounts": [],
				"charges": [],
				"included_taxes": [],
				"total": flt(live_total),
			},
		},
	}


def send_abandoned_checkout_email(
	checkout,
	*,
	audience: str = "Email Subscribers",
	email_template: str | None = None,
	allow_resend: bool = False,
) -> dict:
	from commera.abandoned_checkout import neo_closed_shop  # //// Neoffice
	from commera.abandoned_checkout.recovery import get_live_recovery_items, get_suppression_reason

	if neo_closed_shop.keep_back(checkout):  # //// Neoffice — its link would lead to a closed shop
		return {"status": "Suppressed", "reason": neo_closed_shop.say_why()}
	if not allow_resend and not is_customer_email_enabled("abandoned_checkout"):
		reason = _("Abandoned checkout email is turned off.")
		checkout.db_set(
			{"recovery_email_status": "Suppressed", "suppression_reason": reason},
			update_modified=False,
		)
		return {"status": "Suppressed", "reason": reason}

	if reason := get_suppression_reason(checkout, audience=audience, allow_resend=allow_resend):
		checkout.db_set(
			{"recovery_email_status": "Suppressed", "suppression_reason": reason},
			update_modified=False,
		)
		return {"status": "Suppressed", "reason": reason}

	live_items, live_total, currency = get_live_recovery_items(checkout)
	if not frappe.flags.mute_emails and not EmailAccount.find_outgoing():
		reason = _("No outgoing email account is configured.")
		checkout.db_set(
			{"recovery_email_status": "Suppressed", "suppression_reason": reason},
			update_modified=False,
		)
		return {"status": "Suppressed", "reason": reason}

	with print_language(checkout.language):
		context = get_abandoned_checkout_context(
			checkout, live_items=live_items, live_total=live_total, currency=currency
		)
		deliver_customer_email(
			"abandoned_checkout",
			[checkout.email],
			context,
			reference=checkout,
			language=checkout.language,
			template_override=email_template,
		)
	checkout.db_set(
		{
			"recovery_email_status": "Sent",
			"recovery_email_sent_at": now_datetime(),
			"suppression_reason": None,
		},
		update_modified=False,
	)
	return {"status": "Sent", "recipient": checkout.email}
