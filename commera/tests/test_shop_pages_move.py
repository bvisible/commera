# //// Neoffice — added file (no upstream equivalent)
"""The shop's information pages moved into the site's own (Builder pages): same text, same address, and the old
address leads to the new one. Played again, nothing is made twice."""

import frappe
from frappe.tests import IntegrationTestCase

from commera.commera_ecommerce.doctype.shop_web_page.default_pages import add_default_pages
from commera.shop_pages_move import move_shop_pages_to_the_site

SHOP_PAGE = "Shop Web Page"
ROUTE = "essai-move-delivery"
TITLE = "Essai move delivery"
ROUTES = ("essai-move-delivery", "essai-move-draft", "privacy-policy", "return-policy")


class TestShopPagesMove(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		if not (
			frappe.db.exists("DocType", "Site Menu")
			and frappe.get_meta("Builder Page").has_field("page_nature")
		):
			self.skipTest("the Builder here has no site editor")
		self.addCleanup(self.clean)
		self.clean()

	def clean(self):
		frappe.db.delete(
			"Website Route Redirect",
			{"source": ("in", [f"/page/{route}" for route in ROUTES])},
		)
		for route in ROUTES:
			for doctype, filters in (
				(SHOP_PAGE, {"route": route}),
				("Builder Page", {"route": route, "page_title": ("like", "%ssai move%")}),
			):
				for name in frappe.get_all(doctype, filters=filters, pluck="name"):
					frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
		for name in frappe.get_all("Site Menu", filters={"title": ("like", "Essai move%")}, pluck="name"):
			frappe.delete_doc("Site Menu", name, force=True, ignore_permissions=True)

	def shop_page(self, route: str = ROUTE, title: str = TITLE, **values) -> str:
		page = frappe.new_doc(SHOP_PAGE)
		page.name = title
		page.update(
			{
				"route": route,
				"published": 1,
				"content": "<h2>Delivery</h2><p>We ship <strong>fast</strong>.</p>",
				"meta_title": "Delivery",
				"meta_description": "How we ship",
				"noindex": 0,
				**values,
			}
		)
		page.insert(ignore_permissions=True)
		return page.name

	def moved(self, route: str = ROUTE):
		return frappe.db.get_value(
			"Builder Page",
			{"route": route},
			[
				"name",
				"page_title",
				"published",
				"page_nature",
				"legal_type",
				"meta_description",
				"disable_indexing",
			],
			as_dict=True,
		)

	def test_a_shop_page_becomes_a_page_of_the_site_with_its_text_and_address(self):
		self.shop_page(noindex=1)

		move_shop_pages_to_the_site()

		page = self.moved()
		self.assertEqual((page.page_title, page.published, page.page_nature), (TITLE, 1, "Information"))
		self.assertEqual((page.meta_description, page.disable_indexing), ("How we ship", 1))
		blocks = frappe.db.get_value("Builder Page", page.name, "blocks")
		self.assertIn("We ship <strong>fast</strong>.", blocks)

	def test_the_old_address_leads_to_the_new_one_for_good(self):
		self.shop_page()

		move_shop_pages_to_the_site()

		redirect = frappe.db.get_value(
			"Website Route Redirect", {"source": f"/page/{ROUTE}"}, ["target", "redirect_http_status"]
		)
		self.assertEqual(tuple(redirect), (f"/{ROUTE}", "301"))

	def test_the_shop_stops_showing_the_old_record(self):
		name = self.shop_page()

		move_shop_pages_to_the_site()

		self.assertEqual(frappe.db.get_value(SHOP_PAGE, name, "published"), 0)

	def test_a_page_that_was_a_draft_stays_a_draft(self):
		self.shop_page("essai-move-draft", "Essai move draft", published=0)

		move_shop_pages_to_the_site()

		self.assertEqual(self.moved("essai-move-draft").published, 0)
		self.assertFalse(frappe.db.exists("Website Route Redirect", {"source": "/page/essai-move-draft"}))

	def test_the_privacy_and_return_policies_keep_their_legal_kind(self):
		self.shop_page("privacy-policy", "Essai move privacy", published=0)
		self.shop_page("return-policy", "Essai move returns", published=0)

		move_shop_pages_to_the_site()

		kinds = {
			route: (self.moved(route).page_nature, self.moved(route).legal_type)
			for route in ("privacy-policy", "return-policy")
		}
		self.assertEqual(
			kinds,
			{
				"privacy-policy": ("Legal", "Privacy policy"),
				"return-policy": ("Legal", "Returns and refunds"),
			},
		)

	def test_a_menu_entry_that_opened_the_old_address_opens_the_page(self):
		self.shop_page()
		menu = frappe.get_doc({"doctype": "Site Menu", "title": "Essai move menu"}).insert(
			ignore_permissions=True
		)
		entry = frappe.get_doc(
			{
				"doctype": "Site Menu",
				"title": "Essai move delivery link",
				"parent_site_menu": menu.name,
				"link_type": "url",
				"link_url": f"/page/{ROUTE}",
			}
		).insert(ignore_permissions=True)

		move_shop_pages_to_the_site()

		entry.reload()
		self.assertEqual((entry.link_type, entry.link_value), ("page", self.moved().name))

	def test_a_second_move_makes_nothing_twice(self):
		self.shop_page()
		move_shop_pages_to_the_site()

		move_shop_pages_to_the_site()

		self.assertEqual(frappe.db.count("Builder Page", {"route": ROUTE}), 1)
		self.assertEqual(frappe.db.count("Website Route Redirect", {"source": f"/page/{ROUTE}"}), 1)

	def test_the_default_pages_of_a_new_shop_are_made_in_the_site(self):
		add_default_pages()

		self.assertEqual(
			frappe.db.count(SHOP_PAGE, {"route": ("in", ["privacy-policy", "return-policy"])}), 0
		)
		page = frappe.db.get_value(
			"Builder Page",
			{"route": "privacy-policy"},
			["published", "page_nature", "legal_type", "draft_blocks"],
			as_dict=True,
		)
		self.assertEqual((page.published, page.page_nature, page.legal_type), (0, "Legal", "Privacy policy"))
		self.assertIn("This is a template", page.draft_blocks)
