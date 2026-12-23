# //// Neoffice — added file (no upstream equivalent)
"""One action on several products of the merchant's list, run in the background with its report: what was done, what
stays aside and why. Each product is written on its own: one that is refused does not stop the others."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, strip_html
from frappe.utils.background_jobs import get_job_status
from rq.job import JobStatus

from commera import google_taxonomy, shop_catalogue
from commera import merchant_feed_rules as feed
from commera.catalog import bulk_prices
from commera.catalog.products import save_product_published, update_product_doc
from commera.catalog.publish import get_product_titles
from commera.catalog.variants import get_category
from commera.webshop_catalog import website_items

STATUS_KEY = "commera:bulk_products:{0}"
ASKED_KEY = "commera:bulk_products_asked:{0}"
RESUMED_KEY = "commera:bulk_products_resumed:{0}"
STATUS_SECONDS = 24 * 60 * 60
JOB_TIMEOUT = 60 * 60
LIVE = (JobStatus.QUEUED, JobStatus.STARTED, JobStatus.DEFERRED, JobStatus.SCHEDULED)
QUEUED, RUNNING, DONE, STOPPED = "queued", "running", "done", "stopped"
SAVEPOINT = "bulk_product"
MAX_GOOGLE_CATEGORY = 140


class Aside(Exception):
	"""A product the action leaves as it is, and the reason the merchant reads."""


# ---- what each action writes: True when the product changed, a text when it changed in part ----


def publish(product: str, values: dict):
	if frappe.db.get_value("Item", product, "disabled"):
		raise Aside(_("It is archived."))
	moved = change_shops(product, values)
	was_online = set(get_online_pages(product))
	result, _went_live = save_product_published(product, 1)
	if not result["updated"]:
		raise Aside(say_blockers(result["skipped"]))
	if result["skipped"]:
		return _("Some variants stay offline. {0}").format(say_blockers(result["skipped"]))
	return moved or set(get_online_pages(product)) != was_online


def unpublish(product: str, values: dict):
	if not get_online_pages(product):
		return False
	save_product_published(product, 0)
	return True


def change_shops(product: str, values: dict) -> bool:
	added, removed = set(values.get("add_shops") or ()), set(values.get("remove_shops") or ())
	if not added and not removed:
		return False
	sold = shop_catalogue.get_sold_in([product])[product]
	return bool(shop_catalogue.write_shops({product: (sold | added) - removed}))


def set_category(product: str, values: dict):
	category = values["category"]
	if frappe.db.get_value("Item", product, "item_group") == category:
		return False
	update_product_doc(product, category=category)
	return True


def set_brand(product: str, values: dict):
	item = frappe.get_doc("Item", product)
	before, brand = cstr(item.brand), cstr(values["brand"])
	if before == brand:
		return False
	item.brand = brand
	item.save()
	website_items.copy_brand(product, before, brand)
	return True


def set_google_category(product: str, values: dict):
	return write_field(product, feed.ITEM_CATEGORY, values["google_category"])


def set_google_shopping(product: str, values: dict):
	return write_field(product, feed.ITEM_EXCLUDED, 0 if values["sent"] else 1)


def write_field(product: str, fieldname: str, value) -> bool:
	item = frappe.get_doc("Item", product)
	if cstr(item.get(fieldname) or "") == cstr(value or ""):
		return False
	item.set(fieldname, value)
	item.save()
	return True


ACTIONS = {
	"publish": publish,
	"unpublish": unpublish,
	"category": set_category,
	"brand": set_brand,
	"price": bulk_prices.write_product_prices,
	"google_category": set_google_category,
	"google_shopping": set_google_shopping,
}


def get_online_pages(product: str) -> list:
	filters = {"item_style": product, "is_published": 1}
	return frappe.get_all("Style Attribute Variant", filters=filters, pluck="name")


def say_blockers(skipped: list) -> str:
	"""The reasons of the options that are not ready, each once."""
	reasons = list(dict.fromkeys(reason for row in skipped for reason in row["blockers"]))
	return " ".join(f"{reason}." for reason in reasons) or _("It has no variant to sell.")


# ---- what is asked, checked once before anything is written ----


def read_values(action: str, values: dict) -> dict:
	if action == "publish":
		known = {row.name for row in shop_catalogue.get_shops()}
		shops = {key: read_names(values.get(key)) for key in ("add_shops", "remove_shops")}
		if (set(shops["add_shops"]) | set(shops["remove_shops"])) - known:
			frappe.throw(_("This shop does not exist."), frappe.DoesNotExistError)
		return shops
	if action == "category":
		return {"category": get_category(cstr(values.get("category")))}
	if action == "brand":
		brand = cstr(values.get("brand")).strip()
		if brand and not frappe.db.exists("Brand", brand):
			frappe.throw(_("Brand {0} does not exist.").format(brand), frappe.DoesNotExistError)
		return {"brand": brand}
	if action == "google_category":
		category = " ".join(strip_html(cstr(values.get("google_category"))).split())
		if len(category) > MAX_GOOGLE_CATEGORY:
			frappe.throw(_("This Google category is too long."))
		# Its list is empty while Google cannot be reached: nothing is refused then.
		if category.isdigit() and (known := google_taxonomy.get_categories()) and category not in known:
			frappe.throw(_("Google has no category with the number {0}.").format(category))
		return {"google_category": category}
	if action == "google_shopping":
		return {"sent": bool(cint(values.get("sent")))}
	return {}


def read_names(names) -> list:
	if not isinstance(names, list | tuple):
		return []
	return list(dict.fromkeys(cstr(name) for name in names if name))


# ---- the job and its report ----


def start(action: str, products: list, values: dict) -> dict:
	"""Queue the action; its report is read with `read_status`."""
	if action not in ACTIONS:
		frappe.throw(_("This action does not exist."))
	if action == "price":
		# The prices previewed are the ones written, and written once: the preview is taken, not read.
		plan = bulk_prices.take_plan(cstr(values.get("preview")))
		products, values = list(plan["products"]), {"plan": plan["products"]}
	else:
		values = read_values(action, values)
	report = {
		"user": frappe.session.user,
		"action": action,
		"status": QUEUED,
		"total": len(products),
		"seen": 0,
		"changed": 0,
		"unchanged": 0,
		"aside": [],
		"notes": [],
	}
	return enqueue(report, products, values)


def resume(job_id: str) -> dict:
	"""Go on with an action whose worker was stopped, with the very values it was asked: a percentage is not applied a
	second time to the prices already changed."""
	report = read_status(job_id)
	if report["status"] != STOPPED:
		return report
	asked = frappe.cache.get_value(ASKED_KEY.format(job_id), use_local_cache=False)
	if not asked:
		frappe.throw(_("This action is no longer known."), frappe.DoesNotExistError)
	resumed = frappe.cache.make_key(RESUMED_KEY.format(job_id))
	# nosemgrep: frappe-cache-breaks-multitenancy  # the key is site-prefixed by make_key; set_value has no nx
	if not frappe.cache.set(name=resumed, value=1, nx=True, ex=STATUS_SECONDS):
		frappe.throw(_("This action was already started again."))
	report = report | {"user": frappe.session.user, "status": QUEUED}
	return enqueue(report, asked["products"][report["seen"] :], asked["values"])


def enqueue(report: dict, products: list, values: dict) -> dict:
	job_id = report["job"] = f"commera-products-{frappe.generate_hash(length=16)}"
	# `seen` counts from the first job: a job that resumes keeps the products it was not given at their place.
	kept = {"products": [None] * report["seen"] + products, "values": values}
	frappe.cache.set_value(ASKED_KEY.format(job_id), kept, expires_in_sec=STATUS_SECONDS)
	save_status(report)
	frappe.enqueue(
		"commera.catalog.bulk_products.run",
		queue="long",
		timeout=JOB_TIMEOUT,
		job_id=job_id,
		enqueue_after_commit=True,
		report=report,
		products=products,
		values=values,
		language=frappe.local.lang,
	)
	return public(report)


def run(report: dict, products: list, values: dict, language: str | None = None) -> dict:
	# A worker speaks the site's language; the reasons are read by the person who asked.
	frappe.local.lang = language or frappe.local.lang
	write = ACTIONS[report["action"]]
	titles = get_product_titles(products)
	report["status"] = RUNNING
	save_status(report)
	for product in products:
		row = {"item": product, "title": titles.get(product) or product}
		outcome, reason = write_one(write, product, values)
		if outcome is None:
			report["aside"].append(row | {"reason": reason})
		elif outcome:
			report["changed"] += 1
			if isinstance(outcome, str):
				report["notes"].append(row | {"reason": outcome})
		else:
			report["unchanged"] += 1
		report["seen"] += 1
		save_status(report)
	report["status"] = DONE
	save_status(report)
	return report


def start_fresh() -> None:
	"""Nothing is pending between two products; a read made for the last one must not date what the next one compares."""
	frappe.db.rollback()


def keep() -> None:
	"""Commit. What waits for the commit may fail (a full queue): the product is written, the rest still runs."""
	kept, step, failed = [], frappe.db.commit, False
	frappe.db.after_commit._functions.appendleft(lambda: kept.append(True))
	while True:
		try:
			step()
			break
		except Exception:
			if not kept:
				raise
			failed, step = True, frappe.db.after_commit.run
			frappe.log_error("Bulk action: after the commit of a product", frappe.get_traceback())
	if failed:
		# nosemgrep: frappe-manual-commit  # job only — the next product must not undo this trace
		frappe.db.commit()


def write_one(write, product: str, values: dict) -> tuple:
	"""(what the write answered, None), or (None, why the product stays as it was)."""
	start_fresh()
	frappe.db.savepoint(SAVEPOINT)
	messages = len(frappe.local.message_log or [])
	try:
		# Two actions at once on a product: the second waits here, before its first read, so it sees what the first wrote.
		frappe.db.get_value("Item", product, "name", for_update=True)
		frappe.has_permission("Item", doc=product, ptype="write", throw=True)
		outcome = write(product, values)
		keep()
		return outcome, None
	except Aside as aside:
		reason = str(aside)
	except frappe.PermissionError:
		reason = _("You may not change this product.")
	except frappe.ValidationError as refusal:
		reason = strip_html(cstr(refusal)).strip() or _("It was refused.")
	except Exception:
		reason = _("Something went wrong with this product.")
		undo()
		frappe.log_error(f"Bulk action on product {product}"[:140], frappe.get_traceback())
		# nosemgrep: frappe-manual-commit  # job only — the next product must not undo this trace
		frappe.db.commit()
		return None, reason
	undo()
	del frappe.local.message_log[messages:]
	return None, reason


def undo() -> None:
	try:
		frappe.db.rollback(save_point=SAVEPOINT)
	except Exception:
		# A deadlock already threw the whole transaction away, the savepoint with it.
		frappe.db.rollback()


def save_status(report: dict) -> None:
	frappe.cache.set_value(STATUS_KEY.format(report["job"]), report, expires_in_sec=STATUS_SECONDS)


def load_status(job_id: str) -> dict | None:
	return frappe.cache.get_value(STATUS_KEY.format(job_id), use_local_cache=False)


def read_status(job_id: str) -> dict:
	report = load_status(job_id)
	if not report or report["user"] != frappe.session.user:
		frappe.throw(_("This action is no longer known."), frappe.DoesNotExistError)
	if report["status"] in (QUEUED, RUNNING) and get_job_status(job_id) not in LIVE:
		# The job may have ended between the two reads; else its worker was stopped on the way.
		report = load_status(job_id) or report
		if report["status"] != DONE:
			report["status"] = STOPPED
	return public(report)


def public(report: dict) -> dict:
	return {key: value for key, value in report.items() if key != "user"}
