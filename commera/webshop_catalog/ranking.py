# //// Neoffice — added file (no upstream equivalent)
"""A merchant's ranking of pages, which puts a page ahead of the others in the default order of a list."""

import frappe

FIELD = "custom_ranking"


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


def get_order_column(page):
	"""The ranking column of the page table when its field is installed, else None."""
	return getattr(page, FIELD) if is_ready() else None
