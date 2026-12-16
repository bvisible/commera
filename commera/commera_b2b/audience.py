# //// Neoffice — added file (no upstream equivalent). Which payment methods a buyer is offered.
"""commera_hooks["payment_methods"]: a method limited to a customer group is offered to it and its sub-groups,
and paying on account only to a signed-in customer (webshop's utils/payment_methods.py, ported)."""

import frappe

from commera.commera_b2b.offline import ACCOUNT, get_method_settings
from commera.core import is_cod


def filter_methods_by_audience(quotation, methods: list[str]) -> list[str]:
	# A guest's cart names whoever typed that e-mail: it never proves the customer or their group.
	is_guest_cart = bool(quotation.get("custom_guest_cart_key"))
	lineage = None
	offered = []
	for method in methods:
		if not is_cod(method):
			if method == ACCOUNT and is_guest_cart:
				continue
			group = get_method_group(method)
			if group:
				if is_guest_cart:
					continue
				lineage = get_customer_lineage(quotation) if lineage is None else lineage
				if group not in lineage:
					continue
		offered.append(method)
	return offered


def get_method_group(method: str) -> str | None:
	settings = get_method_settings(method)
	if not settings:
		return None
	return settings.get("only_customer_group") or settings.get("custom_only_customer_group") or None


def get_customer_lineage(quotation) -> set[str]:
	"""The buyer's customer group and every group above it."""
	if quotation.get("quotation_to") != "Customer" or not quotation.get("party_name"):
		return set()
	group = frappe.db.get_value("Customer", quotation.get("party_name"), "customer_group")
	bounds = group and frappe.db.get_value("Customer Group", group, ["lft", "rgt"], as_dict=True)
	if not bounds:
		return set()
	return set(
		frappe.get_all(
			"Customer Group",
			filters={"lft": ("<=", bounds.lft), "rgt": (">=", bounds.rgt)},
			pluck="name",
		)
	)
