# //// Neoffice — added file (no upstream equivalent). The shops that payment methods, delivery options, product
# listings and carts name are kept as text: the shop is a Website Profile of the theme, which this app cannot link to.
"""A text does not follow its shop the way a Link does, so this does what Frappe does for a Link:

- a Website Profile renamed: every text that named it names the new one, and the cached settings that held it are
  dropped (a method reserved for the shop "A", the shop renamed "B", would otherwise be offered nowhere);
- a Website Profile deleted while a payment method or a delivery option names it: refused, with what names it. The
  row is never removed quietly: a method or an option that names no shop is offered in every shop, and a method
  reserved for one shop would become public.

A cart of a deleted shop and a listing that names it are left alone: neither is shown anywhere, and neither opens
anything to anyone. The stamps of an order, a quotation or an invoice and the shops of a menu or a builder page are
Links, which Frappe follows and protects by itself.
"""

import frappe
from frappe import _

SHOP_LINK = "Commera Shop Link"
PARTNER_ACCESS = "Commera Partner Access"
# (doctype, fieldname) of every text that holds the name of a shop.
SHOP_NAME_FIELDS = (
	(SHOP_LINK, "website_profile"),
	("Commera Shop Listing", "shop"),
	("Commera Cart", "shop"),
	("Commera Cart Record", "shop"),
	(PARTNER_ACCESS, "shop"),
	("Customer", "commera_b2b_requested_shop"),
	("Commera Reseller Catalogue", "shop"),
	("Commera Reseller Feed", "shop"),
)


def get_citations(shop: str) -> list[tuple[str, str]]:
	"""The payment methods and delivery options that name `shop`: (doctype, name) of each parent."""
	if not frappe.db.table_exists(SHOP_LINK):
		return []
	rows = frappe.get_all(SHOP_LINK, filters={"website_profile": shop}, fields=["parenttype", "parent"])
	return sorted({(row.parenttype, row.parent) for row in rows})


def get_partner_citations(shop: str) -> list[tuple[str, str]]:
	"""The partner accesses in use that read the catalogue of `shop`: (doctype, name) of each."""
	if not frappe.db.table_exists(PARTNER_ACCESS):
		return []
	filters = {"shop": shop, "status": ["in", ["Active", "Suspended"]]}
	return [(PARTNER_ACCESS, name) for name in frappe.get_all(PARTNER_ACCESS, filters=filters, pluck="name")]


def follow_the_rename(doc, method=None, old=None, new=None, merge=False):
	"""after_rename of a Website Profile."""
	if not old or not new or old == new:
		return
	parents = get_citations(old)
	for doctype, fieldname in SHOP_NAME_FIELDS:
		if frappe.db.table_exists(doctype) and frappe.db.has_column(doctype, fieldname):
			rename_in(doctype, fieldname, old, new)
	if merge:
		drop_repeated_shops(new)
	for doctype, name in parents:
		frappe.clear_document_cache(doctype, name)


def rename_in(doctype: str, fieldname: str, old: str, new: str):
	table = frappe.qb.DocType(doctype)
	query = frappe.qb.update(table).set(table[fieldname], new).where(table[fieldname] == old)
	if doctype == "Commera Cart":
		# A shopper keeps one cart a shop: two shops merged keep the cart already in the surviving one.
		holders = frappe.get_all(doctype, filters={fieldname: new, "user": ("is", "set")}, pluck="user")
		if holders:
			query = query.where(table.user.isnull() | table.user.notin(holders))
	query.run()


def drop_repeated_shops(shop: str):
	"""Two shops merged: a method that named both now names the survivor once."""
	rows = frappe.get_all(
		SHOP_LINK,
		filters={"website_profile": shop},
		fields=["name", "parenttype", "parent", "parentfield"],
		order_by="idx asc, creation asc",
	)
	seen = set()
	for row in rows:
		key = (row.parenttype, row.parent, row.parentfield)
		if key in seen:
			frappe.db.delete(SHOP_LINK, {"name": row.name})
		seen.add(key)


def refuse_while_cited(doc, method=None):
	"""on_trash of a Website Profile."""
	if partners := get_partner_citations(doc.name):
		names = ", ".join(name for _doctype, name in partners)
		frappe.throw(
			_("The API access of {0} reads the shop {1}. Give it another shop first.").format(
				names, frappe.bold(doc.name)
			),
			frappe.LinkExistsError,
		)
	citations = get_citations(doc.name)
	if not citations:
		return
	names = ", ".join(doctype if doctype == name else f"{doctype} {name}" for doctype, name in citations)
	frappe.throw(
		_(
			"The shop {0} is named by {1}. Take it out of there first: a method or an option that names no shop is offered in every shop."
		).format(frappe.bold(doc.name), names),
		frappe.LinkExistsError,
	)
