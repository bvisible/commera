# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.translate import print_language
from frappe.utils import get_url
from frappe.utils.data import cint, cstr, flt, formatdate  # //// Neoffice — see get_event_sample

from commera.abandoned_checkout.recovery import get_unsubscribe_url
from commera.automation import quest_flows  # //// Neoffice — see get_customer_emails
from commera.automation.reference_flows import (
	get_abandoned_checkout_flow_config,
	update_abandoned_checkout_flow_config,
)
from commera.b2b.quote_emails import get_sample_args  # //// Neoffice
from commera.commera_loyalty import emails as gift_card_emails  # //// Neoffice — the gift card's e-mails
from commera.commera_loyalty.sales import get_card_item  # //// Neoffice — see get_customer_emails
from commera.core import OTP_EXPIRY_SECONDS
from commera.frappe15 import has_automation_engine  # //// Neoffice — see get_customer_emails
from commera.localization import StorefrontLanguages
from commera.notifications import (
	ALWAYS_ON_EMAILS,
	EMAIL_CONTEXT,  # //// Neoffice — see add_event_sample
	EMAIL_LABELS,
	deliver_customer_email,
	get_abandoned_checkout_context,
	get_back_in_stock_context,
	get_brand_context,
	get_customer_email_setting,
	get_order_context,
	render_customer_email,
)
from commera.sdk import STORE_ORDER_TYPE
from commera.sdk.shop import NEWSLETTER_CONFIRMATION_DAYS  # //// Neoffice — newsletter double opt-in mail

SETTINGS_DOCTYPE = "Commera Settings"
SAMPLE_SIGN_IN_CODE = "482913"
# //// Neoffice — see add_event_sample.
SAMPLE_PARCEL = {
	"carrier": "La Poste",
	"awb": "99.00.000000.00000000",
	"tracking_url": "https://www.post.ch/swisspost-tracking",
}
SAMPLE_RETURN = "RET-00001"
TEMPLATE_OPTION_LIMIT = 100
GIFT_CARD_EMAILS = (gift_card_emails.CARD_EMAIL, gift_card_emails.BALANCE_EMAIL)  # //// Neoffice


@frappe.whitelist()
def get_customer_emails() -> list[dict]:
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="read", throw=True)
	settings = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	# //// Neoffice — the abandoned checkout email is sent by an automation: Frappe 16's engine, or Quest on Frappe 15.
	reminder_sent = has_automation_engine() or quest_flows.available()
	return [
		format_email_row(row)
		for row in settings.customer_emails
		# //// Neoffice — without either, Frappe 15 lists no row for it.
		if row.email != "abandoned_checkout" or reminder_sent
		# //// Neoffice — a shop that sells no gift card reads nothing about them.
		if row.email not in GIFT_CARD_EMAILS or get_card_item()
	]


@frappe.whitelist(methods=["POST"])
def set_email_enabled(email: str, enabled: bool) -> dict:
	settings, row = get_editable_row(email)
	row.enabled = cint(enabled)
	# //// Neoffice — on Frappe 15 the abandoned checkout email is a Quest workflow, switched before the row is saved.
	in_quest = email == "abandoned_checkout" and not has_automation_engine() and quest_flows.available()
	if in_quest:
		quest_flows.save_recovery(enabled=bool(row.enabled))
	settings.save()
	# //// Neoffice — Frappe 16's engine keeps the flow, as before.
	if email == "abandoned_checkout" and not in_quest:
		update_abandoned_checkout_flow_config(enabled=bool(row.enabled))
	return format_email_row(row)


@frappe.whitelist(methods=["POST"])
def set_email_template(email: str, email_template: str | None = None) -> dict:
	settings, row = get_editable_row(email)
	row.email_template = cstr(email_template).strip() or None
	settings.save()
	return format_email_row(row)


@frappe.whitelist()
def get_email_template_options(search_text: str | None = None) -> list[dict]:
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="read", throw=True)
	filters = {"name": ("like", f"%{cstr(search_text)}%")} if search_text else {}
	# //// Neoffice — whoever may read the shop's settings picks a template by its name. A shop owner holds Commera Admin and
	# no ERPNext role, and Email Template reads for Sales, Accounts and Purchase User only: the list answered 403 and the picker stayed empty.
	names = frappe.get_list(
		"Email Template",
		filters=filters,
		pluck="name",
		order_by="name asc",
		limit=TEMPLATE_OPTION_LIMIT,
		ignore_permissions=True,
	)
	return [{"label": name, "value": name} for name in names]


@frappe.whitelist()
def get_email_preview(email: str) -> dict:
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="read", throw=True)
	get_email_row(email)
	sales_order = get_preview_order(email)
	if email not in SAMPLE_EMAIL_ARGS and not sales_order:
		return {"subject": None, "html": None, "needs_order": True}
	with print_language(sales_order.language if sales_order else None):
		return {**render_customer_email(email, get_preview_args(email, sales_order)), "needs_order": False}


@frappe.whitelist(methods=["POST"])
def send_test_email(email: str) -> dict:
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="write", throw=True)
	get_email_row(email)
	recipient = frappe.db.get_value("User", frappe.session.user, "email")
	if not recipient:
		frappe.throw(_("Your user has no email address to send the test to."))
	sales_order = get_preview_order(email)
	if email not in SAMPLE_EMAIL_ARGS and not sales_order:
		frappe.throw(_("Place a test order on your store first. This email shows an order."))
	language = sales_order.language if sales_order else None
	with print_language(language):
		deliver_customer_email(email, [recipient], get_preview_args(email, sales_order), language=language)
	return {"recipient": recipient}


def format_email_row(row) -> dict:
	labels = EMAIL_LABELS.get(row.email) or {}
	enabled = bool(row.enabled)
	if row.email == "abandoned_checkout" and frappe.db.exists("DocType", "Automation Flow"):
		enabled = get_abandoned_checkout_flow_config()["enabled"]
	# //// Neoffice — on Frappe 15 the row follows its Quest workflow, whoever switches it.
	elif row.email == "abandoned_checkout" and not has_automation_engine() and quest_flows.available():
		enabled = quest_flows.recovery_config()["enabled"]
	return {
		"email": row.email,
		"label": str(labels.get("label") or _(frappe.unscrub(row.email))),
		"description": str(labels.get("description") or ""),
		"enabled": enabled,
		"email_template": row.email_template,
		"always_on": row.email in ALWAYS_ON_EMAILS,
	}


def get_email_row(email: str):
	row = get_customer_email_setting(email)
	if not row:
		frappe.throw(_("There is no {0} email.").format(email), frappe.DoesNotExistError)
	return row


def get_editable_row(email: str):
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="write", throw=True)
	get_email_row(email)
	settings = frappe.get_doc(SETTINGS_DOCTYPE)
	row = next(row for row in settings.customer_emails if row.email == email)
	return settings, row


def get_preview_order(email: str):
	if email in SAMPLE_EMAIL_ARGS:
		return None
	names = frappe.get_list(
		"Sales Order",
		filters={"order_type": STORE_ORDER_TYPE},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	return frappe.get_doc("Sales Order", names[0]) if names else None


def get_preview_args(email: str, sales_order) -> dict:
	args = SAMPLE_EMAIL_ARGS[email]() if email in SAMPLE_EMAIL_ARGS else get_order_context(sales_order)
	add_event_sample(email, args, sales_order)  # //// Neoffice
	return {**args, "language": frappe.local.lang}


# //// Neoffice — added function: these e-mails tell what happened to the order (a parcel, a refund, a return), and their
# //// preview gave nothing of it: the template stopped on « 'shipment' is undefined » and the merchant read an error.
def add_event_sample(email: str, args: dict, sales_order):
	if email == "order_refunded":
		args["refund"] = {
			"amount": args["order"]["totals"]["total"],
			"refunded_on": formatdate(),
			"method": sales_order.custom_ecommerce_payment_mode,
		}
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


def get_sign_in_code_args() -> dict:
	brand = get_brand_context()
	return {
		"brand": brand,
		"store_name": brand["name"],
		"code": SAMPLE_SIGN_IN_CODE,
		"expires_in_minutes": OTP_EXPIRY_SECONDS // 60,
	}


# //// Neoffice — sample data of the newsletter confirmation mail (double opt-in, see commera/sdk/shop.py).
def get_newsletter_confirmation_args() -> dict:
	brand = get_brand_context()
	return {
		"brand": brand,
		"store_name": brand["name"],
		"confirm_url": get_url("/storefront-newsletter?code=sample"),
		"expires_in_days": NEWSLETTER_CONFIRMATION_DAYS,
	}


def get_back_in_stock_args() -> dict:
	first_name = frappe.db.get_value("User", frappe.session.user, "first_name")
	product = get_sample_product()
	if product:
		item_code, style_attribute_variant = product
		return {
			**get_back_in_stock_context(item_code, style_attribute_variant),
			"first_name": first_name,
			"product_url": get_url(
				f"/{StorefrontLanguages.load().default.code.lower()}/products/{style_attribute_variant.route}"
			),
		}
	brand = get_brand_context()
	return {
		"brand": brand,
		"store_name": brand["name"],
		"item_name": _("Sample product"),
		"currency": None,
		"product": {"item_name": _("Sample product"), "variant": None, "price": None, "image": None},
		"first_name": first_name,
		"product_url": get_url(),
	}


def get_sample_product():
	variants = frappe.get_all(
		"Style Attribute Variant",
		filters={"is_published": 1},
		fields=["name", "route", "display_name"],
		order_by="modified desc",
		limit=1,
	)
	if not variants:
		return None
	item_codes = frappe.get_all(
		"Color Size Item",
		filters={"parenttype": "Style Attribute Variant", "parent": variants[0].name},
		pluck="item_code",
		order_by="idx asc",
		limit=1,
	)
	return (item_codes[0], variants[0]) if item_codes else None


# //// Neoffice — sample data of the answer to a question (product_questions.py).
def get_question_answered_args() -> dict:
	sample = get_back_in_stock_args()
	return {
		**sample,
		# //// Neoffice — see above
		"answer": _("Hello {0},").format(_("Sample Buyer")) + "\n\n" + _("Yes, it goes in the dishwasher."),
		"question": _("Does it go in the dishwasher?"),
	}


# //// Neoffice — upstream's sample has none of what the template reads (`quote`, `order`): its preview failed.
def get_quote_args() -> dict:
	return get_sample_args(get_brand_context())


def get_abandoned_checkout_args() -> dict:
	existing = frappe.get_list(
		"Commera Abandoned Checkout",
		filters={"status": ("in", ("Abandoned", "In Progress"))},
		pluck="name",
		order_by="last_activity_at desc",
		limit=1,
	)
	if existing:
		checkout = frappe.get_doc("Commera Abandoned Checkout", existing[0])
		context = get_abandoned_checkout_context(checkout)
		if context["cart"]["line_items"]:
			return context

	brand = get_brand_context()
	first_name = frappe.db.get_value("User", frappe.session.user, "first_name") or ""
	user_email = frappe.db.get_value("User", frappe.session.user, "email") or "shopper@example.com"
	product = get_sample_product()
	if product:
		item_code, style_attribute_variant = product
		item_context = get_back_in_stock_context(item_code, style_attribute_variant)
		currency = item_context["currency"] or "USD"
		price = item_context["product"]["price"] or 120.0
		line_items = [
			{
				"item_code": item_code,
				"item_name": item_context["product"]["item_name"],
				"variant": item_context["product"]["variant"],
				"qty": "1",
				"amount": price,
				"was_amount": item_context["product"]["was_price"],
				"image": item_context["product"]["image"],
			}
		]
	else:
		currency = "USD"
		price = 120.0
		line_items = [
			{
				"item_code": "SAMPLE-ITEM",
				"item_name": _("Sample product"),
				"variant": None,
				"qty": "1",
				"amount": price,
				"was_amount": None,
				"image": None,
			}
		]
	return {
		"brand": brand,
		"store_name": brand["name"],
		"first_name": first_name,
		"recovery_url": get_url("/cart/checkout"),
		"unsubscribe_url": get_unsubscribe_url(user_email),
		"remaining_products_count": 0,
		"cart": {
			"name": "ABCH-00001",
			"currency": currency,
			"line_items": line_items,
			"totals": {
				"subtotal": price,
				"discounts": [],
				"charges": [],
				"included_taxes": [],
				"total": price,
			},
		},
	}


SAMPLE_EMAIL_ARGS = {
	"sign_in_code": get_sign_in_code_args,
	"newsletter_confirmation": get_newsletter_confirmation_args,  # //// Neoffice — newsletter double opt-in
	"gift_card": gift_card_emails.get_sample_card_args,  # //// Neoffice — the gift card (commera_loyalty)
	"gift_card_balance": gift_card_emails.get_sample_balance_args,  # //// Neoffice
	"back_in_stock": get_back_in_stock_args,
	"quote_ready": get_quote_args,  # //// Neoffice
	"quote_requested": get_quote_args,  # //// Neoffice
	"question_answered": get_question_answered_args,  # //// Neoffice — the answer to a question
	"abandoned_checkout": get_abandoned_checkout_args,
}
