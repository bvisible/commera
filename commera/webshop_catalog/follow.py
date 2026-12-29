# //// Neoffice — added file (no upstream equivalent)
"""The shop follows the Website Item: one published, changed or taken off queues a rebuild of its product.
The migration tool's steps do the work and note it in the same journal, so a rollback still removes it."""

from functools import partial

import frappe
from frappe import _
from frappe.utils import cstr

from commera.commera_ecommerce.doctype.bulk_publish_variants.bulk_publish_variants import publish_variants
from commera.storefront_cache import bump_catalog
from commera.webshop_catalog import (
	migration,
	preflight,
	shop_listing,
	shop_sheet,
	takeover,
	website_items,
)

FOLLOW_STEPS = ("products", "categories", "pages", "publication", "redirects")
CHANGED_AGAIN = "commera_follow_changed_again"
MOST_RUNS = 20
# The products saved while a takeover has them: it reads them at its start, and those saved after that come at its end.
LEFT_TO_THE_TAKEOVER = "commera_follow_left_to_the_takeover"


def get_product_code(item_code: str) -> str:
	"""The product a Website Item belongs to: the template of a variant, else the item itself."""
	return frappe.db.get_value("Item", item_code, "variant_of") or item_code


def on_website_item_change(doc, method=None):
	if not doc.item_code:
		return
	if takeover.has_the_products():
		# The former shop sells by it, whatever this one would refuse of it.
		frappe.db.after_commit.add(partial(leave_to_the_takeover, get_product_code(doc.item_code)))
		return
	# Ticked or unticked in the ERP: the pages follow at once, so the person saving sees why one stays offline.
	if method == "on_update":
		website_items.apply_publication(doc)
		website_items.move_page(doc)
		shop_listing.sync_products([get_product_code(doc.item_code)])  # //// Neoffice — several shops
	elif method == "on_trash":
		take_down(doc)
	product = get_product_code(doc.item_code)
	# The pages read their texts, films, tabs and choices there: the cached ones go now, the search follows with the job.
	bump_catalog()
	# Not `enqueue_after_commit`: it asks before the commit whether the job is queued, one that ends meanwhile lost the save.
	frappe.db.after_commit.add(partial(queue_follow, product))


def take_down(doc):
	"""A Website Item deleted takes its pages off as one unticked does, now: the job may wait behind long ones."""
	# Two items merged delete one too (merged_products.py), and an app uninstalled deletes them all: nothing leaves the shop.
	if frappe.flags.commera_merging_website_items or not website_items.has_website_items():
		return
	unticked = frappe._dict(item_code=doc.item_code, published=0, get_doc_before_save=lambda: doc)
	website_items.apply_publication(unticked)
	product = get_product_code(doc.item_code)
	if doc.item_code != product:
		# A size unticked is refused by its Website Item: with none left to say so, it leaves the pages.
		migration.drop_size(product, doc.item_code)


def queue_follow(product: str):
	# A save made while the job runs is not queued (deduplicate): the job looks for this mark before it ends.
	frappe.cache.hset(CHANGED_AGAIN, product, 1)
	frappe.enqueue(
		"commera.webshop_catalog.follow.follow_website_item",
		product=product,
		queue="long",
		timeout=1500,
		job_id=f"commera_follow_{product}",
		deduplicate=True,
	)


def leave_to_the_takeover(product: str) -> None:
	frappe.cache.hset(LEFT_TO_THE_TAKEOVER, product, 1)


def forget_what_was_left() -> None:
	"""A takeover starts, and reads the products after this. One followed at that moment is left to it again."""
	frappe.cache.delete_value(LEFT_TO_THE_TAKEOVER)


def follow_what_was_left() -> None:
	"""Once this shop is open; hourly, those that could not be followed then."""
	left = [cstr(product) for product in frappe.cache.hkeys(LEFT_TO_THE_TAKEOVER)]
	if not left or takeover.has_the_products():
		return
	for product in left:
		try:
			follow_website_item(product)
			if not takeover.has_the_products():
				frappe.cache.hdel(LEFT_TO_THE_TAKEOVER, product)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(
				f"{product}, saved during the takeover, could not be followed", frappe.get_traceback()
			)
			frappe.db.commit()  # nosemgrep: frappe-manual-commit  # what the others did, and the log


def on_sold_change(website_item: str):
	"""A used unit sold, or back: its product follows (the webshop writes the flag without saving)."""
	item_code = frappe.db.get_value("Website Item", website_item, "item_code")
	on_website_item_change(frappe._dict(item_code=item_code))


def follow_website_item(product: str) -> dict:
	"""The job of a saved Website Item. It runs as who saved it, whose right was asked for the Website Item: a stock
	manager holds none on the pages of the shop, and the product never got its own."""
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		for _run in range(MOST_RUNS):
			frappe.cache.hdel(CHANGED_AGAIN, product)
			frappe.db.commit()  # nosemgrep: frappe-manual-commit  # to read all that was saved before the mark went
			report = sync_product(product)
			shop_sheet.refresh(product)
			if not frappe.cache.hexists(CHANGED_AGAIN, product):
				break
		return report
	except (frappe.QueryDeadlockError, frappe.QueryTimeoutError) as error:
		# Another write held the same rows: Frappe 15 drops a job stopped by the base, and runs this error alone again.
		raise frappe.RetryBackgroundJobError from error
	finally:
		# Run in place (a migrate, a test), the rest of the request keeps its own user.
		frappe.set_user(user)


def sync_product(product: str) -> dict:
	"""Make the product's pages as its Website Items say: sold when published and sellable, else withdrawn."""
	# //// Neoffice — a removed webshop leaves its tables: they write nothing any more. The test is the type's, not the
	# app's name: once Commera owns the Website Item, the follow goes on without the webshop (R14, step 1).
	if not preflight.is_webshop_installed():
		return {}
	if takeover.has_the_products():
		leave_to_the_takeover(product)
		return {}
	included, _left_out = migration.get_included_products([product])
	if not included:
		if is_sold(product):
			return {"sold": product}
		return {"withdrawn": withdraw(product)}
	frappe.flags[migration.FOLLOW_FLAG] = True
	try:
		report = migration.run_steps(FOLLOW_STEPS, [product])
	finally:
		frappe.flags[migration.FOLLOW_FLAG] = False
	# Nothing of it was kept: a takeover or a way back began or ended meanwhile.
	return sync_product(product) if report is None else report


def is_sold(product: str) -> bool:
	"""A used unit the webshop marked sold: its page stays, says so and leads to the new one (sold_units.py)."""
	if not frappe.get_meta("Website Item").has_field("sold"):
		return False
	family = [product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name")]
	marks = frappe.get_all(
		"Website Item",
		filters={"item_code": ["in", family], "published": 1},
		pluck="sold",
		limit_page_length=0,
	)
	return bool(marks) and all(marks)


def get_website_item(product: str) -> str | None:
	"""The published Website Item the product's content comes from, for the seller's screen: its own, else the first
	variant's; when its own says nothing, the first that says something (migration.fill_from_variants)."""
	if not frappe.db.exists("DocType", "Website Item"):
		return None
	names = []
	for codes in ([product], frappe.get_all("Item", filters={"variant_of": product}, pluck="name")):
		if codes:
			names += frappe.get_all(
				"Website Item",
				filters={"item_code": ["in", codes], "published": 1},
				pluck="name",
				order_by="name asc",
			)
	said = website_items.get_with_own_content(names)
	return next(iter(said or names), None)


def withdraw(product: str) -> int:
	"""The pages this tool made leave the shop; they stay, for the day the product comes back."""
	if takeover.has_the_products(for_update=True):
		return 0
	journal = migration.get_journal(for_update=True)
	made = journal.get("products", {}).get("created", {}).get(migration.PAGE, [])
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
		# Not the merchant's choice: once the product can be sold again, a run of the whole shop puts it back.
		journal["publication"] = [page for page in journal.get("publication", []) if page not in live]
		migration.save_journal(journal)
	return len(live)
