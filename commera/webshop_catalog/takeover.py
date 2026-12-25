# //// Neoffice — added file (no upstream equivalent)
"""A site whose webshop has products online opens this shop once they have been taken over (migration.py): until then it
would show an empty list. The webshop goes on selling (old_shop_pages.py) and the merchant's home offers the takeover."""

import frappe
from frappe.query_builder.functions import IfNull
from frappe.utils.background_jobs import is_job_enqueued
from pypika.terms import Case, ExistsCriterion

SETTINGS = "Commera Settings"
ITEM = "Website Item"
PAGE = "Style Attribute Variant"
# The first step in the migration's journal: a shop taken over before this file existed has no other proof.
FIRST_STEP = "settings"
PROGRESS, RUNNING, DONE = "commera_takeover_progress", "running", "done"
JOB = "commera_takeover"
FAILED = "commera_takeover_failed"
DOMAINS = ("shop", "catalog")


def is_awaited() -> bool:
	"""Whether the webshop's products still wait to be taken over. Asked by every page of the website."""
	# Not at the top: storefront_cache loads guest_gates, which loads this file.
	from commera.storefront_cache import get_epoch_cached

	return bool(get_epoch_cached("takeover_awaited", (), DOMAINS, lambda: int(read_awaited()), ttl=60))


def read_awaited() -> bool:
	from commera.webshop_catalog import migration, preflight

	state = get_progress()
	if state == DONE or (state != RUNNING and FIRST_STEP in migration.get_journal()):
		return False
	if not preflight.is_webshop_installed() or not frappe.db.exists(ITEM, {"published": 1}):
		return False
	# Without a company no product can be made at all.
	if state == RUNNING or not frappe.db.get_single_value(SETTINGS, "company"):
		return True
	return has_a_product_left_behind()


def has_a_product_left_behind() -> bool:
	"""Whether the webshop sells a product this shop shows no page of. One put online here is younger than Commera, and a
	shop filled product by product (follow.py) has them all."""
	item, website_item = frappe.qb.DocType("Item"), frappe.qb.DocType(ITEM)
	page = frappe.qb.DocType(PAGE)
	template = Case().when(IfNull(item.variant_of, "") != "", item.variant_of).else_(item.name)
	shown = (
		frappe.qb.from_(page)
		.where((page.item_style == template) & (page.is_published == 1))
		.select(page.name)
	)
	return bool(
		frappe.qb.from_(website_item)
		.join(item)
		.on(item.name == website_item.item_code)
		.where((website_item.published == 1) & (website_item.creation < get_first_day()))
		.where(ExistsCriterion(shown).negate())
		.select(website_item.name)
		.limit(1)
		.run()
	)


def get_progress() -> str | None:
	"""Kept out of the migration's journal: a Website Item saved meanwhile writes its own copy of it back (follow.py)."""
	return frappe.db.get_value("DefaultValue", {"parent": "__global", "defkey": PROGRESS}, "defvalue")


def get_first_day():
	"""When Commera was switched on here: its patches are noted then (dormant.activate), not while it sleeps."""
	filters = {"patch": ["like", "commera.%"]}
	return (
		frappe.db.get_value("Patch Log", filters, "creation", order_by="creation asc") or frappe.utils.now()
	)


def is_serving() -> bool:
	"""Whether the webshop still serves its pages here: the app may be gone while its Website Items stay."""
	return "webshop" in frappe.get_installed_apps() and is_awaited()


def keeps(path: str) -> bool:
	"""Whether an address the closed shop would take stays as it was. `path` is what Frappe made of it: "/" is the page the
	site chose for its home, no page of this shop. The sitemaps list the webshop's products."""
	from commera.neo_storefront_access import is_shop_page

	return is_serving() and (path.startswith("sitemap") or not is_shop_page("/" + path))


def get_state() -> dict | None:
	"""What the merchant's home says of it; None once the shop has been taken over, or where there is nothing to take."""
	if not read_awaited():
		return None
	from commera.closure import get_shops_sold_offline  # it reads this file

	status = "running" if is_job_enqueued(JOB) else "failed" if frappe.cache.get_value(FAILED) else "waiting"
	return {
		"products": frappe.db.count(ITEM, {"published": 1}),
		"status": status,
		"old_shop_serves": "webshop" in frappe.get_installed_apps(),
		"sold_offline": get_shops_sold_offline(),
	}


def start() -> None:
	frappe.cache.delete_value(FAILED)
	frappe.enqueue(
		"commera.webshop_catalog.takeover.take_over",
		queue="long",
		timeout=7200,
		job_id=JOB,
		deduplicate=True,
		enqueue_after_commit=True,
	)


def take_over() -> None:
	"""The job of the home's button. It writes pages, prices and settings its merchant holds no right on one by one: the
	right was asked for the whole of it (api/admin/takeover.py)."""
	from commera.webshop_catalog import migration

	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		report = migration.run()
		if read_awaited():
			frappe.cache.set_value(FAILED, 1)
		if left_out := report.get("products", {}).get("left_out"):
			frappe.log_error("Products the takeover of the webshop left out", frappe.as_json(left_out))
	except Exception:
		frappe.db.rollback()
		frappe.cache.set_value(FAILED, 1)
		frappe.log_error("The takeover of the webshop stopped", frappe.get_traceback())
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the log outlives the failed job
		raise
	finally:
		frappe.set_user(user)


def mark_start(journal: dict) -> None:
	"""The settings come first and open the shop: it stays closed until the products are there."""
	if FIRST_STEP not in journal and get_progress() != DONE:
		frappe.db.set_global(PROGRESS, RUNNING)


def mark_end() -> bool:
	"""Whether this was the end of a takeover, and not a step played again later. One that put no product online opens
	nothing: the list would be empty."""
	if get_progress() != RUNNING or not frappe.db.exists(PAGE, {"is_published": 1}):
		return False
	frappe.db.set_global(PROGRESS, DONE)
	return True


def mark_undone(journal: dict) -> None:
	if FIRST_STEP not in journal:
		frappe.db.set_global(PROGRESS, None)


def change_shop() -> None:
	"""The website's pages carry the cart and the list of one shop or the other, and are kept in Frappe's cache."""
	from frappe.website.utils import clear_website_cache

	from commera.storefront_cache import bump_epochs

	bump_epochs(*DOMAINS)
	clear_website_cache()


def get_waiting_payments() -> list[str]:
	"""The former shop's ways to pay that the merchant has still to complete."""
	from commera.webshop_catalog.payment_methods import get_waiting

	return get_waiting()
