# //// Neoffice — added file (no upstream equivalent)
"""The shop follows the Website Item, behind `commera_website_item_sync`.

The Website Item is where a merchant says a product is online and edits what the shop shows. Commera keeps its
own pages as a working copy that nobody edits: a Website Item that is published, changed or taken off queues a
rebuild of its product, which makes the pages, publishes them or withdraws them. The migration tool's steps do
the work, for the one product; what they make is noted in the same journal, so a rollback still removes it."""

import frappe
from frappe import _

from commera.commera_ecommerce.doctype.bulk_publish_variants.bulk_publish_variants import publish_variants
from commera.webshop_catalog import migration, preflight
from commera.webshop_catalog.keys import is_on

FOLLOW_STEPS = ("products", "categories", "pages", "publication", "redirects")


def get_product_code(item_code: str) -> str:
	"""The product a Website Item belongs to: the template of a variant, else the item itself."""
	return frappe.db.get_value("Item", item_code, "variant_of") or item_code


def on_website_item_change(doc, method=None):
	if not is_on("website_item_sync") or not doc.item_code:
		return
	product = get_product_code(doc.item_code)
	frappe.enqueue(
		"commera.webshop_catalog.follow.sync_product",
		product=product,
		queue="long",
		timeout=1500,
		job_id=f"commera_follow_{product}",
		deduplicate=True,
		enqueue_after_commit=True,
	)


def sync_product(product: str) -> dict:
	"""Make the product's pages as its Website Items say: sold when published and sellable, else withdrawn."""
	if not is_on("website_item_sync") or not preflight.is_webshop_installed():
		return {}
	included, _left_out = migration.get_included_products([product])
	if not included:
		return {"withdrawn": withdraw(product)}
	frappe.flags[migration.FOLLOW_FLAG] = True
	try:
		report = migration.run_steps(FOLLOW_STEPS, [product])
	finally:
		frappe.flags[migration.FOLLOW_FLAG] = False
	return report


def get_website_item(product: str) -> str | None:
	"""The published Website Item the product follows (its own, else its first variant's), for the seller's screen."""
	if not is_on("website_item_sync") or not frappe.db.exists("DocType", "Website Item"):
		return None
	for codes in ([product], frappe.get_all("Item", filters={"variant_of": product}, pluck="name")):
		if name := frappe.db.get_value(
			"Website Item", {"item_code": ["in", codes], "published": 1}, "name", order_by="name asc"
		):
			return name
	return None


def withdraw(product: str) -> int:
	"""The pages this tool made leave the shop; they stay, for the day the product comes back."""
	made = migration.get_journal().get("products", {}).get("created", {}).get(migration.PAGE, [])
	live = (
		frappe.get_all(
			migration.PAGE,
			filters={"item_style": product, "is_published": 1, "name": ["in", made]},
			pluck="name",
		)
		if made
		else []
	)
	if live:
		publish_variants(0, names=live)
	return len(live)
