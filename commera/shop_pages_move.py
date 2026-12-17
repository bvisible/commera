# //// Neoffice — added file (no upstream equivalent): the shop's information pages, moved into the site's own.
"""A Shop Web Page becomes a page of the site at the same address; its old address, `/page/<route>`, redirects to it.
Replayable; the old record stays but is no longer shown, and the shop's translations of it are not carried."""

import frappe
from frappe.utils import cint

SHOP_PAGE = "Shop Web Page"
# the policies the shop starts with are legal pages of the site, of the kind their address says
LEGAL = {
	"privacy-policy": "Privacy policy",
	"return-policy": "Returns and refunds",
}


def has_site_editor() -> bool:
	"""Whether the Builder here has the site editor's pages (ours has; the Builder upstream has none)."""
	try:
		from builder.site_editor import pages
	except ImportError:
		return False
	return (
		bool(pages)
		and bool(frappe.db.exists("DocType", "Builder Page"))
		and frappe.get_meta("Builder Page").has_field("page_nature")
	)


def kind_of(route: str | None) -> dict:
	legal_type = LEGAL.get((route or "").strip("/").lower())
	return {"nature": "Legal", "legal_type": legal_type} if legal_type else {"nature": "Information"}


def make_page(title: str, route: str | None, html: str | None, **values) -> str:
	"""A page of the site from a text written for the shop; the page already at that address when there is one."""
	from builder.site_editor import pages

	return pages.move_in(title, route, html, **kind_of(route), **values)


def move_shop_page(page) -> str:
	"""Move one Shop Web Page (a row with name, route, content, published, meta_description, og_image, noindex)."""
	from builder.site_editor import pages

	target = make_page(
		page.name,
		page.route,
		page.content,
		published=cint(page.published),
		description=page.meta_description or "",
		image=page.og_image or "",
		noindex=cint(page.noindex),
	)
	# a draft was never reachable at its old address: there is nothing to lead anywhere
	if cint(page.published):
		pages.redirect(f"page/{page.route}", frappe.db.get_value("Builder Page", target, "route"))
	point_menu_entries(page.route, target)
	# the old record stays, but the shop no longer shows it: its sitemap and its agents' index read only what is published
	frappe.db.set_value(SHOP_PAGE, page.name, "published", 0, update_modified=False)
	return target


def move_shop_pages_to_the_site() -> dict[str, str]:
	"""Move every Shop Web Page into the site; return {old route: Builder page}."""
	if not has_site_editor():
		return {}
	moved = {
		page.route: move_shop_page(page)
		for page in frappe.get_all(
			SHOP_PAGE,
			fields=["name", "route", "content", "published", "meta_description", "og_image", "noindex"],
			order_by="creation asc, name asc",
		)
		if page.route
	}
	if moved:
		frappe.logger("commera_pages").info(f"{len(moved)} information page(s) moved into the site: {moved}")
		from commera.storefront_cache import bump_shop

		bump_shop()
	return moved


def point_menu_entries(route: str, page: str) -> None:
	"""A menu entry that opened the shop's address of the page opens the page of the site."""
	if not frappe.db.exists("DocType", "Site Menu"):
		return
	for name in frappe.get_all(
		"Site Menu", filters={"link_type": "url", "link_url": f"/page/{route}"}, pluck="name"
	):
		entry = frappe.get_doc("Site Menu", name)
		entry.update({"link_type": "page", "link_value": page, "link_url": ""})
		entry.save(ignore_permissions=True)
