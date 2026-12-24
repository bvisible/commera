# //// Neoffice — added file (no upstream equivalent)
"""The price list a merchant gives to one customer. It lives on ERPNext's own field, `Customer.default_price_list`, which
the desk reads too: an order typed there charges what the shop charges. Upstream keeps it in a field of its own,
`commera_b2b_price_list`, which only the shop knows: a list found there still counts, and the next save moves it."""

import frappe
from frappe import _
from frappe.utils import cstr

from commera.b2b.neo_settings import is_sold_in_a_market


def get_given_list(customer) -> str | None:
	"""The list of their own as the card shows it, whether it can be charged today or not."""
	return customer.get("commera_b2b_price_list") or customer.get("default_price_list") or None


def get_customer_list(customer) -> str | None:
	"""The list of their own, whatever its currency. An order of the desk passes over one that is switched off, and so
	does this."""
	if name := customer.get("commera_b2b_price_list"):
		return name
	name = customer.get("default_price_list")
	listed = (
		frappe.get_cached_value("Price List", name, ["enabled", "selling"], as_dict=True) if name else None
	)
	return name if listed and listed.enabled and listed.selling else None


def get_lists_to_offer(customer) -> list:
	"""The lists a merchant may choose for them, by name, and the one they have. The shop charges the public price to a
	customer whose list is in a currency no market sells in, while the desk converts it: that one is not offered."""
	names = frappe.get_all("Price List", filters={"enabled": 1, "selling": 1}, pluck="name")
	given = get_given_list(customer)
	return sorted({name for name in names if is_sold_in_a_market(name)} | ({given} if given else set()))


def keep_on_the_record(customer, price_list: str | None) -> None:
	"""After upstream's code wrote its own field: the list goes to ERPNext's. `price_list` is what the merchant sent, None
	when they changed nothing. ERPNext's field charges whoever it is on, so only an approved customer is given a list: a
	page left open while a colleague removed the access would give it back."""
	if customer.commera_b2b_status != "Approved":
		if cstr(price_list).strip():
			frappe.throw(_("Give this customer wholesale access before you choose a price list for them."))
		return
	if price_list is None and not customer.commera_b2b_price_list:
		return
	customer.default_price_list = customer.commera_b2b_price_list
	customer.commera_b2b_price_list = None


def take_back(customer) -> None:
	"""Wholesale access removed: their list goes with it, or the desk would keep charging it; the merchant is told so
	first. A request that is declined takes nothing away from a customer who already had a list."""
	if customer.commera_b2b_status == "Approved":
		customer.default_price_list = customer.commera_b2b_price_list = None


def get_list_to_approve(customer) -> str | None:
	"""A list that makes the approval worth something: theirs, the store's wholesale one, their group's, their shop's."""
	from commera.b2b.card import get_effective_list, get_shop_name

	if (name := get_customer_list(customer)) and is_sold_in_a_market(name):
		return name
	if name := frappe.get_cached_doc("Commera Settings").b2b_default_price_list:
		return name
	if customer.customer_group:
		if name := frappe.db.get_value("Customer Group", customer.customer_group, "default_price_list"):
			return name
	charged = get_effective_list(customer, get_shop_name(customer))
	return charged["name"] if charged else None
