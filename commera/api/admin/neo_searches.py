# //// Neoffice — added file (no upstream equivalent): the lists of the dashboard find a name in every way it is written.
"""Each function answers at the address of upstream's own (neoffice_hooks.py), which is asked first and keeps its refusals: a list it
gives whole is narrowed here, a longer one is asked again with the words the records write (search/spellings.py)."""

from collections.abc import Callable, Iterable, Iterator
from functools import partial
from itertools import islice

import frappe
from frappe.utils.data import cint, cstr

from commera.api.admin import (
	customer_emails,
	discounts,
	files,
	integrations,
	menus,
	navigation,
	pages,
	reviews,
	settings,
	theme_layout,
)
from commera.search.spellings import finder, written
from commera.shop_themes import preview_entries

# Where a menu's picker looks for a text, when it is not the name of the record
MENU_NAMES = {
	"Commera Collection": ("Commera Collection", ("title",)),
	"Style Attribute Configurator": ("Item", ("item_name",)),
}
TARGET_NAMES = {"Item": ("name", "item_name"), "Customer": ("name", "customer_name")}
EVERY_MENU = 10_000


# -- the pickers: a few rows of many --------------------------------------------------------------------


def _ask_again(ask: Callable, doctype: str, text: str | None, fields=("name",)) -> list[dict]:
	"""What upstream offers for a text, then what it offers for each other way the records write it."""
	options = {row["value"]: row for row in ask(text)}
	for word in written(doctype, text, fields):
		for row in ask(word):
			options.setdefault(row["value"], row)
	return list(options.values())


# permission-check: ok upstream's own function is asked first, and refuses whoever lacks the right
@frappe.whitelist()
def get_menu_options(doctype: str, search_text: str | None = None) -> list[dict]:
	named, fields = MENU_NAMES.get(doctype, (doctype, ("name",)))
	return _ask_again(partial(navigation.get_link_options, doctype), named, search_text, fields)


# permission-check: ok upstream's own function is asked first, and refuses whoever lacks the right
@frappe.whitelist()
def get_setting_options(doctype: str, search_text: str | None = None) -> list[dict]:
	return _ask_again(partial(settings.get_link_options, doctype), doctype, search_text)


# permission-check: ok upstream's own function is asked first, and refuses whoever lacks the right
@frappe.whitelist()
def get_provider_options(doctype: str, search_text: str | None = None) -> list[dict]:
	return _ask_again(partial(integrations.get_link_options, doctype), doctype, search_text)


# permission-check: ok upstream's own function is asked first, and refuses whoever lacks the right
@frappe.whitelist()
def get_email_template_options(search_text: str | None = None) -> list[dict]:
	return _ask_again(customer_emails.get_email_template_options, "Email Template", search_text)


# permission-check: ok upstream's own function is asked first, and refuses whoever lacks the right
@frappe.whitelist()
def search_targets(target_type: str, search: str | None = None, sellable: int = 0) -> list[dict]:
	ask = partial(discounts.search_targets, target_type, sellable=sellable)
	return _ask_again(ask, target_type, search, TARGET_NAMES.get(target_type, ("name",)))


# -- the lists: page after page, or whole ----------------------------------------------------------------


def _read_on(ask: Callable, texts: Iterable, field: str, key: str) -> Iterator[dict]:
	"""Every row upstream lists for each of these texts, page after page, and each row once."""
	seen = set()
	for text in texts:
		start = 0
		while page := ask(search=text, start=start)[field]:
			start += len(page)
			for row in page:
				if row[key] not in seen:
					seen.add(row[key])
					yield row


def _cut(rows: Iterator[dict], field: str, start: int, length: int) -> dict:
	"""One page of these rows, as upstream answers it."""
	shown = list(islice(rows, start, start + length + 1))
	return {field: shown[:length], "has_more": len(shown) > length}


@frappe.whitelist()
def get_image_files(search: str | None = None, start: int = 0, page_length: int = files.PAGE_LENGTH) -> dict:
	answer = files.get_image_files(search, start, page_length)
	if not (words := written("File", search, ("file_name",))):
		return answer
	ask = partial(files.get_image_files, page_length=files.MAX_PAGE_LENGTH)
	length = min(max(cint(page_length), 0) or files.PAGE_LENGTH, files.MAX_PAGE_LENGTH)
	return _cut(_read_on(ask, [search, *words], "files", "file_url"), "files", max(cint(start), 0), length)


# permission-check: ok upstream's own function is asked first, and refuses whoever lacks the right
@frappe.whitelist()
def get_preview_entries(
	theme: str, page: str, search: str | None = None, start: int = 0, selected: str | None = None
) -> dict:
	ask = partial(theme_layout.get_preview_entries, theme, page, selected=selected)
	answer, text = ask(search=search, start=start), cstr(search).strip()
	if page not in ("products", "page") or not text:  # the others ask the shop's own search
		return answer
	found = finder(text)
	# without a text, « All products » leads the collections: it is none of them
	named = (row for row in _read_on(ask, [None], "entries", "value") if row["value"] and found(row["title"]))
	return {**answer, **_cut(named, "entries", max(cint(start), 0), preview_entries.PAGE_SIZE)}


# permission-check: ok upstream's own function is asked first, and refuses whoever lacks the right
@frappe.whitelist()
def get_reviews(
	tab: str = "unpublished",
	search: str | None = None,
	start: int = 0,
	page_length: int = reviews.PAGE_LENGTH,
	sort_by: str = "date",
	sort_order: str = "desc",
	conditions: list | str | None = None,
) -> dict:
	ask = partial(reviews.get_reviews, sort_by=sort_by, sort_order=sort_order, conditions=conditions)
	answer = ask(tab, search, start, page_length)
	if not (words := written("Product Review", search, ("review_title", "comment"))):
		return answer
	# Its two tabs count what they hold, so both are read to the end.
	tabs = {
		name: list(
			_read_on(
				partial(ask, name, page_length=reviews.MAX_PAGE_LENGTH), [search, *words], "reviews", "name"
			)
		)
		for name in answer["tab_counts"]
	}
	column = reviews.REVIEW_SORT_FIELDS[sort_by]
	rows = sorted(
		tabs["published" if tab == "published" else "unpublished"],
		key=lambda row: (row[column], row["creation"]),
		reverse=sort_order != "asc",
	)
	length = min(cint(page_length) or reviews.PAGE_LENGTH, reviews.MAX_PAGE_LENGTH)
	return {
		"reviews": rows[cint(start) : cint(start) + length],
		"total": len(rows),
		"tab_counts": {name: len(each) for name, each in tabs.items()},
	}


@frappe.whitelist()
def get_pages(search: str | None = None, tab: str = "all") -> dict:
	if not cstr(search).strip():
		return pages.get_pages(search, tab)
	answer, found = pages.get_pages(), finder(search)
	named = [row for row in answer["pages"] if found(row["name"], row["route"])]
	tabs = {
		"all": named,
		"published": [row for row in named if row["published"]],
		"unpublished": [row for row in named if not row["published"]],
	}
	rows = tabs.get(tab, named)
	return {
		**answer,
		"pages": rows,
		"total": len(rows),
		"tab_counts": {name: len(each) for name, each in tabs.items()},
	}


@frappe.whitelist()
def list_menus(
	tab: str = "all", search: str | None = None, start: int | str = 0, page_length: int | str = 20
) -> dict:
	if not cstr(search).strip():
		return menus.list_menus(tab, search, start, page_length)
	answer, found = menus.list_menus(page_length=EVERY_MENU), finder(search)
	named = [row for row in answer["menus"] if found(row["title"])]
	rows = [row for row in named if tab in ("all", row["menu_type"])]
	return {
		"menus": rows[cint(start) : cint(start) + (cint(page_length) or 20)],
		"total": len(rows),
		"tab_counts": {
			menu_type: sum(row["menu_type"] == menu_type for row in named)
			for menu_type in answer["tab_counts"]
		},
	}
