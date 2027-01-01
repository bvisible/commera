# //// Neoffice — added file (no upstream equivalent): what a visitor asks about a product, and the shop's answer.
"""The questions are messages of the site (neoffice_theme/product_questions.py), so the shop and the ERP read one list.
Here is what the shop adds: the product, the email that carries the answer, what the product's page shows."""

import re
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cstr, get_url, validate_email_address, validate_phone_number

from commera import customer_language, guest_forms, guest_gates, shop, shop_catalogue
from commera.catalog.images import get_item_images
from commera.catalog.stock import get_available_stocks, get_quantity_available
from commera.emails.notifications import deliver_customer_email, get_brand_context, get_variant_labels
from commera.localization.market_prices import MarketPrices
from commera.platform.roles import SHOP_OWNER_ROLES
from commera.sdk.format import date
from commera.storefront.cache import bump_reviews
from commera.webshop_catalog import restock
from commera.webshop_catalog.storefront import get_on_request_item_codes

PAGE = "Style Attribute Variant"
SIZE = "Color Size Item"
ANSWER_EMAIL = "question_answered"
QUESTION_MAX = 2000
HEADLINE_MAX = 120
# A sentence ends with its mark, or with the line.
SENTENCES = re.compile(r"(?<=[.!?؟…])\s+|\n+")


def theme():
	"""Where the questions are kept. Asked for only after `are_offered`."""
	from neoffice_theme import product_questions

	return product_questions


def are_offered() -> bool:
	return guest_forms.are_offered() and theme().is_ready()


# Asked, from the product's page.


def ask(
	product: str, *, question, email, full_name, phone="", item_code="", token="", elapsed="", captcha=""
):
	"""The same silence for everybody: a sending held as a script's, or repeated, is answered like any other."""
	if not are_offered():
		frappe.throw(_("This form is not available."), frappe.DoesNotExistError)
	page = get_page(product)
	question, full_name, email, phone = (cstr(value).strip() for value in (question, full_name, email, phone))
	if not question:
		frappe.throw(_("Write your question first."))
	if len(question) > QUESTION_MAX:
		frappe.throw(_("Your question is too long."))
	if not full_name:
		frappe.throw(_("Please give your name."))
	if not validate_email_address(email):
		frappe.throw(_("Please give a valid email address: the answer is sent there."))
	if phone:
		validate_phone_number(phone, throw=True)
	asked = guest_forms.check(
		guest_forms.QUESTION,
		text=question,
		email=email,
		phone=phone,
		full_name=full_name,
		about=page.name,
		token=token,
		elapsed=elapsed,
		captcha=captcha,
	)
	if asked.repeated:
		return
	# A call has no prefix: on a page in a language of the website profile, frappe.local.lang is the shop's own.
	language = customer_language.get_request_language() or frappe.local.lang
	theme().file_question(
		item_code=get_asked_item(page, cstr(item_code)),
		subject=_("Question about {0}", language).format(page.title),
		text=question,
		email=email,
		phone=phone,
		full_name=full_name,
		language=language,
		reasons=asked.reasons,
	)


def get_page(product: str):
	"""The page of a product this shop shows, or a refusal: a question is about what its visitor can see."""
	page = frappe.db.get_value(
		PAGE,
		{"name": cstr(product), "is_published": 1},
		["name", "item_style", "display_name", "route"],
		as_dict=True,
	)
	if not page or not shop.sells_page(page.name):
		frappe.throw(_("Product {0} not found").format(cstr(product)[:140]), frappe.DoesNotExistError)
	page.sizes = get_sizes([page.name])
	page.title = page.display_name or frappe.db.get_value("Item", page.item_style, "item_name")
	return page


def get_sizes(pages: list) -> list[str]:
	return frappe.get_all(
		SIZE,
		filters={"parenttype": PAGE, "parent": ["in", pages or [""]]},
		pluck="item_code",
		order_by="idx asc",
	)


def get_asked_item(page, item_code: str) -> str:
	"""The size the visitor had chosen, the only one there is, else the product."""
	if item_code in page.sizes:
		return item_code
	return page.sizes[0] if len(page.sizes) == 1 else page.item_style


# On the product's page.


def get_product_questions(product) -> dict:
	"""Jinja: whether the page may offer to ask, who asks, and the questions the merchant shows with their answers. They
	follow the product: what is true of the white one is read on the page of the red one."""
	if not are_offered():
		return {"offered": False, "shown": []}
	style = frappe.db.get_value(PAGE, product["id"], "item_style")
	pages = frappe.get_all(PAGE, filters={"item_style": style}, pluck="name")
	shown = theme().shown_for(list({style, *get_sizes(pages)}))
	return {
		"offered": True,
		"shown": [{**row, "day": date(row["on"], "long")} for row in shown],
		"person": get_person(),
	}


def get_person() -> dict:
	"""A signed-in customer does not write his name and address again."""
	if frappe.session.user == "Guest":
		return {"full_name": "", "email": ""}
	return frappe.db.get_value("User", frappe.session.user, ["full_name", "email"], as_dict=True)


def refresh_pages(message, method=None):
	"""doc_events of Website Message: only a question about a product is read by a page of the shop."""
	if message.get("came_from") == "product":
		bump_reviews()


# Answered, by email.


def send_answer(message, answer: str, mail: dict) -> bool:
	"""Hook `product_question_mail` of the theme: the answer leaves in the shop's own email. `mail` is the plain one it
	stands for, whose subject and reply address bring the next words of the person back into the conversation."""
	stamp = message.get("site_profile")
	brand = get_brand_context(origin=shop.get_origin(stamp) or None)
	product = read_products([message.item_code]).get(message.item_code) or frappe._dict(title=message.subject)
	price = get_public_price(message.item_code, stamp)
	if not reads_public_price(message, stamp):
		price["amount"] = None
	deliver_customer_email(
		ANSWER_EMAIL,
		mail["recipients"],
		{
			"brand": brand,
			"store_name": brand["name"],
			"answer": answer,
			"question": theme().plain(message.message),
			"product_url": get_link(message, product),
			"currency": price["currency"],
			"product": {
				"item_name": product.title,
				"variant": product.option,
				"price": price["amount"],
				"image": get_url(product.image) if product.image else None,
			},
		},
		reference=message,
		language=message.get("language") or None,
		subject=mail["subject"],
		reply_to=mail.get("reply_to"),
	)
	return True


def get_link(message, product) -> str | None:
	"""The page of the product, in the language of the question, open on the size it was about."""
	if not product.route:
		return None
	stamp = message.get("site_profile")
	path = restock.get_path(product.route, get_sizes([product.page]), message.item_code)
	return shop.get_url(customer_language.get_page_prefix(message.get("language"), stamp) + path, stamp)


def reads_public_price(message, stamp: str | None) -> bool:
	"""No price in an email to who reads none on the page, or reads another one."""
	name = shop.get_shop_of(stamp)
	if guest_gates.hides_public_prices():
		return False
	if name and frappe.db.get_value("Website Profile", name, "hide_price_for_guest"):
		return False
	codes = get_codes(message.item_code)
	if len(get_on_request_item_codes(codes)) == len(codes):
		return False
	return not frappe.db.exists("User", message.email) or restock.pays_the_public_price(message.email, stamp)


def get_question_page(user: str, name: str) -> str | None:
	"""Hook `product_question_page` of the theme: the bell of who runs the shop opens the question there."""
	if not set(SHOP_OWNER_ROLES) & set(frappe.get_roles(user)):
		return None
	return f"/commera/questions?question={quote(name)}"


# Read by the merchant.


def read_products(item_codes: list) -> dict:
	"""item code -> its page of the shop, its option and its picture, for a list of questions."""
	codes = list({code for code in item_codes if code})
	if not codes:
		return {}
	page = frappe.qb.DocType(PAGE)
	size = frappe.qb.DocType(SIZE)
	of_size = {
		row.item_code: row
		for row in (
			frappe.qb.from_(size)
			.join(page)
			.on((size.parent == page.name) & (size.parenttype == PAGE))
			.select(size.item_code, page.name.as_("page"), page.item_style, page.display_name, page.route)
			.where(size.item_code.isin(codes))
			.orderby(page.is_published)
		).run(as_dict=True)
	}
	of_style = {
		row.item_style: row
		for row in frappe.get_all(
			PAGE,
			filters={"item_style": ["in", codes]},
			fields=["name as page", "item_style", "display_name", "route"],
			order_by="is_published asc",
		)
	}
	images, options = get_item_images(codes), get_variant_labels(codes)
	products = {}
	for item in frappe.get_all(
		"Item", filters={"name": ["in", codes]}, fields=["name", "item_name", "variant_of"]
	):
		shown = of_size.get(item.name) or of_style.get(item.name) or frappe._dict()
		products[item.name] = frappe._dict(
			title=shown.display_name or item.item_name,
			option=options.get(item.name),
			image=images.get(item.name),
			route=shown.route,
			style=shown.item_style or item.variant_of or item.name,
			page=shown.page,
		)
	return products


def get_public_price(item_code: str, stamp: str | None = None) -> dict:
	"""The price a visitor of the shop of `stamp` reads: the lowest one, for a product asked about without a size."""
	prices = MarketPrices.of(None)
	if name := shop.get_shop_of(stamp):
		listed = next((row for row in shop_catalogue.get_shops() if row.name == name), None)
		prices = prices.for_shop(listed.price_list) if listed else prices
	codes = get_codes(item_code)
	sale, compare_at = prices.get_shown_rates(codes)
	found = [prices.price(sale.get(code), compare_at.get(code)) for code in codes]
	return {
		"amount": min((price for price in found if price is not None), default=None),
		"currency": prices.currency,
	}


def get_quantity(item_code: str) -> float | None:
	"""What the shop can still sell; None for what is not counted."""
	codes = get_codes(item_code)
	warehouse = frappe.get_cached_doc("Commera Settings").ecommerce_warehouse
	held = [get_quantity_available(stock) for stock in get_available_stocks(codes, warehouse).values()]
	if not held or None in held:
		return None
	return sum(max(quantity, 0) for quantity in held)


def get_codes(item_code: str) -> list[str]:
	"""The sizes of a product, or the size itself."""
	pages = frappe.get_all(PAGE, filters={"item_style": item_code}, pluck="name")
	return list(dict.fromkeys(get_sizes(pages))) or [item_code]


def get_headline(text: str) -> str:
	"""What a list says of a question: the first sentence that asks, else the first one that says something."""
	sentences = [" ".join(part.split()) for part in SENTENCES.split(cstr(text)) if part.strip()]
	asking = next((part for part in sentences if part.endswith(("?", "؟"))), None)
	saying = next((part for part in sentences if len(part.split()) > 2), None)
	headline = asking or saying or " ".join(sentences)
	return headline if len(headline) <= HEADLINE_MAX else f"{headline[: HEADLINE_MAX - 1].rstrip()}…"
