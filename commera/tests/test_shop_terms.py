# //// Neoffice — added file (no upstream equivalent)
"""The terms of sale the checkout makes a buyer accept are a page of the shop (commera_b2b/terms.py). A shop whose
record is gone, or has no text, has no such page: the address answers 404 and nothing leads there."""

import re
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import get_url, set_request
from frappe.website import path_resolver
from frappe.website import utils as website_utils
from frappe.website.path_resolver import PathResolver
from frappe.website.serve import get_response

from commera import hooks, site_sitemap
from commera.commera.doctype.commera_menu.commera_menu import (
	FOOTER,
	HEADER,
	create_entry,
	create_menu,
	get_menu_tree,
)
from commera.commera_b2b import terms
from commera.localization import get_localization
from commera.localization.resolver import LocalizedRequest
from commera.shop_themes import theme_resolver
from commera.shop_themes.doctype.shop_theme.shop_theme import render_theme_context
from commera.shop_themes.tests.test_commera_standard import STARTER, STARTER_DIR, without_builder_chrome
from commera.storefront.frame import get_storefront_footer
from commera.tests.guest_gate_support import CUSTOMER, VISITOR, GateCase
from commera.webshop_catalog import migration, takeover

ADDRESS = "/terms-and-conditions"
TEXT = "<p>We deliver on Fridays.</p><script>alert(1)</script>"
# What the desk's editor leaves of a text once it is emptied, and a record that never had one.
NO_TEXTS = (None, "", "<p><br></p>", '<div class="ql-editor read-mode"><p>&nbsp;</p></div>')
# Every way a shop has no terms: a record without a text, a record that is gone, none named.
NO_TERMS = (*({"text": text} for text in NO_TEXTS), {"name": "ZZ Terms Gone"}, {"name": None})
# Frappe 16 keeps each page under a key of its own, Frappe 15 all of them in one hash.
KEPT_PREFIX = getattr(website_utils, "WEBSITE_PAGE_CACHE_PREFIX", None)
KEPT_PAGE = f"{KEPT_PREFIX}zz-kept" if KEPT_PREFIX else None
# Commera Standard, whatever the theme of the site the tests run on.
THEME = {
	"theme_name": STARTER,
	"theme_type": "Sections",
	"names": [STARTER],
	"dirs": [STARTER_DIR],
	"apps": {STARTER: "commera"},
	"settings_doctype": None,
}


class TermsCase(GateCase):
	def setUp(self):
		super().setUp()
		self.record = self.make_record("Shop Rules Terms", TEXT)
		self.addCleanup(self.name_terms, None)
		self.name_terms(self.record)

	def make_record(self, title: str, text: str | None) -> str:
		record = frappe.get_doc(
			{"doctype": "Terms and Conditions", "title": title, "terms": text, "selling": 1}
		).insert(ignore_permissions=True)
		self.addCleanup(
			frappe.delete_doc, "Terms and Conditions", record.name, force=True, ignore_permissions=True
		)
		return record.name

	def name_terms(self, name: str | None):
		frappe.db.set_single_value("Commera Settings", terms.SETTING, name)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def write(self, text: str | None):
		frappe.db.set_value("Terms and Conditions", self.record, "terms", text)

	def write_page(self, route: str = ADDRESS, published: int = 1):
		"""A page the merchant wrote on the site."""
		page = frappe.get_doc(
			{
				"doctype": "Web Page",
				"title": f"ZZ Our Terms {frappe.generate_hash(length=6)}",
				"route": route.strip("/"),
				"published": published,
				"content_type": "Rich Text",
				"main_section": "<p>Words of the site.</p>",
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "Web Page", page.name, force=True, ignore_permissions=True)
		return page

	def lead_to_the_old_shop(self):
		"""The route rule of the old shop, also where this bench does not install it."""
		rules = [
			rule for rule in path_resolver.get_website_rules() if rule["from_route"].strip("/") != terms.ROUTE
		]
		rules.append({"from_route": ADDRESS, "to_route": "cgv"})
		self.enterContext(patch.object(path_resolver, "get_website_rules", return_value=rules))

	def fill_the_old_shop(self):
		"""Where the old shop is still installed, its own page answers this address, with the text of its setting."""
		self.lead_to_the_old_shop()
		if frappe.db.exists("DocType", "Webshop Settings"):
			frappe.db.set_single_value(
				"Webshop Settings", "checkout_cgv", self.make_record("ZZ Old Terms", "<p>Old words.</p>")
			)
			frappe.clear_document_cache("Webshop Settings", "Webshop Settings")

	def draw_page(self, route: str = "cgv", published: int = 1):
		"""A page the merchant drew in the site editor."""
		if not frappe.db.exists("DocType", "Builder Page"):
			self.skipTest("The site editor is not installed")
		values = {"page_title": "ZZ CGV", "route": route, "published": published, "blocks": "[]"}
		page = frappe.get_doc({"doctype": "Builder Page", **values}).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "Builder Page", page.name, force=True, ignore_permissions=True)
		return page

	def ask(self, path: str = ADDRESS, language: str | None = None):
		"""What a visitor gets at an address, or at the same one behind the prefix of a language."""
		frappe.set_user(VISITOR)
		set_request(method="GET", path=path)
		if language:
			# What the before_request hook leaves: the path without its prefix, and what the browser asked for.
			frappe.local.request.commera_localized = LocalizedRequest(
				path=f"/{language}{path}",
				route_path=path,
				localization=get_localization(),
				canonical_prefix="",
				redirect_to=None,
			)
		try:
			return get_response()
		finally:
			frappe.set_user("Administrator")


class TestTheTermsAreAPageOfTheShop(TermsCase):
	def test_the_site_editor_is_told_the_record_and_the_page_of_the_shops_terms(self):
		self.assertIn("commera.commera_b2b.terms.get_site_sales_terms", hooks.site_sales_terms)
		self.assertEqual(terms.get_site_sales_terms(), {"name": self.record, "address": ADDRESS})

	def test_the_page_shows_the_text_the_buyer_accepts_without_its_script(self):
		from commera.www import terms_and_conditions

		frappe.set_user(VISITOR)
		context = frappe._dict()
		terms_and_conditions.get_context(context)

		self.assertEqual(context.title, "Shop Rules Terms")
		self.assertIn("We deliver on Fridays.", context.terms_html)
		self.assertNotIn("<script", context.terms_html)

	def test_the_checkout_shows_that_text_without_its_script_too(self):
		self.write(TEXT)  # as an import writes it: a save cleans the text by itself
		text = terms.get_checkout_terms_text()
		self.assertIn("We deliver on Fridays.", text)
		self.assertNotIn("<script", text)
		self.name_terms(None)
		self.assertEqual(terms.get_checkout_terms_text(), "")

	def test_the_address_answers_with_the_text_of_the_commera_setting(self):
		response = self.ask()

		self.assertEqual(response.status_code, 200)
		self.assertIn("We deliver on Fridays.", response.get_data(as_text=True))

	def test_every_way_to_write_the_address_answers_with_the_same_text(self):
		self.fill_the_old_shop()
		for path, language in ((ADDRESS, "de"), (f"{ADDRESS}.html", None), ("/cgv.html", None)):
			with self.subTest(path=path, language=language):
				response = self.ask(path, language)
				self.assertEqual(response.status_code, 200)
				self.assertIn("We deliver on Fridays.", response.get_data(as_text=True))

	def test_the_page_stands_between_the_header_and_the_footer_of_the_theme(self):
		self.enterContext(without_builder_chrome())
		for language in (None, "de"):
			with self.subTest(language=language), render_theme_context(THEME):
				page = self.ask(language=language).get_data(as_text=True)
				header, _start, rest = page.partition('<main id="main"')
				main, _end, footer = rest.partition("</main>")
				self.assertIn("<header", header)
				self.assertIn("<title>Shop Rules Terms", header)
				self.assertIn('rel="canonical"', header)
				self.assertIn("We deliver on Fridays.", main)
				self.assertNotIn("<script", main)
				self.assertIn("<footer", footer)

	def test_a_shop_without_a_theme_still_shows_the_text(self):
		no_theme = {**THEME, "theme_name": None, "names": [], "dirs": [], "apps": {}}
		with render_theme_context(no_theme):
			response = self.ask()
		self.assertEqual(response.status_code, 200)
		self.assertIn("We deliver on Fridays.", response.get_data(as_text=True))

	def test_the_page_has_no_other_address(self):
		"""A theme whose pages answer at the name of their file does not show the terms at a second address."""
		routes = {"routes": [], "dynamic_pages_enabled": True}
		with (
			render_theme_context(THEME),
			patch.object(theme_resolver, "get_compiled_routes", return_value=routes),
		):
			self.assertIsNotNone(theme_resolver.find_theme_page("track_order"))
			self.assertIsNone(theme_resolver.find_theme_page("terms_of_sale"))

	def test_a_picture_is_a_text(self):
		self.write('<p><img src="/files/terms.png"></p>')
		self.assertEqual(terms.get_checkout_terms(), self.record)


class TestAShopWithoutATextHasNoTerms(TermsCase):
	def take_away_the_terms(self, way: dict):
		self.name_terms(way.get("name", self.record))
		if "text" in way:
			self.write(way["text"])

	def test_every_way_to_write_the_address_answers_404(self):
		self.fill_the_old_shop()
		self.write("")
		for path, language in ((ADDRESS, "de"), (f"{ADDRESS}.html", None), ("/cgv.html", None)):
			with self.subTest(path=path, language=language):
				response = self.ask(path, language)
				self.assertEqual(response.status_code, 404)
				self.assertNotIn("Old words.", response.get_data(as_text=True))

	def test_the_address_answers_404(self):
		self.fill_the_old_shop()
		for way in NO_TERMS:
			with self.subTest(**way):
				self.take_away_the_terms(way)
				response = self.ask()
				self.assertEqual(response.status_code, 404)
				self.assertNotIn("Old words.", response.get_data(as_text=True))
				self.assertFalse(PathResolver(ADDRESS.strip("/")).is_valid_path())

	def test_a_text_written_later_answers_at_once(self):
		self.write("")
		with patch.dict(frappe.flags, {"force_website_cache": True}):
			self.assertEqual(self.ask().status_code, 404)
			self.assertFalse(frappe.cache.hget("website_404", frappe.local.request.url))
			self.write(TEXT)
			self.assertEqual(self.ask().status_code, 200)

	def test_the_former_shops_page_answers_while_it_serves(self):
		"""A takeover writes the terms here first: the buyers of the former shop read a text its checkout does not ask."""
		renderer = terms.SalesTermsPage(terms.ROUTE)
		self.assertTrue(renderer.can_render())
		with patch.object(takeover, "is_serving", return_value=True):
			self.assertFalse(renderer.can_render())
			self.write("")
			self.write_page()
			self.assertFalse(renderer.can_render())

	def test_a_page_the_site_wrote_at_the_address_answers_there(self):
		self.write_page()
		self.assertIn("We deliver on Fridays.", self.ask().get_data(as_text=True))

		self.write("")

		self.assert_the_site_answers()

	def test_a_page_the_site_wrote_at_the_former_address_answers_too(self):
		# The theme leads /cgv to the address: the page would be out of reach.
		self.write_page("cgv")
		self.write("")

		self.assert_the_site_answers()
		self.assertFalse(terms.is_missing_terms_link("/cgv"))

	def assert_the_site_answers(self):
		response = self.ask()
		self.assertEqual(response.status_code, 200)
		self.assertIn("Words of the site.", response.get_data(as_text=True))
		self.assertFalse(terms.is_missing_terms_link(ADDRESS))

	def test_a_page_of_the_site_editor_keeps_the_links_that_reach_it(self):
		self.write("")
		self.draw_page("cgv")
		for old_shop in (False, True):
			with self.subTest(old_shop=old_shop):
				if old_shop:
					self.lead_to_the_old_shop()
				for address in ("/cgv", ADDRESS):
					answers = self.ask(address).status_code == 200
					self.assertEqual(terms.is_missing_terms_link(address), not answers, address)
		# The old shop's rule leads the address to the page.
		self.assertFalse(terms.is_missing_terms_link(ADDRESS))

	def test_the_site_is_named_to_a_site_editor_that_keeps_one_per_domain_only(self):
		"""The published Builder takes the address alone, on a site that has a profile too."""
		if not frappe.db.exists("DocType", "Builder Page"):
			self.skipTest("The site editor is not installed")
		self.write("")
		self.addCleanup(
			setattr, frappe.local, "website_profile", getattr(frappe.local, "website_profile", None)
		)
		frappe.local.website_profile = "ZZ Site"
		asked = []

		def published(route):
			asked.append((route, None))

		def ours(route, website_profile=None):
			asked.append((route, website_profile))

		for find, site in ((published, None), (ours, "ZZ Site")):
			with (
				self.subTest(find=find.__name__),
				patch("builder.builder.doctype.builder_page.builder_page.find_page_with_path", find),
			):
				asked.clear()
				self.assertFalse(terms.has_terms_page())
				self.assertIn((terms.ROUTE, site), asked)

	def test_the_site_editor_is_told_there_are_none(self):
		for way in NO_TERMS:
			with self.subTest(**way):
				self.take_away_the_terms(way)
				told = terms.get_site_sales_terms()
				# Not an empty answer, which would leave the word to the old shop.
				self.assertEqual(told, {"name": None, "address": None})

	def test_the_former_shop_speaks_for_its_own_terms_while_it_serves(self):
		"""« None » said here emptied the page a merchant made of them with the site editor."""
		for way in ({"name": self.record}, *NO_TERMS):
			with self.subTest(**way), patch.object(takeover, "is_serving", return_value=True):
				self.take_away_the_terms(way)
				self.assertFalse(terms.get_site_sales_terms())

	def test_the_checkout_asks_nothing(self):
		self.assertIn("checkbox", self.draw_checkout())
		for way in NO_TERMS:
			with self.subTest(**way):
				self.take_away_the_terms(way)
				self.assertNotIn("checkbox", self.draw_checkout())
				terms.require_accepted_terms(frappe._dict(name="ZZ-QTN"))

	def draw_checkout(self) -> str:
		return frappe.render_template("templates/includes/neo_checkout_terms.html", {})

	def test_the_sitemap_lists_no_such_page(self):
		self.write("")
		set_request(method="GET", path="/sitemap.xml")
		listed = [link["loc"].rstrip("/") for link in site_sitemap.get_site_links()]
		self.assertFalse([address for address in listed if address.endswith((ADDRESS, "/cgv"))])


class TestNoMenuLeadsToAMissingPage(TermsCase):
	TYPED = (
		ADDRESS,
		"terms-and-conditions/",
		"/cgv",
		"/de/terms-and-conditions",
		"/Terms-And-Conditions?a=1",
		"/cgv.html",
	)

	def make_menu(self, menu_type: str = HEADER) -> str:
		return create_menu(f"ZZ {menu_type} {self.suffix}", menu_type).name

	def show(self, menu: str):
		return [(node["label"], node["href"]) for node in get_menu_tree(menu, enabled_only=True)]

	def test_a_typed_link_is_shown_only_while_the_page_answers(self):
		menu = self.make_menu()
		# The menu's own form refuses an address without its first slash.
		typed = [*(address for address in self.TYPED if address.startswith("/")), get_url(ADDRESS)]
		for number, address in enumerate(typed):
			create_entry(menu, f"Terms {number}", "URL", address)
		create_entry(menu, "About", "URL", "/about-us")
		create_entry(menu, "Elsewhere", "URL", f"https://example.com{ADDRESS}")
		self.assertEqual(len(self.show(menu)), len(typed) + 2)

		self.write("")

		self.assertEqual([label for label, _href in self.show(menu)], ["About", "Elsewhere"])

	def test_a_link_that_heads_entries_stays_as_their_heading(self):
		menu = self.make_menu()
		heading = create_entry(menu, "Our rules", "URL", ADDRESS)
		create_entry(heading.name, "Returns", "URL", "/returns")
		self.write("")

		self.assertEqual(self.show(menu), [("Our rules", None)])

	def test_the_footer_of_the_shop_drops_the_link(self):
		menu = self.make_menu(FOOTER)
		column = create_entry(menu, "Help")
		create_entry(column.name, "Terms", "URL", ADDRESS)
		create_entry(column.name, "Contact", "URL", "/contact")
		with patch("commera.storefront.frame.get_slot_menu", return_value=menu):
			self.assertEqual(self.read_footer(), ["Terms", "Contact"])
			self.write("")
			self.assertEqual(self.read_footer(), ["Contact"])

	def read_footer(self) -> list[str]:
		return [link.title for column in get_storefront_footer() for link in column.links]

	def test_an_address_is_read_as_a_person_types_it(self):
		self.write("")
		for address in self.TYPED:
			with self.subTest(address=address):
				self.assertTrue(terms.is_missing_terms_link(address))
		for address in (
			None,
			"",
			"#",
			"/terms",
			"/cgv-2024",
			"/products/cgv",
			"mailto:cgv",
			"https://[broken",
		):
			with self.subTest(address=address):
				self.assertFalse(terms.is_missing_terms_link(address))

	def test_the_pages_are_drawn_again_when_the_terms_change(self):
		other = self.make_record("ZZ Other Terms", "<p>Of a quotation.</p>")
		self.assertEqual(
			hooks.doc_events["Terms and Conditions"]["on_update"], self.path(terms.forget_the_pages)
		)
		with patch.object(website_utils, "clear_website_cache") as cleared:
			terms.forget_the_pages(frappe._dict(doctype="Terms and Conditions", name=other))
			cleared.assert_not_called()
			terms.forget_the_pages(frappe._dict(doctype="Terms and Conditions", name=self.record))
			cleared.assert_called_once()

	def keep_a_page(self):
		"""One page kept by the site and one by the shop, as visitors left them."""
		kept = {"en": "<p>Kept</p>"}
		if KEPT_PAGE:
			frappe.cache.set_value(KEPT_PAGE, kept)
			self.addCleanup(frappe.cache.delete_value, KEPT_PAGE)
		else:
			frappe.cache.hset("website_page", "zz-kept", kept)
			self.addCleanup(frappe.cache.hdel, "website_page", "zz-kept")
		self.assertTrue(self.read_kept_page())
		frappe.local._commera_sf_pending_bumps = set()

	def read_kept_page(self):
		return (
			frappe.cache.get_value(KEPT_PAGE) if KEPT_PAGE else frappe.cache.hget("website_page", "zz-kept")
		)

	def assert_forgotten(self, forgotten: bool = True):
		self.assertEqual(self.read_kept_page() is None, forgotten)
		self.assertEqual("shop" in frappe.local._commera_sf_pending_bumps, forgotten)

	def test_a_text_that_changes_forgets_the_kept_pages(self):
		record = frappe.get_doc("Terms and Conditions", self.record)
		self.keep_a_page()
		record.terms = ""
		record.save(ignore_permissions=True)
		self.assert_forgotten()

	def test_a_page_of_the_site_at_the_address_forgets_the_kept_pages(self):
		self.keep_a_page()
		self.write_page("zz-elsewhere")
		self.assertNotIn("shop", frappe.local._commera_sf_pending_bumps)

		page = self.write_page()
		self.assert_forgotten()

		self.keep_a_page()
		page.published = 0
		page.save(ignore_permissions=True)
		self.assert_forgotten()

		self.keep_a_page()
		page.delete(ignore_permissions=True)
		self.assert_forgotten()

	def test_a_draft_of_the_site_editor_leaves_the_kept_pages(self):
		page = self.draw_page(published=0)
		self.keep_a_page()
		page.page_title = "ZZ CGV, a draft"
		page.save(ignore_permissions=True)
		self.assertNotIn("shop", frappe.local._commera_sf_pending_bumps)

		page.published = 1
		page.save(ignore_permissions=True)
		self.assert_forgotten()

	def test_the_switch_and_its_undoing_forget_the_kept_pages(self):
		journal = {}
		self.name_terms(None)
		self.keep_a_page()
		with patch.object(
			migration, "get_webshop_settings", return_value=frappe._dict(checkout_cgv=self.record)
		):
			migration.run_settings(journal, [], {})
		self.assert_forgotten()

		self.keep_a_page()
		migration.undo_settings(journal)
		self.assert_forgotten()

	def test_the_pages_are_drawn_again_when_the_shop_names_other_terms(self):
		settings = frappe.get_doc("Commera Settings")
		with patch.object(terms, "forget_the_pages") as forgotten:
			settings.load_doc_before_save()
			settings.on_update()
			forgotten.assert_not_called()
			settings.set(terms.SETTING, None)
			settings.on_update()
			forgotten.assert_called_once()

	def path(self, function) -> str:
		return f"{function.__module__}.{function.__name__}"


class TestNoPageNorEmailWritesTheAddress(UnitTestCase):
	"""The address is known to one module, which says whether it answers: a page, an e-mail or a sitemap that wrote it
	by hand would lead to a 404 in a shop without terms."""

	KNOWN = frozenset(("commera_b2b/terms.py",))

	def test_only_the_rule_knows_the_address(self):
		root = Path(frappe.get_app_path("commera"))
		written = re.compile(r"terms-and-conditions|['\"/]cgv['\"/?#]")
		found = set()
		for path in root.rglob("*"):
			name = path.relative_to(root).as_posix()
			if path.suffix not in (".py", ".html", ".json", ".js", ".xml", ".md", ".txt"):
				continue
			if name.startswith(("tests/", "public/", "node_modules/")) or "/tests/" in name:
				continue
			text = path.read_text(encoding="utf-8", errors="ignore")
			if path.suffix == ".py":
				text = re.sub(r"(?m)^\s*#.*$", "", text)  # a comment leads nobody there
			if written.search(text):
				found.add(name)
		self.assertLessEqual(found, self.KNOWN)


class TestTheSwitchKeepsTheAddress(TermsCase):
	def test_the_text_of_the_old_shop_answers_at_the_same_address(self):
		old = self.make_record("ZZ Old Shop Terms", "<p>Exchanged within 14 days.</p>")
		self.name_terms(None)
		self.assertEqual(self.ask().status_code, 404)

		with patch.object(migration, "get_webshop_settings", return_value=frappe._dict(checkout_cgv=old)):
			migration.run_settings({}, [], {})
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		response = self.ask()
		self.assertEqual(response.status_code, 200)
		self.assertIn("Exchanged within 14 days.", response.get_data(as_text=True))
		self.assertIn("checkbox", frappe.render_template("templates/includes/neo_checkout_terms.html", {}))
		frappe.set_user(CUSTOMER)
		self.assertEqual(terms.get_site_sales_terms(), {"name": old, "address": ADDRESS})
