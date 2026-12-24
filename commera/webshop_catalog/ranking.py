# //// Neoffice — added file (no upstream equivalent)
"""A merchant's ranking of pages, which puts a page ahead of the others in the default order of a list."""

import frappe

FIELD = "custom_ranking"
# What SQLite reads as no LIMIT.
NO_LIMIT = -1


def is_ready() -> bool:
	"""True when its field is installed."""
	return frappe.get_meta("Style Attribute Variant").has_field(FIELD)


def is_in_use() -> bool:
	"""True when a published page has a ranking: without one the ranked order says nothing."""
	return is_ready() and bool(
		frappe.db.exists("Style Attribute Variant", {"is_published": 1, FIELD: ["!=", 0]})
	)


def get_ranks(names: list[str]) -> dict[str, int]:
	"""{page: ranking} for the pages among `names` that have one; nothing when no page is ranked."""
	if not names or not is_in_use():
		return {}
	ranks = frappe.get_all(
		"Style Attribute Variant",
		filters={"name": ("in", names), FIELD: ("!=", 0)},
		fields=["name", FIELD],
		as_list=True,
	)
	return dict(ranks)


def leads(sort_by: str, page_length: int) -> bool:
	"""True when the ranking orders a page of a text search. The index does not hold it; NO_LIMIT asks for relevance alone."""
	return sort_by == "default" and page_length != NO_LIMIT and is_in_use()


def get_search_page(engine, filters: dict, page: int, page_length: int) -> list[str]:
	"""A page of a text search as the list without a search orders it: the ranked pages first, then by relevance."""
	names = engine.search_products(filters, page_length=NO_LIMIT)
	ranks = get_ranks(names)
	names.sort(key=lambda name: -ranks.get(name, 0))
	offset = (page - 1) * page_length
	return names[offset : offset + page_length]


def get_order_column(page):
	"""The ranking column of the page table when its field is installed, else None."""
	return getattr(page, FIELD) if is_ready() else None
