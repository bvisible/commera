# //// Neoffice — added file (no upstream equivalent)
"""What the former shop sold at. The welcome (onboarding.py) comes before the takeover (migration.py): it made an empty list
to sell at, which the takeover left there, and the rules and prices of the tills reached no visitor."""

import frappe
from frappe.utils.data import flt

from commera.commera_loyalty.card_price import show_new_amounts
from commera.platform.store_config import clear_selling_currencies_cache
from commera.search.build import enqueue_full_rebuild
from commera.search.price_seq import bump_price_seq_after_commit
from commera.storefront.cache import bump_prices_and_shop

SETTINGS = "Commera Settings"
SALE, REGULAR = "sale_price_list", "default_price_list"
# In the journal of the takeover: the lists were looked at, what the merchant set since is his.
LOOKED_AT = "former_lists_looked_at"
# And its terms of sale: until 28.12.2026 the takeover did not read them, and held the setting to be the merchant's.
TERMS, TERMS_LOOKED_AT = "custom_checkout_terms", "former_terms_looked_at"


def is_there() -> bool:
	"""Whether this shop takes, or took, the place of another."""
	# Not at the top: migration.py reads this file, and so does the welcome it loads.
	from commera.webshop_catalog import migration, takeover

	return takeover.read_awaited() or takeover.FIRST_STEP in migration.get_journal()


def get_lists(currency: str | None) -> dict | None:
	"""The list it sold at and the one it struck through, or the first alone; None when this shop cannot sell at it."""
	from commera.webshop_catalog.migration import get_webshop_settings

	webshop = get_webshop_settings()
	sold_at, struck = (
		name if name and is_usable(name, currency) else None
		for name in (webshop.get("price_list"), webshop.get("compare_at_price_list"))
	)
	return {SALE: sold_at, REGULAR: struck or sold_at} if sold_at else None


def is_usable(price_list: str, currency: str | None) -> bool:
	filters = {"name": price_list, "selling": 1, "enabled": 1, "currency": currency}
	return bool(frappe.db.exists("Price List", filters))


def is_empty(price_list: str) -> bool:
	"""Whether nobody used it: no rule names it, and it has no price but the one the shop gave its gift card by itself, until
	28.12.2026."""
	prices = {"price_list": price_list, "item_code": ["!=", get_gift_card() or ""]}
	return not (
		frappe.db.exists("Item Price", prices)
		or frappe.db.exists("Pricing Rule", {"for_price_list": price_list})
	)


def get_gift_card() -> str | None:
	return frappe.db.get_single_value("Commera Gift Card Settings", "gift_card_item")


def get_card_to_sell() -> str | None:
	"""The gift card of this shop, or the one its takeover brings."""
	if card := get_gift_card():
		return card
	if not frappe.db.exists("DocType", "Website Item"):
		return None
	if not frappe.get_meta("Website Item").has_field("is_gift_card"):
		return None
	return frappe.db.get_value("Website Item", {"is_gift_card": 1, "published": 1}, "item_code")


def give_back_card_prices(journal: dict) -> tuple[int, set[str]]:
	"""Until 28.12.2026 the shop priced its gift card in the list of the tills, which asked the amount no more: a price still as
	it was written goes back to what it was, one changed since is the merchant's. Returns how many rows are removed, and the items."""
	removed, items = [], set()
	for name, noted in journal.pop("gift_card_prices", {}).items():
		price = frappe.db.get_value("Item Price", name, ["item_code", "price_list_rate"], as_dict=True)
		if not price or flt(price.price_list_rate) != flt(noted["written"]):
			continue
		items.add(price.item_code)
		if noted["old"] is None:
			removed.append(name)
		else:
			put_price_back(name, noted["old"])
	# The first takeovers noted the row they made, not its rate: saved again since, it is the merchant's.
	made = journal.get("settings_rows", {}).pop("gift_card_price", [])
	fields = ["name", "item_code", "creation", "modified"]
	for row in frappe.get_all("Item Price", {"name": ["in", made]}, fields):
		if row.creation == row.modified:
			items.add(row.item_code)
			removed.append(row.name)
	for name in removed:
		frappe.delete_doc("Item Price", name, force=True, ignore_permissions=True)
	if items:
		show_new_amounts(items)
	return len(removed), items


def put_price_back(name: str, rate: float):
	"""Saved as a document, for the ERP keeps the price of the article elsewhere too (its base price). The rest of the row stays
	as it is: a list switched off since, which ERPNext refuses on a price, stops neither an update nor a way back."""
	price = frappe.get_doc("Item Price", name)
	price.price_list_rate = rate
	price.flags.ignore_validate = price.flags.ignore_links = price.flags.ignore_mandatory = True
	price.save(ignore_permissions=True)


def take_lists(saved: dict, currency: str, picked: str | None) -> str | None:
	"""The welcome asks what the shop sells at: the former shop's lists when the merchant leaves its own there, else the one he
	picks, with a new list beside it as in a new shop. Written in `saved`; returns what is left of the pick."""
	former = get_lists(currency)
	if not former:
		return picked
	sells_at = saved.get(SALE)
	if sells_at != former[SALE]:
		if not is_there() or (sells_at and not is_empty(sells_at)):
			return picked
		sells_at = None  # he may have changed the name of his shop since the welcome made it
	is_chosen = sells_at and saved.get(REGULAR)
	if (picked or (not is_chosen and saved.get(REGULAR)) or former[SALE]) != former[SALE]:
		saved[SALE] = None
		return picked
	if not is_chosen:
		saved.update(former)
	return None


def get_list_sold_at(settings) -> str | None:
	"""What the welcome shows as the merchant's list when he comes back to it: the one he left there, not the struck one."""
	return settings.get(SALE) if settings.get(SALE) == read_list_sold_at() else None


def read_list_sold_at() -> str | None:
	from commera.webshop_catalog.migration import get_webshop_settings

	return get_webshop_settings().get("price_list")


def get_lists_kept_apart(store_name: str | None, sale_price_list: str | None) -> list[str]:
	"""The lists the welcome does not offer: the one it makes, never the former shop's own."""
	return sorted({sale_price_list, store_name and f"{store_name} Sale"} - {None, "", read_list_sold_at()})


def take_back_lists(journal: dict) -> dict:
	"""The former lists in place of the empty one the welcome made, looked at once: what the merchant sets after is his.
	Returns {setting: list}."""
	if journal.get(LOOKED_AT):
		return {}
	before = journal.setdefault("settings", {})
	settings = frappe.db.get_singles_dict(SETTINGS)
	# In `before`, the takeover filled it itself: the list there now was set since.
	changed = {} if SALE in before else find_lists_to_take_back(settings)
	for field, name in changed.items():
		before.setdefault(field, settings.get(field))
		frappe.db.set_single_value(SETTINGS, field, name)
	if changed:
		forget_the_prices()
	journal[LOOKED_AT] = 1  # last: the journal is saved even when this fails, and the next run looks again
	return changed


def find_lists_to_take_back(settings: dict) -> dict:
	"""{setting: list} for a shop that sells at the list the welcome made, left empty, beside the one the former sold at."""
	made, store_name = settings.get(SALE), settings.get("store_name")
	if not store_name or made != f"{store_name} Sale" or not is_empty(made):
		return {}
	former = get_lists(frappe.db.get_value("Company", settings.get("company"), "default_currency"))
	if not former or settings.get(REGULAR) != former[SALE] or made == former[SALE]:
		return {}
	return {field: name for field, name in former.items() if settings.get(field) != name}


def take_back_terms(journal: dict) -> dict:
	"""The former terms of sale where an earlier takeover left none, looked at once: one the merchant empties after stays so.
	Returns {setting: terms}."""
	from commera.webshop_catalog.migration import get_webshop_settings

	if journal.get(TERMS_LOOKED_AT):
		return {}
	before = journal.setdefault("settings", {})
	former = get_webshop_settings().get("checkout_cgv")
	changed = {}
	if former and TERMS not in before and not frappe.db.get_single_value(SETTINGS, TERMS):
		before[TERMS] = None
		frappe.db.set_single_value(SETTINGS, TERMS, former)
		changed = {TERMS: former}
	journal[TERMS_LOOKED_AT] = 1
	return changed


def forget_the_prices():
	"""What a save of the settings does when a list changes (commera_settings.py)."""
	frappe.clear_document_cache(SETTINGS, SETTINGS)
	clear_selling_currencies_cache()
	bump_prices_and_shop()
	bump_price_seq_after_commit()
	enqueue_full_rebuild(deduplicate=True)
