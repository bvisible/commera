# //// Neoffice — added file (no upstream equivalent)
"""The questions asked about the products, read and answered from the dashboard. They are the messages of the site
(product_questions.py): the ERP lists the same ones, and an answer given there is seen here."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera import product_questions
from commera.api.admin.orders import get_customer_summary
from commera.platform.list_query import build_day_condition, get_list_order_by, parse_list_conditions
from commera.platform.roles import SHOP_OWNER_ROLES
from commera.product_questions import (
	get_headline,
	get_public_price,
	get_quantity,
	read_products,
)
from commera.webshop_catalog.quantities import get_measured_units, name_counted

PAGE_LENGTH = 20
MAX_PAGE_LENGTH = 100
TABS = ("to_answer", "answered", "held")
SORT_FIELDS = {"date": "creation"}
FILTER_FIELDS = ("item_code", "on_product_page", "creation")


def get_theme():
	"""The questions, for who runs the shop."""
	frappe.only_for(SHOP_OWNER_ROLES)
	if not product_questions.are_offered():
		frappe.throw(_("This site keeps no questions about products."), frappe.DoesNotExistError)
	return product_questions.theme()


@frappe.whitelist()
def get_questions(
	tab: str = "to_answer",
	search: str | None = None,
	start: int = 0,
	page_length: int = PAGE_LENGTH,
	sort_by: str = "date",
	sort_order: str = "desc",
	conditions: list | str | None = None,
) -> dict:
	theme = get_theme()
	tab = tab if tab in TABS else TABS[0]
	listed = theme.list_questions(
		tab,
		search=cstr(search),
		filters=[build_condition(*row) for row in parse_list_conditions(conditions, FILTER_FIELDS)],
		order_by=get_list_order_by(SORT_FIELDS, sort_by, sort_order),
		start=cint(start),
		page_length=min(cint(page_length) or PAGE_LENGTH, MAX_PAGE_LENGTH),
	)
	products = read_products([row["item_code"] for row in listed["rows"]])
	return {
		"questions": [describe_row(row, products.get(row["item_code"])) for row in listed["rows"]],
		"total": listed["counts"][tab],
		"tab_counts": listed["counts"],
	}


def build_condition(fieldname: str, operator_name: str, value):
	"""The day a question came filters by day: its stamp carries a time too."""
	if fieldname == "creation":
		return build_day_condition(frappe.qb.DocType("Website Message").creation, operator_name, value)
	return [fieldname, operator_name, value]


def describe_row(row: dict, product) -> dict:
	headline = get_headline(row["text"])
	return {
		"name": row["name"],
		"headline": headline,
		"text": "" if headline == " ".join(row["text"].split()) else row["text"][:300],
		"person": row["person"],
		"creation": row["creation"],
		"on_product_page": row["on_product_page"],
		"can_publish": row["can_publish"],
		"product": product and {"title": product.title, "image": product.image},
	}


@frappe.whitelist()
def get_question(name: str) -> dict:
	question = get_theme().read_question(cstr(name))
	item_code = question["item_code"]
	product = read_products([item_code]).get(item_code)
	quantity, unit = get_quantity(item_code), get_measured_units([item_code]).get(item_code)
	customer = question["person"]["customer"]
	question["headline"] = get_headline(question["text"])
	question["product"] = product and {
		"title": product.title,
		"option": product.option,
		"image": product.image,
		"style": product.style,
		"page": product.page,
		"route": product.route,
		"price": get_public_price(item_code, question["site_profile"]),
		"quantity": quantity,
		"unit": name_counted(unit, quantity or 0) if unit else None,
	}
	question["person"]["summary"] = get_customer_summary(customer) if customer else None
	return question


@frappe.whitelist(methods=["POST"])
def answer_question(name: str, answer: str, on_product_page: bool | int = 0) -> dict:
	"""Sends the answer by email. `on_product_page` shows it with its question on the page of the product."""
	get_theme().answer(cstr(name), cstr(answer), on_product_page=bool(cint(on_product_page)))
	return get_question(name)


@frappe.whitelist(methods=["POST"])
def set_on_product_page(name: str, shown: bool | int) -> dict:
	get_theme().set_on_product_page(cstr(name), bool(cint(shown)))
	return get_question(name)


@frappe.whitelist(methods=["POST"])
def make_ticket(name: str) -> dict:
	get_theme().make_ticket(cstr(name))
	return get_question(name)


@frappe.whitelist(methods=["POST"])
def release_question(name: str) -> dict:
	"""A question held as a script's was written by a person: it waits for its answer, like the others."""
	get_theme().release(cstr(name))
	return get_question(name)


@frappe.whitelist(methods=["POST"])
def close_question(name: str) -> dict:
	"""Nothing is left to answer: the person was called back."""
	get_theme().mark_done(cstr(name))
	return get_question(name)
