# //// Neoffice — added file (no upstream equivalent). A catalogue asked for, made by a job, kept thirty days.
"""The job runs as the person who asked, in the shop they asked it in, at the prices of the day. The count of a day is not
lowered by deleting one, and a reason to stop is kept as a code: whoever reads it reads their own language."""

import base64
import re
import unicodedata

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, get_datetime, now_datetime

from commera import shop
from commera.commera_b2b.partner_api import counter
from commera.commera_b2b.partner_api.catalogue import in_shop
from commera.commera_b2b.reseller_catalogues import (
	CATALOGUE,
	access,
	book,
	choice,
	files,
	languages,
	lines,
	profile,
	store,
)
from commera.commera_b2b.reseller_catalogues.pricing import Pricing
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.sdk.format import number

PDF, EXCEL, CSV, SHOPIFY = "PDF", "Excel", "CSV", "Shopify"
EXTENSIONS = {PDF: "pdf", EXCEL: "xlsx", CSV: "csv", SHOPIFY: "csv"}
# What the price of a file may be. A PDF is for the reseller's own customers: it never holds what the reseller pays.
PRICES = {
	PDF: (lines.SELLING, lines.NO_PRICE),
	EXCEL: lines.PRICES,
	CSV: lines.PRICES,
	SHOPIFY: (lines.SELLING, lines.BOTH),
}
WAITING, WORKING, READY, STOPPED = "Waiting", "Working", "Ready", "Stopped"
MAX_TITLE = 80
KEEP_DAYS = 30
DAILY_LIMIT = 10
JOB_SECONDS = 1500
STALLED_MINUTES = 40  # past that its worker is gone: it holds nobody back
OPTIONS = {
	"layout": book.LAYOUTS,
	"cover": book.COVERS,
	"pictures": tuple(book.QUALITIES),
}
DEFAULTS = {"layout": "grid", "cover": "full", "pictures": "standard"}


def clean_title(title, limit: int = MAX_TITLE) -> str:
	title = " ".join(str(title or "").split())
	if not title:
		raise Refused("no_title")
	if len(title) > limit:
		raise Refused("title_too_long", limit)
	if any(sign in title for sign in "<>") or not title.isprintable():
		raise Refused("title_not_plain")
	return title


def clean_options(values: dict) -> frappe._dict:
	"""The form's choices, each from its list: {format, prices, layout, cover, pictures, order_form, language}."""
	kind = values.get("format") or PDF
	if kind not in EXTENSIONS:
		raise Refused("bad_option")
	prices = values.get("prices") or lines.SELLING
	if prices not in PRICES[kind]:
		raise Refused("bad_option")
	options = frappe._dict(format=kind, prices=prices, order_form=int(bool(values.get("order_form"))))
	for name, allowed in OPTIONS.items():
		options[name] = values.get(name) or DEFAULTS[name]
		if options[name] not in allowed:
			raise Refused("bad_option")
	options.language = languages.clean(values.get("language"))
	return options


def check_ready(kept, options: dict) -> None:
	"""What must have been saved before this one is made."""
	if options["format"] == PDF and not kept.brand_saved:
		raise Refused("no_brand")
	if options["prices"] in (lines.SELLING, lines.BOTH) and not kept.margins_saved:
		raise Refused("no_margins")


def ask(customer: str, title, chosen, values: dict) -> str:
	"""Write what is asked for and queue its making. Returns its name."""
	title, options, chosen = clean_title(title), clean_options(values), choice.clean(chosen)
	check_ready(profile.read(customer), options)
	pages = choice.read(chosen)
	if options.format == PDF:
		if book.count_pages(pages, options, lines.count_lines(pages)) > book.MAX_PAGES:
			raise Refused("too_many_pages", book.MAX_PAGES)
	else:
		lines.refuse_too_many(pages)
	frappe.db.get_value("Customer", customer, "name", for_update=True)  # two clicks ask for one
	if is_busy(customer):
		raise Refused("busy")
	if counter.hit("catalogues-made", customer, 86400)[0] > DAILY_LIMIT:
		raise Refused("daily_limit", DAILY_LIMIT)
	doc = frappe.new_doc(
		CATALOGUE,
		customer=customer,
		shop=shop.get_shop(),
		title=title,
		status=WAITING,
		products=len(pages),
		choices=choice.to_rows(chosen),
		**options,
	)
	doc.insert(ignore_permissions=True)
	frappe.enqueue(
		"commera.commera_b2b.reseller_catalogues.making.make",
		queue="long",
		timeout=JOB_SECONDS,
		enqueue_after_commit=True,
		catalogue=doc.name,
	)
	return doc.name


def ask_again(customer: str, name) -> str:
	"""The same choice and the same look, at the prices of today. A language the shop dropped gives way to its own."""
	row = find(customer, name)
	offered = [language["code"] for language in languages.get_offer()]
	return ask(
		customer,
		row.title,
		choice.from_doc(CATALOGUE, row.name),
		{**row, "language": row.language if row.language in offered else None},
	)


def is_stalled(row) -> bool:
	"""Its worker was lost: nothing will finish it."""
	since = add_to_date(now_datetime(), minutes=-STALLED_MINUTES)
	return row.status in (WAITING, WORKING) and get_datetime(row.creation) < since


def is_busy(customer: str) -> bool:
	since = add_to_date(now_datetime(), minutes=-STALLED_MINUTES)
	filters = {"customer": customer, "status": ["in", [WAITING, WORKING]], "creation": [">", since]}
	return bool(frappe.db.get_value(CATALOGUE, filters, "name", for_update=True))


# ---------------------------------------------------------------------------------------------
# The job


def write(name: str, **values) -> None:
	"""Seen by the page as they come, hence the commit."""
	frappe.db.set_value(CATALOGUE, name, values, update_modified=False)
	frappe.db.commit()  # nosemgrep


def get_reporter(name: str):
	"""report(stage, first, last)(done, total): the bar moves when its figure does, not at each product."""
	shown = {"progress": 0}

	def report(stage: str, first: int, last: int):
		def move(done, total):
			progress = int(first + (last - first) * (done / total if total else 1))
			if progress > shown["progress"]:
				shown["progress"] = progress
				write(name, stage=stage, progress=progress)

		return move

	return report


def make(catalogue: str) -> None:
	"""The job of one catalogue. Nothing for one that no longer waits for it."""
	if frappe.db.get_value(CATALOGUE, catalogue, "status", for_update=True) != WAITING:
		return
	write(catalogue, status=WORKING, stage="prices", progress=1, started_on=now_datetime(), reason="")
	row = frappe.get_doc(CATALOGUE, catalogue)
	try:
		access.require_shop(row.shop)
		with in_shop(row.shop):
			if not access.is_open(row.customer):
				raise Refused("closed")
			with languages.speaking(row.language):
				content, facts = make_file(row, get_reporter(catalogue))
		if not frappe.db.exists(CATALOGUE, catalogue):
			return  # deleted while it was being made
		store.write("book", catalogue, EXTENSIONS[row.format], content)
		write(
			catalogue,
			status=READY,
			stage="",
			progress=100,
			finished_on=now_datetime(),
			file_size=len(content),
			**facts,
		)
	except Refused as refusal:
		frappe.db.rollback()
		write(catalogue, status=STOPPED, stage="", reason=refusal.code, reason_number=refusal.number or 0)
	except Exception:
		frappe.db.rollback()
		frappe.log_error("Reseller catalogue failed", frappe.get_traceback())
		write(catalogue, status=STOPPED, stage="", reason="failed")


def make_file(row, report) -> tuple[bytes, dict]:
	"""(the file, what the list says of it)."""
	kept = profile.read(row.customer)
	pages = choice.read(choice.from_doc(CATALOGUE, row.name))
	if row.format != PDF:
		lines.refuse_too_many(pages)
	pricing = Pricing(row.customer, kept, row.shop)
	products = lines.read_products(
		pages,
		pricing,
		row.prices,
		report("prices", 2, 35 if row.format == PDF else 90),
		stock=row.format != PDF,
	)
	if not products:
		raise Refused("empty")
	facts = {"products": len(products), "line_count": sum(len(product["items"]) for product in products)}
	if row.format == PDF:
		options = {name: row.get(name) for name in ("prices", "order_form", *OPTIONS)}
		made = book.make(kept, row.title, products, options, pricing, report("pages", 35, 98))
		face = base64.b64encode(made["face"]).decode()
		return made["content"], {**facts, "pages": made["pages"], "face": face}
	report("file", 90, 96)(1, 1)
	return to_file(row, kept, products, pricing), facts


def to_file(row, kept, products: list[dict], pricing) -> bytes:
	if row.format == SHOPIFY:
		return files.to_shopify(products)
	columns = files.get_columns(row.prices)
	written = files.to_lines(products, pricing.currency, pricing.with_vat)
	if row.format == CSV:
		return files.to_csv(written, columns)
	facts = files.get_facts(
		row.title,
		kept.brand_name or row.customer,
		len(products),
		row.prices,
		pricing.currency,
		pricing.with_vat,
	)
	return files.to_excel(written, columns, facts)


# ---------------------------------------------------------------------------------------------
# What is kept


def find(customer: str, name) -> frappe._dict:
	"""The caller's own catalogue. Another's is not told apart from one that does not exist."""
	row = (
		frappe.db.get_value(CATALOGUE, {"name": name, "customer": customer}, "*", as_dict=True)
		if name and isinstance(name, str)
		else None
	)
	if not row:
		raise frappe.DoesNotExistError
	return row


def get_file(row) -> tuple[bytes, str] | None:
	"""(the file, the name it is saved under), or None while there is none."""
	extension = EXTENSIONS[row.format]
	content = store.read("book", row.name, extension) if row.status == READY else None
	return (content, name_file(row.title, extension, row.format)) if content else None


def name_kind(kind: str) -> str:
	"""PDF, Excel, CSV and Shopify are their own names; Google says which of its files it is."""
	return "Google Shopping (XML)" if kind == "Google" else kind


def say_size(size: int | None) -> str:
	"""8.4 MB, in the figures of the language of the page."""
	size = cint(size)
	if size >= 1024 * 1024:
		return _("{0} MB").format(number(size / 1024 / 1024, 1))
	return _("{0} KB").format(number(max(1, round(size / 1024))))


def name_file(title: str, extension: str, kind: str = "") -> str:
	"""A name any computer takes: Printemps été -> printemps-ete.pdf."""
	plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
	stem = re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or "catalogue"
	return f"{stem}{'-shopify' if kind == SHOPIFY else ''}.{extension}"


def forget(customer: str, name) -> None:
	frappe.delete_doc(CATALOGUE, find(customer, name).name, ignore_permissions=True, force=True)


def clean_up() -> None:
	"""Each night: what lost its worker is closed, what is thirty days old goes, its file with it."""
	since = add_to_date(now_datetime(), minutes=-STALLED_MINUTES)
	stalled = {"status": ["in", [WAITING, WORKING]], "creation": ["<", since]}
	for name in frappe.get_all(CATALOGUE, filters=stalled, pluck="name"):
		write(name, status=STOPPED, stage="", reason="stalled")
	for name in frappe.get_all(
		CATALOGUE, filters={"creation": ["<", add_days(now_datetime(), -KEEP_DAYS)]}, pluck="name"
	):
		frappe.delete_doc(CATALOGUE, name, ignore_permissions=True, force=True)
	frappe.db.commit()  # nosemgrep
	store.remove_old("sheet", days=2)
