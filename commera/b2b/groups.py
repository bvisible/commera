# //// Neoffice — added file (no upstream equivalent)
"""The customer groups that buy as businesses, and what each is offered. Nothing is decided here: the payment methods
and the delivery options hold their own boxes, the group its price list and its terms of payment."""

import frappe
from frappe import _
from frappe.utils import cint

from commera import shop
from commera.b2b.neo_settings import is_sold_in_a_market
from commera.commera_b2b.method_rules import (
	ACCOUNT_SETTINGS,
	FIRST_ORDER_FIELD,
	GROUPS_FIELD,
	SHOPS_FIELD,
	get_group_lineage,
	get_method_groups,
	pays_first_order_by_transfer,
)
from commera.commera_b2b.offline import ACCOUNT, TRANSFER, get_method_settings, is_offline
from commera.commera_b2b.reseller_catalogues import GROUP_FIELD as CATALOGUES_FIELD
from commera.commera_payment_gateways.connectors import get_available_payment_modes
from commera.discounts.records import get_company
from commera.shipping.pricing import get_enabled_services

GROUP = "Customer Group"
TEMPLATE = "Payment Terms Template"
TERM = "Payment Terms Template Detail"
WHOLESALE_FIELD = "neo_wholesale"
AFTER_INVOICE = "Day(s) after invoice date"


def get_admitted() -> dict:
	"""group -> the shops for businesses that admit it."""
	if not shop.has_profiles():
		return {}
	shops = frappe.get_all("Website Profile", filters={"b2b_only": 1}, pluck="name")
	rows = frappe.get_all(
		"Website Profile Customer Group",
		filters={"parenttype": "Website Profile", "parent": ["in", shops or [""]]},
		fields=["parent", "customer_group"],
	)
	admitted = {}
	for row in rows:
		admitted.setdefault(row.customer_group, []).append(row.parent)
	return admitted


def get_groups() -> list:
	"""The groups the merchant put on the page, and those a shop for businesses admits. Groups that hold customers
	only: a list and terms are read on the customer's own group, never on the one above it."""
	names = {name for group in get_admitted() for name in get_tree(group)}
	if frappe.get_meta(GROUP).has_field(WHOLESALE_FIELD):
		names |= set(frappe.get_all(GROUP, filters={WHOLESALE_FIELD: 1}, pluck="name"))
	filters = {"name": ["in", list(names) or [""]], "is_group": 0}
	return frappe.get_all(GROUP, filters=filters, pluck="name", order_by="name")


def get_admitting_shops(group: str) -> list:
	"""The shops for businesses that admit the group, by its name or by a group above it."""
	lineage = get_group_lineage(group)
	return sorted(
		{name for admitted, shops in get_admitted().items() if admitted in lineage for name in shops}
	)


def get_tree(group: str) -> list:
	bounds = frappe.db.get_value(GROUP, group, ["lft", "rgt"], as_dict=True)
	if not bounds:
		return []
	filters = {"lft": [">=", bounds.lft], "rgt": ["<=", bounds.rgt]}
	return frappe.get_all(GROUP, filters=filters, pluck="name")


def count_customers(group: str) -> int:
	return frappe.db.count("Customer", {"disabled": 0, "customer_group": group})


def count_resellers() -> int:
	"""The customers who buy as businesses: approved, or not refused and of a group a shop for businesses admits."""
	admitted = {name for group in get_admitted() for name in get_tree(group)}
	rows = frappe.get_all(
		"Customer",
		filters={"disabled": 0},
		or_filters={"commera_b2b_status": "Approved", "customer_group": ["in", list(admitted) or [""]]},
		fields=["commera_b2b_status"],
	)
	return sum(row.commera_b2b_status != "Rejected" for row in rows)


# Terms of payment.


def read_terms(template: str | None) -> tuple:
	"""(days, words): the days of a template that is one payment N days after the invoice, else None and its name."""
	if not template:
		return None, None
	fields = ["due_date_based_on", "credit_days", "discount"]
	rows = frappe.get_all(TERM, filters={"parenttype": TEMPLATE, "parent": template}, fields=fields)
	if len(rows) != 1 or rows[0].due_date_based_on != AFTER_INVOICE or rows[0].discount:
		return None, template
	days = cint(rows[0].credit_days)
	return days, _("{0} days net").format(days) if days else _("On receipt of the invoice")


def read_company_terms() -> dict:
	"""The terms of a group that has none of its own."""
	days, words = read_terms(frappe.get_cached_value("Company", get_company(), "payment_terms"))
	return {"payment_days": days, "payment_label": words}


def find_terms(days: int, current: str | None = None) -> str:
	"""The template that says `days`: the one in place, else one the ERP has, else a new one."""
	filters = {"parenttype": TEMPLATE, "credit_days": days, "due_date_based_on": AFTER_INVOICE}
	names = frappe.get_all(TERM, filters=filters, pluck="parent", order_by="parent")
	for name in [current, *names]:
		if name and read_terms(name)[0] == days:
			return name
	title = _("{0} days net").format(days) if days else _("On receipt of the invoice")
	if frappe.db.exists(TEMPLATE, title):
		title = f"{title} ({frappe.generate_hash(length=4)})"
	template = frappe.new_doc(TEMPLATE)
	template.template_name = title
	row = {"invoice_portion": 100, "due_date_based_on": AFTER_INVOICE, "credit_days": days}
	template.append("terms", row)
	return template.insert(ignore_permissions=True).name


# What a group is offered.


def read_payments() -> list:
	"""Each method in service: name, title, shops, groups. The two without a provider first."""
	rows = []
	for name in get_available_payment_modes():
		settings = get_method_settings(name)
		rows.append(
			{
				"name": name,
				"title": _(name) if is_offline(name) else name,
				"shops": [row.website_profile for row in (settings and settings.get(SHOPS_FIELD)) or []],
				"groups": get_method_groups(settings) if settings else [],
			}
		)
	first = {TRANSFER: 0, ACCOUNT: 1}
	return sorted(rows, key=lambda row: (first.get(row["name"], 2), row["title"]))


def read_deliveries() -> list:
	return [
		{
			"name": service["name"],
			"title": service["title"],
			"shops": service.get(SHOPS_FIELD) or [],
			"groups": service.get(GROUPS_FIELD) or [],
		}
		for service in get_enabled_services()
	]


def keep_for(group: str, offers: list) -> list:
	lineage = get_group_lineage(group)
	return [offer for offer in offers if not offer["groups"] or lineage & set(offer["groups"])]


def get_scope(offer: dict, lineages: list) -> str:
	"""Whom an offer is for, in the words of the screen; `lineages`: each group of the page with those above it."""
	if offer["name"] == ACCOUNT:
		return "business_only"
	if offer["groups"]:
		ticked = set(offer["groups"])
		every = len(lineages) > 1 and all(lineage & ticked for lineage in lineages)
		return "both_groups" if every else "group"
	return "shops" if offer["shops"] else "everyone"


def read_group(name: str) -> dict:
	fields = ["name", "default_price_list", "payment_terms"]
	if frappe.get_meta(GROUP).has_field(CATALOGUES_FIELD):
		fields.append(CATALOGUES_FIELD)
	group = frappe.db.get_value(GROUP, name, fields, as_dict=True)
	days, words = read_terms(group.payment_terms)
	by_transfer = pays_first_order_by_transfer(get_group_lineage(name))
	price_list = group.default_price_list
	return {
		"group": group.name,
		"customers": count_customers(name),
		# One no market sells in is charged to nobody: the group pays the public price.
		"price_list": price_list if is_sold_in_a_market(price_list) else None,
		"payment_days": days,
		"payment_label": words,
		"first_order": "transfer_first" if by_transfer else "invoice_now",
		"catalogues": bool(group.get(CATALOGUES_FIELD)),
	}


def read_invoice_method() -> dict:
	"""Paying on an invoice: never offered to the public, whatever is ticked (method_rules.may_pay_on_account). Its own
	terms, when it has some, are those of every order paid this way, before the group's (offline.py)."""
	settings = frappe.get_cached_doc(ACCOUNT_SETTINGS)
	days, words = read_terms(settings.payment_terms_template)
	return {
		"payment_days": days,
		"payment_label": words,
		"enabled": ACCOUNT in get_available_payment_modes(),
		"shops": [row.website_profile for row in settings.get(SHOPS_FIELD) or []],
		"groups": get_method_groups(settings),
		"public": False,
	}


# Writing.


def save_group(name: str, values: dict) -> None:
	group = frappe.get_doc(GROUP, name, for_update=True)
	if "price_list" in values:
		group.default_price_list = values["price_list"] or None
	if "payment_days" in values:
		days = values["payment_days"]
		group.payment_terms = None if days is None else find_terms(days, group.payment_terms)
	if "first_order" in values:
		by_transfer = values["first_order"] == "transfer_first"
		if not by_transfer:
			refuse_an_inherited_transfer(name)
		group.set(FIRST_ORDER_FIELD, int(by_transfer))
	if "catalogues" in values:
		group.set(CATALOGUES_FIELD, int(bool(values["catalogues"])))
	group.save(ignore_permissions=True)


def refuse_an_inherited_transfer(name: str) -> None:
	"""The rule of a group above holds for this one too: an invoice at once would be saved and not applied."""
	for above in sorted(get_group_lineage(name) - {name}):
		if pays_first_order_by_transfer({above}):
			frappe.throw(
				_(
					"The customer group {0}, above this one, asks for a transfer first: change it there."
				).format(above)
			)


def set_wholesale(name: str, wholesale: bool) -> None:
	group = frappe.get_doc(GROUP, name, for_update=True)
	group.set(WHOLESALE_FIELD, int(wholesale))
	group.save(ignore_permissions=True)
