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
# The webshop serves again: what the takeover made is not cleaned yet, then it is (way_back.py).
RETURNING, GIVEN_BACK = "returning", "given_back"
# A takeover ended without opening this shop, and the former one has back what it sells by (way_back.leave_it_selling).
STOPPED = "stopped"
# Until the takeover has ended, the webshop serves whatever its products show here.
WAITING = (RUNNING, STOPPED, GIVEN_BACK)
JOB = "commera_takeover"
FAILED = "commera_takeover_failed"
DOMAINS = ("shop", "catalog")


def is_awaited() -> bool:
	"""Whether the webshop's products still wait to be taken over. Asked by every page of the website."""
	# Not at the top: storefront_cache loads guest_gates, which loads this file.
	from commera.storefront_cache import get_epoch_cached

	return bool(get_epoch_cached("takeover_awaited", (), DOMAINS, lambda: int(read_awaited()), ttl=60))


def read_awaited() -> bool:
	from commera.webshop_catalog import migration

	state = get_progress()
	if state == RETURNING:
		return True
	if state == DONE or (state not in WAITING and FIRST_STEP in migration.get_journal()):
		return False
	if not has_products_there():
		return False
	# Without a company no product can be made at all.
	if state in WAITING or not frappe.db.get_single_value(SETTINGS, "company"):
		return True
	return has_a_product_left_behind()


def has_products_there() -> bool:
	from commera.webshop_catalog import preflight

	return preflight.is_webshop_installed() and bool(frappe.db.exists(ITEM, {"published": 1}))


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


def get_progress(for_update: bool = False) -> str | None:
	"""Kept out of the migration's journal: a Website Item saved meanwhile writes its own copy of it back (follow.py)."""
	row = {"parent": "__global", "defkey": PROGRESS}
	return frappe.db.get_value("DefaultValue", row, "defvalue", for_update=for_update)


def get_opening():
	"""When this shop opened after the takeover, if it did: each change of the progress writes a row of its own."""
	return frappe.db.get_value(
		"DefaultValue", {"parent": "__global", "defkey": PROGRESS, "defvalue": DONE}, "creation"
	)


def is_returning() -> bool:
	"""Whether the webshop was given its site back and the cleaning goes on."""
	return get_progress() == RETURNING


def is_between_two_shops() -> bool:
	"""Whether a payment opened here may still end while the webshop serves: since the way back, and until the takeover that
	follows it opens this shop again."""
	return get_progress() in (RETURNING, RUNNING, STOPPED)


def has_the_products(for_update: bool = False) -> bool:
	"""Whether the products are a takeover's or a way back's to bring: one is at work, or the webshop serves until the next one.
	A Website Item saved there then changes nothing here, neither a page nor the journal. `for_update` reads what is saved now,
	and holds the progress until this transaction ends."""
	state = get_progress(for_update)
	return state == RETURNING or (state in WAITING and has_products_there())


def has_moved_since(state: str | None) -> bool:
	"""Whether a takeover or a way back began or ended since the progress was `state`: the journal read then is no longer the
	one to save. Held as in has_the_products."""
	return get_progress(for_update=True) != state


def get_first_day():
	"""When Commera was switched on here: its patches are noted then (dormant.activate), not while it sleeps."""
	filters = {"patch": ["like", "commera.%"]}
	return (
		frappe.db.get_value("Patch Log", filters, "creation", order_by="creation asc") or frappe.utils.now()
	)


def is_serving() -> bool:
	"""Whether the webshop still serves its pages here: the app may be gone while its Website Items stay."""
	return "webshop" in frappe.get_installed_apps() and is_awaited()


def keeps_orders() -> bool:
	"""Whether the webshop serves again a site where this shop took orders: their buyers go on reading them here."""
	from commera.storefront_cache import get_epoch_cached

	if not is_serving():
		return False
	taken = {"custom_order_access_key": ["is", "set"]}
	return is_returning() or bool(
		get_epoch_cached(
			"orders_taken", (), DOMAINS, lambda: int(bool(frappe.db.exists("Sales Order", taken))), ttl=60
		)
	)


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
	from commera.webshop_catalog import missing_products

	stopped = missing_products.read()
	has_failed = stopped or frappe.cache.get_value(FAILED)
	return {
		"products": frappe.db.count(ITEM, {"published": 1}),
		"status": "running" if is_job_enqueued(JOB) else "failed" if has_failed else "waiting",
		"stopped": stopped,
		"old_shop_serves": "webshop" in frappe.get_installed_apps(),
		"sold_offline": get_shops_sold_offline(),
	}


def start() -> None:
	from commera.webshop_catalog import missing_products

	frappe.cache.delete_value(FAILED)
	missing_products.forget()
	frappe.enqueue(
		"commera.webshop_catalog.takeover.take_over",
		queue="long",
		timeout=7200,
		job_id=JOB,
		deduplicate=True,
		enqueue_after_commit=True,
		language=frappe.local.lang,
	)


def take_over(language: str | None = None) -> None:
	"""The job of the home's button. It writes pages, prices and settings its merchant holds no right on one by one: the
	right was asked for the whole of it (api/admin/takeover.py). A job has no language of its own, and its merchant reads why a
	product did not come over."""
	from commera.webshop_catalog import lots, migration, missing_products

	user = frappe.session.user
	frappe.local.lang = language or frappe.local.lang
	frappe.set_user("Administrator")
	try:
		report = migration.run()
		if read_awaited():
			frappe.cache.set_value(FAILED, 1)
		if left_out := report.get("products", {}).get("left_out"):
			frappe.log_error("Products the takeover of the webshop left out", frappe.as_json(left_out))
	except Exception as error:
		frappe.db.rollback()
		frappe.cache.set_value(FAILED, 1)
		frappe.log_error("The takeover of the webshop stopped", frappe.get_traceback())
		if isinstance(error, lots.StoppedShort) or lots.passes(error):
			missing_products.note_busy()
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the log outlives the failed job
		raise
	finally:
		frappe.set_user(user)


def mark_start(journal: dict) -> None:
	"""The settings come first and open the shop: it stays closed until the products are there."""
	state = get_progress()
	if state in (STOPPED, GIVEN_BACK) or (FIRST_STEP not in journal and state != DONE):
		frappe.db.set_global(PROGRESS, RUNNING)


def mark_end() -> bool:
	"""Whether this was the end of a takeover, and not a step played again later. One that put no product online opens
	nothing: the list would be empty."""
	if get_progress() != RUNNING or not frappe.db.exists(PAGE, {"is_published": 1}):
		return False
	frappe.db.set_global(PROGRESS, DONE)
	return True


def mark_undone(journal: dict, was_taken_over: bool = True) -> None:
	"""Undone whole, the shop is the webshop's again. The settings alone are undone to be played again, and a takeover
	stopped before them leaves things as they were."""
	from commera.webshop_catalog import missing_products

	missing_products.forget()
	if FIRST_STEP in journal:
		return
	if was_taken_over and "products" not in journal:
		mark_given_back()
	elif get_progress() != GIVEN_BACK:
		frappe.db.set_global(PROGRESS, None)


def mark_given_back() -> None:
	"""The webshop serves until the next takeover. Left to has_a_product_left_behind, it would step aside the day its last
	older product has a page here or goes offline."""
	from commera.webshop_catalog import missing_products

	missing_products.forget()
	frappe.db.set_global(PROGRESS, GIVEN_BACK)


def change_shop() -> None:
	"""The website's pages carry the cart and the list of one shop or the other, and are kept in Frappe's cache."""
	from frappe.website.utils import clear_website_cache

	from commera.storefront_cache import bump_epochs

	bump_epochs(*DOMAINS)
	clear_website_cache()
	frappe.db.after_commit.add(clear_website_cache)  # until then, a visitor's page is still the other shop's
