# //// Neoffice — added file (no upstream equivalent)
"""The emails after an order: who still gets one, about which products, in which words. Read when an email would leave.
Swiss law (unfair competition act, art. 3 al. 1 let. o): only a buyer told at the sale that they may refuse gets one."""

import re

import frappe
from frappe import _
from frappe.translate import print_language
from frappe.utils import cint, cstr, flt

from commera.abandoned_checkout.recovery import (
	get_sellable_recovery_lines,
	is_email_subscribed,
	resolve_language_code,
)
from commera.automation.engine import quest_is_installed, quest_runs_the_shop
from commera.catalog.collection_products import get_mirrored_categories, get_product_categories
from commera.discounts.shop_discount import get_item_group_tree
from commera.events.outbox import get_event_key
from commera.localization.resolver import pin_localization, resolve
from commera.message_rules import REVIEW_ASKED, ask_the_others, has_refused
from commera.neo_order_access import EXCHANGE_FIELD
from commera.newsletter import get_groups
from commera.orders.access import get_order_email_origin
from commera.refunds import is_cancelled
from commera.sdk.lines import LineProducts
from commera.shop import STAMP_FIELD

CHOOSE_ORDERS = "commera_choose_orders"
FOLLOW_UP = "commera_follow_up"
FOLLOW_UP_ACTION = "SendFollowUpEmail"
# Kept by the Commera Event of the order: one row for each email of each automation, so none leaves twice.
SENT = "follow_up_sent"
# One row for each order somebody was asked to review, by whichever automation.
ASKED = "review_asked"
PLACED = "order_placed"
HANDED_OVER = "order_delivered"
NOTICE_FIELD = "commera_follow_up_notice"
# The languages a starter text may have been written in: the merchant's, when the automation was made.
TEXT_LANGUAGES = ("en", "fr", "de", "it")
MAX_PRODUCTS = 5
PLACEHOLDER = re.compile(r"\{(product|order|customer)\}")
# A word between single braces: Quest and Frappe 16 fill in what stands between two.
BRACED = re.compile(r"(?<!\{)\{[^{}%\n]{1,60}\}(?!\})")


def reasons() -> dict[str, str]:
	"""Why an email does not leave, in the reader's language."""
	return {
		"off": _("The automation was switched off."),
		"cancelled": _("The order was cancelled."),
		"returned": _("Everything on the order was sent back."),
		"handed_over": _("The order was handed over: the days are now counted from there."),
		"out_of_scope": _("The order holds none of the products chosen."),
		"no_email": _("The order has no email address."),
		"unsubscribed": _("The buyer refused these messages."),
		"not_told": _(
			"The checkout did not tell this buyer that the shop may write to them, and they are not subscribed to the newsletter."
		),
		"not_confirmed": _("The order is not confirmed yet."),
		"already_sent": _("This email was already sent for this order."),
		"review_asked": _("A review was already asked for after this order."),
		"ordered_again": _("The buyer has ordered again."),
		"bought_again": _("The buyer has bought these products again."),
		"not_for_sale": _("These products can no longer be bought in the shop."),
	}


def in_english(reason: str) -> str:
	"""As a run keeps it: whoever reads the runs later may read another language (`quest_flows.runs`)."""
	with print_language("en"):
		return reasons()[reason]


def texts() -> dict[str, dict[str, str]]:
	"""The starter emails, in the current language. None says how many days went by: the merchant sets them."""
	return {
		"check_in": {
			"subject": _("How is it going with {product}?"),
			"heading": _("Is everything as you hoped?"),
			"message": _(
				"Hello {customer},\n\nYou recently ordered {product}. We hope you are happy with it.\n\nIf anything is not right, reply to this email and we will help."
			),
			"button_label": _("See the product"),
		},
		"review": {
			"subject": _("What do you think of {product}?"),
			"heading": _("Your opinion helps the next customers"),
			"message": _(
				"Hello {customer},\n\nYou have had time to try {product}. Tell others what you think of it: a few words on the product page are enough."
			),
			"button_label": _("Write a review"),
		},
		"go_with": {
			"subject": _("What goes well with {product}"),
			"heading": _("To go with your purchase"),
			"message": _(
				"Hello {customer},\n\nHave a look at what goes well with {product}, and at what is new in the shop."
			),
			"button_label": _("Visit the shop"),
		},
		"still_happy": {
			"subject": _("Still happy with {product}?"),
			"heading": _("We are still here for you"),
			"message": _(
				"Hello {customer},\n\nA question about {product}, or advice on how to use it? Reply to this email and we will help."
			),
			"button_label": _("See the product"),
		},
		"next_time": {
			"subject": _("Shall we see you again soon?"),
			"heading": _("It is time for your next visit"),
			"message": _(
				"Hello {customer},\n\nYour last order was {product}. Come and see what we have for you now."
			),
			"button_label": _("Visit the shop"),
		},
		"been_a_while": {
			"subject": _("It has been a while"),
			"heading": _("We would be glad to see you again"),
			"message": _(
				"Hello {customer},\n\nThe shop has changed since your last order. Come and see what is new, whenever it suits you."
			),
			"button_label": _("Visit the shop"),
		},
		"restock": {
			"subject": _("Time to get more {product}?"),
			"heading": _("Nearly finished?"),
			"message": _(
				"Hello {customer},\n\nYour {product} may be running out. You can order it again here, in a few clicks."
			),
			"button_label": _("Order it again"),
		},
	}


def in_the_buyers_language(copy: dict) -> dict:
	"""A starter text left as it was leaves in the language of the order. What the merchant wrote leaves as written.

	The language of the order is the current one: the email is written inside `print_language`."""
	known = {}
	for language in TEXT_LANGUAGES:
		with print_language(language):
			for email, fields in texts().items():
				known.update({text: (email, field) for field, text in fields.items()})
	words = texts()

	def read(value):
		email, field = known.get(cstr(value).replace("\r\n", "\n").strip()) or (None, None)
		return words[email][field] if email else value

	return {field: read(value) for field, value in copy.items()}


def find_unknown_word(text: str) -> str | None:
	"""The first word in braces that nothing fills in: `{produit}` would reach the buyer as it is written."""
	return next((word for word in BRACED.findall(cstr(text)) if not PLACEHOLDER.fullmatch(word)), None)


def fill(text: str, values: dict[str, str]) -> str:
	return PLACEHOLDER.sub(lambda found: values[found[1]], cstr(text))


# The orders an automation is about.


def find_products(names) -> list[str]:
	"""The items the merchant named, by code or by the name the shop shows. A name nobody has is refused."""
	found = []
	for name in filter(None, (cstr(name).strip() for name in names or [])):
		items = find_items(name)
		if not items:
			frappe.throw(_("No product is called {0}. Write its name or its code.").format(name))
		found += items
	return list(dict.fromkeys(found))


def find_items(name: str) -> list[str]:
	if item_code := frappe.db.exists("Item", name):
		return [item_code]
	codes = frappe.get_all("Item", filters={"item_name": name, "disabled": 0}, pluck="name")
	if shown := frappe.get_all("Style Attribute Variant", filters={"display_name": name}, pluck="name"):
		codes += frappe.get_all(
			"Color Size Item",
			filters={"parenttype": "Style Attribute Variant", "parent": ["in", shown]},
			pluck="item_code",
		)
	return list(dict.fromkeys(product_of(code) for code in codes if code))


def product_of(item_code: str) -> str:
	return frappe.get_cached_value("Item", item_code, "variant_of") or item_code


def choose(order, products=None, categories=None) -> dict:
	"""What a "Choose the orders" step leaves to the emails after it: the items of the order that were chosen.

	No product and no category chosen: every order, every item. A product deleted since counts for nothing."""
	wanted = {code for name in products or [] for code in find_items(cstr(name).strip())}
	categories = [category for category in categories or [] if category]
	every = not (products or categories)
	items = [
		row.item_code
		for row in order.items
		if every
		or not wanted.isdisjoint((row.item_code, product_of(row.item_code)))
		or (categories and is_in_categories(row.item_code, categories))
	]
	return {"in_scope": cint(bool(items)), "items": list(dict.fromkeys(items))}


def is_in_categories(item_code: str, categories: list[str]) -> bool:
	item_group = frappe.get_cached_value("Item", item_code, "item_group")
	if any(item_group in get_item_group_tree(category) for category in categories):
		return True
	return not get_product_categories(item_code).isdisjoint(get_mirrored_categories(categories))


def chosen_items(order, outputs: dict | None) -> list[str]:
	"""The items every "Choose the orders" step of the run kept, less what was sent back; the largest amount first."""
	rows = [row for row in order.items if row.item_code and flt(row.get("returned_qty")) < flt(row.qty)]
	items = [row.item_code for row in sorted(rows, key=lambda row: -flt(row.amount))]
	for output in (outputs or {}).values():
		if isinstance(output, dict) and "in_scope" in output:
			items = [item for item in items if item in (output.get("items") or [])]
	return list(dict.fromkeys(items))


# Whether the shop still writes.


def why_ended(order, *, started_by=None, starts_at_handover=False, outputs=None) -> str | None:
	"""Why this order gets no more email of this automation, whatever the next one says. None: go on."""
	from commera.emails.notifications import get_order_recipient

	if not order or is_cancelled(order):
		return "cancelled"
	if order.get("custom_ecommerce_status") == "Returned" or not chosen_items(order, None):
		return "returned"
	# The handover starts a run of its own. The one of the order leaves it the rest.
	if started_by == PLACED and starts_at_handover and is_handed_over(order.name):
		return "handed_over"
	if not chosen_items(order, outputs):
		return "out_of_scope"
	email = get_order_recipient(order)
	if not email:
		return "no_email"
	if is_unsubscribed(email, order.customer):
		return "unsubscribed"
	if not cint(order.get(NOTICE_FIELD)) and not is_email_subscribed(email):
		return "not_told"
	return None


def is_handed_over(order_name: str) -> bool:
	return bool(handed_over_on(order_name))


def handed_over_on(order_name: str):
	"""Delivered, or collected at the store: the event is fired once and kept."""
	key = get_event_key(HANDED_OVER, "Sales Order", order_name, None)
	return frappe.db.get_value("Commera Event", key, "creation")


def is_unsubscribed(email: str, customer: str | None = None) -> bool:
	"""They refused these messages, here or in another app (`message_rules.py`), or left the shop's newsletter."""
	email = cstr(email).strip().lower()
	left_newsletter = {"email_group": ["in", get_groups()], "email": email, "unsubscribed": 1}
	return bool(has_refused(email, customer) or frappe.db.exists("Email Group Member", left_newsletter))


def bought_since(order) -> set[str]:
	"""The items the buyer ordered after this order, or bought without an order: at the till, at the office."""
	buyer = {"customer": order.customer}
	if order.contact_email:
		buyer["contact_email"] = order.contact_email
	later = {"creation": [">", order.creation]}
	orders = frappe.get_all(
		"Sales Order",
		filters={
			**later,
			"docstatus": ["<", 2],
			"name": ["!=", order.name],
			EXCHANGE_FIELD: ["is", "not set"],
		},
		or_filters=buyer,
		pluck="name",
	)
	invoices = frappe.get_all(
		"Sales Invoice", filters={**later, "docstatus": 1, "is_return": 0}, or_filters=buyer, pluck="name"
	)
	found = set()
	if orders:
		found.update(
			frappe.get_all("Sales Order Item", filters={"parent": ["in", orders]}, pluck="item_code")
		)
	if invoices:
		# An invoice of an order says nothing new: this order's own is written after it.
		found.update(
			frappe.get_all(
				"Sales Invoice Item",
				filters={"parent": ["in", invoices], "sales_order": ["is", "not set"]},
				pluck="item_code",
			)
		)
	return found - {None, ""}


def items_to_buy_again(order, items: list[str]) -> tuple[list[str], str | None]:
	"""(the items not bought again that the shop still sells, or why none is left)"""
	bought = {product_of(item) for item in bought_since(order)}
	left = [item for item in items if product_of(item) not in bought]
	if not left:
		return [], "bought_again"
	sold = {line["item_code"] for line in get_sellable_recovery_lines(dict.fromkeys(left, 1))}
	left = [item for item in left if item in sold]
	return left, None if left else "not_for_sale"


def get_sent_key(order_name: str, automation: str, step: str) -> str:
	return get_event_key(SENT, "Sales Order", order_name, f"{automation}-{step}")


def was_sent(order_name: str, automation: str, step: str) -> bool:
	return bool(frappe.db.exists("Commera Event", get_sent_key(order_name, automation, step)))


def mark_sent(order_name: str, automation: str, step: str) -> None:
	keep(SENT, order_name, get_sent_key(order_name, automation, step))


def keep(event: str, order_name: str, key: str) -> None:
	"""Written without the hooks of a new document: Quest took it for an event of the shop, inside the run that wrote it,
	refused the loop and left a line in the error log for each email."""
	frappe.get_doc(
		{
			"doctype": "Commera Event",
			"event": event,
			"commerce_event": event,
			"reference_doctype": "Sales Order",
			"reference_name": order_name,
			"event_key": key,
		}
	).db_insert()


# One review for one delivery.


def is_review_asked(order, address: str) -> bool:
	"""By another automation of the shop, or by another app since this order was handed over (`message_rules.py`)."""
	if frappe.db.exists("Commera Event", get_event_key(ASKED, "Sales Order", order.name, None)):
		return True
	since = handed_over_on(order.name) or order.creation
	return ask_the_others(REVIEW_ASKED, customer=order.customer, address=address, since=since)


def mark_review_asked(order_name: str) -> None:
	keep(ASKED, order_name, get_event_key(ASKED, "Sales Order", order_name, None))


def asked_for_a_review(customer: str | None = None, address: str | None = None, since=None) -> bool:
	"""The shop's own answer to the other apps (`neoffice_review_asked`)."""
	buyer = {
		field: value for field, value in {"customer": customer, "contact_email": address}.items() if value
	}
	orders = frappe.get_all("Sales Order", or_filters=buyer, pluck="name") if buyer else []
	asked = {"commerce_event": ASKED, "reference_name": ["in", orders], "creation": [">", since]}
	return bool(orders and frappe.db.exists("Commera Event", asked))


# What the email shows.


def describe_products(order, items: list[str]) -> list[dict]:
	"""Name, picture and page of each product, in the language and the shop of the order. A product no longer in the shop
	keeps its name and has no page."""
	language = resolve_language_code(order.language)
	origin = get_order_email_origin(order.get(STAMP_FIELD)).rstrip("/")
	names = {row.item_code: row.item_name for row in order.items}
	with pin_localization(resolve(f"/{language}/")[0]):
		published = LineProducts(items).get_cart_products()
	found, seen = [], set()
	for item in items:
		product = published.get(item) or {}
		handle = product.get("handle")
		if (handle or item) in seen:
			continue
		seen.add(handle or item)
		image = product.get("image")
		found.append(
			{
				"item_name": product.get("title") or names.get(item) or item,
				"variant": product.get("variant_title"),
				"image": f"{origin}{image}" if cstr(image).startswith("/") else image,
				"url": f"{origin}/{language}/products/{handle}" if handle else None,
			}
		)
	return found


def get_shop_link(order, path: str) -> str:
	"""A link as the merchant writes it ("/products"), in the shop and the language of the order."""
	if not path.startswith("/") or path.startswith("//"):
		return path
	origin = get_order_email_origin(order.get(STAMP_FIELD)).rstrip("/")
	return f"{origin}/{resolve_language_code(order.language)}{path}"


def get_buyer_name(order) -> str:
	name = cstr(order.customer_name).strip()
	if frappe.db.get_value("Customer", order.customer, "customer_type") == "Individual":
		return name.split(" ")[0]
	return name


# What the checkout says.


def are_on() -> bool:
	"""An automation that writes after an order is switched on: the checkout tells the buyer that they may refuse."""
	if not quest_runs_the_shop():
		flows = frappe.get_all(
			"Automation Action",
			filters={"parenttype": "Automation Flow", "action_type": FOLLOW_UP_ACTION},
			pluck="parent",
		)
		return bool(flows and frappe.db.exists("Automation Flow", {"name": ["in", flows], "enabled": 1}))
	if not quest_is_installed():
		return False
	return bool(
		frappe.db.exists(
			"Automation Record",
			{"kind": "Workflow", "status": "active", "payload": ["like", f"%{FOLLOW_UP}%"]},
		)
	)
