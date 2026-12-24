# //// Neoffice — added file (no upstream equivalent). A reseller's own side of their catalogues.
"""A reseller's own side: their brand, their margins, what they choose and make, its links, their feeds. Who they are comes
from the session, never from the call, and a refusal is a sentence of refusals.py."""

from contextlib import contextmanager

import frappe
from frappe.utils import cint

from commera.commera_b2b.partner_api import counter
from commera.commera_b2b.reseller_catalogues import (
	access,
	feeds,
	logo,
	making,
	preview,
	profile,
	refusals,
	share,
	words,
)

LOOKS_A_MINUTE = 120  # the calls that only show: each reads the catalogue


@contextmanager
def as_reseller(looks: bool = False):
	"""The customer of the session, who may make catalogues; what stops them is said in words."""
	customer = access.require_open()
	try:
		if looks and counter.hit("catalogue-looks", customer, 60)[0] > LOOKS_A_MINUTE:
			raise refusals.Refused("too_fast")
		yield customer
	except refusals.Refused as refusal:
		refusals.throw(refusal)


def read_json(value, kind: type):
	"""What a browser sent, or an empty one: a call with nonsense in it is refused by what reads the values."""
	if isinstance(value, str) and value:
		try:
			value = frappe.parse_json(value)
		except ValueError:
			value = None
	return value if isinstance(value, kind) else kind()


# ---------------------------------------------------------------------------------------------
# The brand


@frappe.whitelist(methods=["POST"])
def clean_catalogue_logo(image: str) -> dict:
	"""The picture as it would be kept, to look at before saving it. Nothing is written."""
	with as_reseller(looks=True):
		return {"logo": f"data:image/png;base64,{logo.read_upload(image)}"}


@frappe.whitelist(methods=["POST"])
def preview_catalogue_brand(values: dict | str, image: str | None = None, remove_logo: int = 0) -> dict:
	"""A cover and a page in the colours being chosen. Nothing is written."""
	with as_reseller(looks=True) as customer:
		return preview.show_brand(customer, read_json(values, dict), image, bool(cint(remove_logo)))


@frappe.whitelist(methods=["POST"])
def save_catalogue_brand(values: dict | str, image: str | None = None, remove_logo: int = 0) -> dict:
	with as_reseller() as customer:
		profile.save_brand(customer, read_json(values, dict), image, bool(cint(remove_logo)))
		return {"saved": True}


# ---------------------------------------------------------------------------------------------
# The margins


@frappe.whitelist(methods=["POST"])
def price_catalogue_examples(
	percent: str | float, rounding: str, with_vat: int, rules: list | str | None = None
) -> dict:
	"""What these margins make of a few products, saved or not. Nothing is written."""
	with as_reseller(looks=True) as customer:
		wanted = profile.clean_margins(percent, rounding, cint(with_vat), read_json(rules, list))
		return preview.price_examples(customer, wanted)


@frappe.whitelist(methods=["POST"])
def save_catalogue_margins(
	percent: str | float, rounding: str, with_vat: int, rules: list | str | None = None
) -> dict:
	with as_reseller() as customer:
		profile.save_margins(customer, percent, rounding, bool(cint(with_vat)), read_json(rules, list))
		return {"saved": True}


# ---------------------------------------------------------------------------------------------
# What a catalogue holds, and how it looks


@frappe.whitelist(methods=["GET"])
def search_catalogue_products(text: str = "") -> list:
	with as_reseller(looks=True) as customer:
		return preview.search(customer, text)


@frappe.whitelist(methods=["POST"])
def read_catalogue_choice(chosen: dict | str, shown: int = 24) -> dict:
	"""How many products a choice holds, with the first ones at the reseller's prices."""
	with as_reseller(looks=True) as customer:
		return preview.show_choice(customer, read_json(chosen, dict), cint(shown))


@frappe.whitelist(methods=["POST"])
def preview_catalogue(title: str, chosen: dict | str, options: dict | str) -> dict:
	"""The pages, or the first lines of the file, before anything is made."""
	with as_reseller(looks=True) as customer:
		return preview.show_catalogue(customer, title, read_json(chosen, dict), read_json(options, dict))


# ---------------------------------------------------------------------------------------------
# The catalogues


@frappe.whitelist(methods=["POST"])
def make_catalogue(title: str, chosen: dict | str, options: dict | str) -> dict:
	with as_reseller() as customer:
		return {"name": making.ask(customer, title, read_json(chosen, dict), read_json(options, dict))}


@frappe.whitelist(methods=["POST"])
def make_catalogue_again(name: str) -> dict:
	"""The same choice and the same look, at the prices of today: a new catalogue, the old one stays."""
	with as_reseller() as customer:
		return {"name": making.ask_again(customer, name)}


@frappe.whitelist(methods=["GET"])
def get_catalogues() -> list:
	with as_reseller() as customer:
		return [words.describe_catalogue(row) for row in words.list_catalogues(customer)]


@frappe.whitelist(methods=["POST"])
def delete_catalogue(name: str) -> dict:
	"""The file goes, and its link with it."""
	with as_reseller() as customer:
		making.forget(customer, name)
		return {"deleted": True}


# ---------------------------------------------------------------------------------------------
# The link of a catalogue


@frappe.whitelist(methods=["GET"])
def get_catalogue_link(name: str) -> dict:
	with as_reseller() as customer:
		return words.describe_link(share.require_sharable(customer, name))


@frappe.whitelist(methods=["POST"])
def open_catalogue_link(name: str, days: int | None = None, renew: int = 0) -> dict:
	"""Open the link, or change how long it stays open; `renew`: another address, the old one stops."""
	with as_reseller() as customer:
		share.open_link(customer, name, days, bool(cint(renew)))
		return words.describe_link(making.find(customer, name))


@frappe.whitelist(methods=["POST"])
def close_catalogue_link(name: str) -> dict:
	with as_reseller() as customer:
		share.close_link(making.find(customer, name).name)
		return words.describe_link(making.find(customer, name))


@frappe.whitelist(methods=["POST"])
def send_catalogue(name: str, to: str, message: str | None = None) -> dict:
	with as_reseller() as customer:
		share.send(customer, name, to, message)
		return words.describe_link(making.find(customer, name))


# ---------------------------------------------------------------------------------------------
# The feeds


@frappe.whitelist(methods=["POST"])
def make_catalogue_feed(title: str, chosen: dict | str, options: dict | str) -> dict:
	"""The address comes back in this answer, and never again."""
	with as_reseller() as customer:
		name, address = feeds.ask(customer, title, read_json(chosen, dict), read_json(options, dict))
		return {"name": name, "address": address}


@frappe.whitelist(methods=["GET"])
def get_catalogue_feeds() -> list:
	with as_reseller() as customer:
		return [words.describe_feed(row) for row in words.list_feeds(customer)]


@frappe.whitelist(methods=["POST"])
def refresh_catalogue_feed(name: str) -> dict:
	with as_reseller() as customer:
		feeds.refresh(customer, name)
		return words.describe_feed(feeds.find(customer, name))


@frappe.whitelist(methods=["POST"])
def change_catalogue_feed_address(name: str) -> dict:
	"""A new address, told once; whoever reads the old one is refused from now on."""
	with as_reseller() as customer:
		return {"name": name, "address": feeds.give_address(feeds.find(customer, name).name)}


@frappe.whitelist(methods=["POST"])
def delete_catalogue_feed(name: str) -> dict:
	with as_reseller() as customer:
		feeds.forget(customer, name)
		return {"deleted": True}
