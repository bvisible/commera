# //// Neoffice — added file (no upstream equivalent): what the old shop's Google Shopping tab decided, kept by Commera.
"""What the webshop's Google tab decided, kept where the shop lives: the feed's switch, token and second-hand choice in
Commera Settings, the items kept out on the Item, the groups kept out and their category on the Item Group."""

import hmac

import frappe
from frappe.utils import (
	cint,
	create_batch,
	cstr,
	flt,
	get_datetime,
	get_url,
	now_datetime,
	time_diff_in_seconds,
)
from frappe.utils.password import get_decrypted_password, remove_encrypted_password, set_encrypted_password

from commera.utils import IN_CLAUSE_CHUNK_SIZE

SETTINGS = "Commera Settings"
ON = "custom_google_feed_on"
TOKEN = "custom_google_feed_token"
SECOND_HAND = "custom_google_feed_second_hand"
WEIGHT = "custom_google_feed_weight"
LAST_READ = "custom_google_feed_last_read"
# Google reads a feed once a day or less: a visit is written down at most this often.
LAST_READ_EVERY_SECONDS = 10 * 60
# An item kept out is ticked on the Item itself: the webshop's table of items goes with the webshop.
ITEM_EXCLUDED = "custom_exclude_from_google_shopping"
ITEM_CATEGORY = "custom_google_product_category"
# The webshop's own names on the Item Group, so a migrated site keeps what it ticked and wrote there.
EXCLUDED = "exclude_from_google_shopping"
CATEGORY = "google_product_category"
# The units Google reads, and the names Item.weight_uom may give them.
WEIGHT_UNITS = {"kg": "kg", "g": "g", "gram": "g", "kilogram": "kg", "lb": "lb", "oz": "oz"}


def get_settings() -> dict:
	"""The settings of the feed. A shop that never set them has its feed off, and sends second-hand units and weights."""
	values = frappe.db.get_singles_dict(SETTINGS)
	second_hand, weight = values.get(SECOND_HAND), values.get(WEIGHT)
	return {
		"on": bool(cint(values.get(ON))),
		# The field holds only stars: the token itself is read, and written, as a password.
		"token": get_token() if values.get(TOKEN) else "",
		"second_hand": True if second_hand is None else bool(cint(second_hand)),
		"weight": True if weight is None else bool(cint(weight)),
	}


def write_default_choice() -> None:
	"""Write "second-hand units and weights are sent" where nobody chose: an unwritten tick of Commera Settings becomes a no
	the next time any of its fields is saved."""
	values = frappe.db.get_singles_dict(SETTINGS)
	for fieldname in (SECOND_HAND, WEIGHT):
		if values.get(fieldname) is None:
			frappe.db.set_single_value(SETTINGS, fieldname, 1)


def get_token() -> str:
	return cstr(get_decrypted_password(SETTINGS, SETTINGS, TOKEN, raise_exception=False)).strip()


def store_token(token: str):
	"""Keep the token as the form of a password field does: encrypted, and the field itself only stars."""
	if token := cstr(token).strip():
		set_encrypted_password(SETTINGS, SETTINGS, token, TOKEN)
		frappe.db.set_single_value(SETTINGS, TOKEN, "*" * len(token))
	else:
		remove_encrypted_password(SETTINGS, SETTINGS, TOKEN)
		frappe.db.set_single_value(SETTINGS, TOKEN, "")


def change_token() -> str:
	"""A new key: the address Google was given stops answering, and the new one is to be given to it."""
	token = frappe.generate_hash(length=32)
	store_token(token)
	return token


def switch(on: bool):
	"""Turn the feed on or off. Turned on for the first time it gets a key, so its address cannot be guessed; a feed Google
	has read without a key keeps its address."""
	if on and not get_token() and not get_last_read():
		change_token()
	frappe.db.set_single_value(SETTINGS, ON, int(on))


def get_last_read() -> str | None:
	"""When Google last read the feed, or None."""
	return frappe.db.get_singles_dict(SETTINGS).get(LAST_READ) or None


def note_reading(user_agent: str | None):
	"""Google came for the feed (its robots name themselves): the merchant's page says when."""
	if "google" not in cstr(user_agent).lower() or not has_field(SETTINGS, LAST_READ):
		return
	last, now = get_last_read(), now_datetime()
	if last and time_diff_in_seconds(now, get_datetime(last)) < LAST_READ_EVERY_SECONDS:
		return
	frappe.db.set_single_value(SETTINGS, LAST_READ, now, update_modified=False)
	# A page read by GET is rolled back otherwise.
	frappe.local.flags.commit = True


def is_served(token) -> bool:
	"""Whether the feed answers a request that sent `token`: switched on, and with the token it was given."""
	settings = get_settings()
	if not settings["on"]:
		return False
	return not settings["token"] or hmac.compare_digest(cstr(token).encode(), settings["token"].encode())


def is_open() -> bool:
	"""Whether the feed answers anyone who asks at its plain address: llms.txt names it only then."""
	return is_served("")


def sends_second_hand() -> bool:
	return get_settings()["second_hand"]


def sends_weight() -> bool:
	return get_settings()["weight"]


def get_address(language: str | None = None) -> str:
	"""The address to give Google Merchant Center, with the token when the feed asks for one. A language of the website
	profile has its own, under its prefix."""
	address = get_url(f"{'/' + language if language else ''}/feeds/google-merchant.xml")
	token = get_settings()["token"]
	return f"{address}?token={token}" if token else address


def has_field(doctype: str, fieldname: str) -> bool:
	return bool(frappe.db.exists("DocType", doctype)) and frappe.get_meta(doctype).has_field(fieldname)


def get_excluded_items(item_codes) -> set[str]:
	"""The items the merchant ticked "Exclude from Google Shopping"."""
	codes = [code for code in item_codes if code]
	if not codes or not has_field("Item", ITEM_EXCLUDED):
		return set()
	found = set()
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		found.update(frappe.get_all("Item", filters={"name": ("in", chunk), ITEM_EXCLUDED: 1}, pluck="name"))
	return found


def get_excluded_groups() -> set[str]:
	"""The item groups kept out, with every group below them: a tick on the parent covers its subtree."""
	if not has_field("Item Group", EXCLUDED):
		return set()
	groups = set()
	for root in frappe.get_all("Item Group", filters={EXCLUDED: 1}, fields=["lft", "rgt"]):
		groups.update(
			frappe.get_all(
				"Item Group", filters={"lft": (">=", root.lft), "rgt": ("<=", root.rgt)}, pluck="name"
			)
		)
	return groups


def get_category(item_group: str | None) -> str:
	"""The Google product category of the group, or of its nearest ancestor that has one."""
	if not item_group or not has_field("Item Group", CATEGORY):
		return ""
	if not (bounds := frappe.db.get_value("Item Group", item_group, ["lft", "rgt"], as_dict=True)):
		return ""
	rows = frappe.get_all(
		"Item Group",
		filters={"lft": ("<=", bounds.lft), "rgt": (">=", bounds.rgt), CATEGORY: ("is", "set")},
		fields=[CATEGORY],
		order_by="lft desc",
		limit=1,
	)
	return cstr(rows[0][CATEGORY]).strip() if rows else ""


def get_categories(sizes) -> dict[str, str]:
	"""The Google product category of each size, "" for none. `sizes` are `(item code, its model, its group)`: the one
	written on the item goes first, then its model's, then its group's or the nearest ancestor's."""
	sizes = list(sizes)
	own = get_own_categories({code for size in sizes for code in size[:2]})
	groups = {group: get_category(group) for group in {size[2] for size in sizes}}
	return {code: own.get(code) or own.get(model) or groups[group] for code, model, group in sizes}


def get_own_categories(item_codes) -> dict[str, str]:
	"""The Google product categories written on items themselves."""
	codes = [code for code in item_codes if code]
	if not codes or not has_field("Item", ITEM_CATEGORY):
		return {}
	found = {}
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		filters = {"name": ("in", chunk), ITEM_CATEGORY: ("is", "set")}
		for row in frappe.get_all("Item", filters=filters, fields=["name", ITEM_CATEGORY]):
			found[row.name] = cstr(row[ITEM_CATEGORY]).strip()
	return found


def why_left_out(
	code, model, item_group, condition, excluded_items, excluded_groups, second_hand
) -> str | None:
	"""Why the merchant's own choices keep a size out of the feed, None when they do not."""
	if item_group in excluded_groups or {code, model} & excluded_items:
		return "excluded"
	return "second_hand" if condition and not second_hand else None


def format_weight(weight, unit) -> str | None:
	"""`0.5 kg` as Google reads it, or None for no weight or a unit Google does not know."""
	unit = WEIGHT_UNITS.get(cstr(unit).strip().lower())
	return f"{flt(weight, 3):g} {unit}" if flt(weight) > 0 and unit else None


def get_cache_part() -> list:
	"""What a cached build stands on besides the catalogue: a tick on a group or a category changes no product."""
	categories = []
	if has_field("Item Group", CATEGORY):
		categories = frappe.get_all(
			"Item Group", filters={CATEGORY: ("is", "set")}, fields=["name", CATEGORY], as_list=True
		)
	own = []
	if has_field("Item", ITEM_CATEGORY):
		own = frappe.get_all(
			"Item", filters={ITEM_CATEGORY: ("is", "set")}, fields=["name", ITEM_CATEGORY], as_list=True
		)
	return [
		sends_second_hand(),
		sorted(get_excluded_groups()),
		sorted(map(list, categories)),
		sorted(map(list, own)),
		sends_weight(),
	]
