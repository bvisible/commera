# //// Neoffice — added file (no upstream equivalent)
"""What the former shop sells and this one would open without. The base is asked at the end of a takeover, whatever its steps
said: with one missing the shop does not open, the former one goes on selling, and Home says which and why."""

import frappe
from frappe import _
from frappe.utils import cstr

from commera import old_addresses
from commera.webshop_catalog import takeover

# Beside the journal: Redis forgets, and a merchant may come back the next day.
RECORD = "What stopped it"
PAGE, SIZE = "Style Attribute Variant", "Color Size Item"
NAMES_SHOWN = 5


def find(included: list[dict], refused: dict[str, str]) -> list[dict]:
	"""`included` as the run read it: what the merchant took offline since is no longer asked for, and what he put online
	since comes by its own job (follow.py). `refused` is the importer's word on a product, said to the merchant as it is."""
	from commera.webshop_catalog import migration

	still_sold = {group["product"]: group for group in migration.get_included_products()[0]}
	groups = [still_sold[group["product"]] for group in included if group["product"] in still_sold]
	asked = {group["product"]: set(group["item_codes"]) for group in included}
	online = get_pages_by_size(is_published=1)
	lost = get_lost_addresses(groups)
	missing, not_importable = [], None
	for group in groups:
		product = group["product"]
		codes = [code for code in group["item_codes"] if code in asked[product] and code not in online]
		if not codes and product not in lost:
			continue
		if codes and not_importable is None:
			not_importable = get_reasons_of_the_importer()
		reason = refused.get(product) or (
			explain(product, codes, not_importable) if codes else _("Its former address leads nowhere.")
		)
		missing.append({"product": product, "title": group["item_name"] or product, "reason": reason})
	return missing


def get_pages_by_size(**filters) -> dict[str, str]:
	"""{item sold: a page that sells it}."""
	page, size = frappe.qb.DocType(PAGE), frappe.qb.DocType(SIZE)
	query = (
		frappe.qb.from_(size)
		.join(page)
		.on(page.name == size.parent)
		.where(size.parenttype == PAGE)
		.select(size.item_code, page.name)
	)
	for fieldname, value in filters.items():
		query = query.where(page[fieldname] == value)
	return dict(query.run())


def get_lost_addresses(groups: list[dict]) -> set[str]:
	"""The products of which an address the former shop served, before or since the takeover began, leads nowhere here."""
	from commera.webshop_catalog import migration

	products = {row.name: group["product"] for group in groups for row in group["website_rows"]}
	before = migration.get_journal().get("pages", {}).get("website_items", {})
	live = {
		old_addresses.PRODUCT_PREFIX + route
		for route in frappe.get_all(PAGE, {"is_published": 1, "route": ["is", "set"]}, pluck="route")
	}
	recorded = dict(frappe.get_all(old_addresses.DOCTYPE, fields=["source", "target"], as_list=True))

	def is_answered(address: str) -> bool:
		path = old_addresses.normalize(address)
		# The base reads capitals and accents as the visitor's browser may write them: asked for the few not found here.
		if not path or path in live or old_addresses.is_taken(path) or old_addresses.is_reserved(path):
			return True
		target = old_addresses.normalize(recorded.get(path) or old_addresses.get_recorded(path))
		if not target.startswith(old_addresses.PRODUCT_PREFIX):
			return bool(target)
		return target in live or old_addresses.is_taken(target)

	lost = set()
	rows = frappe.get_all("Website Item", {"published": 1, "route": ["is", "set"]}, ["name", "route"])
	for row in rows:
		addresses = {row.route, before.get(row.name, {}).get("route")} - {None, ""}
		if row.name in products and not all(map(is_answered, addresses)):
			lost.add(products[row.name])
	return lost


def get_reasons_of_the_importer() -> dict[str, str]:
	from commera.importers.erpnext_items import get_importable_items

	return {row["item_code"]: row["reason"] for row in get_importable_items()[1]}


def explain(product: str, codes: list[str], not_importable: dict[str, str]) -> str:
	from commera.catalog.publish import get_publish_blockers

	sizes = {"parenttype": PAGE, "item_code": ["in", codes]}
	if pages := frappe.get_all(SIZE, filters=sizes, pluck="parent", distinct=True):
		blockers = [reason for reasons in get_publish_blockers(pages).values() for reason in reasons]
		return " ".join(dict.fromkeys(blockers)) or _("Its page is offline here. Put it online.")
	if frappe.db.exists(PAGE, {"item_style": product}):
		return _("Its page does not sell {0}. Check the attributes of this variant.").format(", ".join(codes))
	return not_importable.get(product) or _("Its page could not be made.")


# What Home says until the next try.


def note(missing: list[dict]) -> None:
	frappe.log_error("Products missing in the new shop, which did not open", frappe.as_json(missing))
	shown = [{"title": row["title"], "reason": row["reason"]} for row in missing[:NAMES_SHOWN]]
	write({"count": len(missing), "products": shown})


def note_busy() -> None:
	"""The server did not get ahead: nothing to correct, and the next try goes on from there."""
	write({"busy": True})


def forget() -> None:
	if read():
		write({})


def read() -> dict:
	from commera.webshop_catalog import migration

	raw = frappe.db.get_value(migration.JOURNAL, RECORD, "journal") if migration.has_journal() else None
	return frappe.parse_json(raw) if raw else {}


def write(said: dict) -> None:
	from commera.webshop_catalog import migration

	if not migration.has_journal():
		return
	if not frappe.db.exists(migration.JOURNAL, RECORD):
		record = frappe.get_doc({"doctype": migration.JOURNAL, "name": RECORD})
		record.insert(ignore_permissions=True, ignore_if_duplicate=True)
	frappe.db.set_value(migration.JOURNAL, RECORD, "journal", frappe.as_json(said))
