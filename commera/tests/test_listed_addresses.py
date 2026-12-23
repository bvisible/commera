# //// Neoffice — added file (no upstream equivalent)

# What the old shop lists (its four sitemaps, its /llms.txt) answers 200 at every address: an old address
# is listed where it leads, an address nothing answers is not listed.

from unittest.mock import patch
from xml.etree import ElementTree

import frappe
from frappe.utils import get_url, set_request
from frappe.website.serve import get_response
from werkzeug.wrappers import Response

from commera import listed_addresses, old_addresses
from commera.tests.test_localization import use_storefront_languages

# //// Neoffice — our M1-M5 test lives in test_webshop_catalog_migration.py (upstream owns test_webshop_migration.py).
from commera.tests.test_webshop_catalog_migration import MigrationCase

SITEMAP_NAMESPACE = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


class ListedCase(MigrationCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(old_addresses.DOCTYPE)
		self.route = f"zz-listed-{self.suffix}".lower()
		frappe.db.set_value(
			"Style Attribute Variant", self.variant.name, {"route": self.route, "is_published": 1}
		)
		set_request(method="GET", path="/sitemap_products.xml")
		frappe.local.form_dict = frappe._dict()

	def listed(self, *paths):
		return [link["loc"] for link in listed_addresses.keep_listed([{"loc": get_url(p)} for p in paths])]


class TestWhatASitemapListsAnswers(ListedCase):
	def test_an_old_address_is_listed_where_it_leads(self):
		old_addresses.remember("zz-old-group", "/products?category=zz_group")

		self.assertEqual(self.listed("/zz-old-group"), [get_url("/products?category=zz_group")])

	def test_two_old_addresses_leading_to_one_are_listed_once(self):
		old_addresses.remember("all-products", "/products")
		old_addresses.remember("shop-by-category", "/products")

		self.assertEqual(self.listed("/all-products", "/shop-by-category"), [get_url("/products")])

	def test_an_old_address_under_a_language_prefix_leads_under_the_same_prefix(self):
		use_storefront_languages(self, "en", published=("en", "fr"))
		old_addresses.remember("zz-old-group", "/products?category=zz_group")

		self.assertEqual(self.listed("/fr/zz-old-group"), [get_url("/fr/products?category=zz_group")])

	def test_a_language_the_site_answers_but_the_shop_does_not_know_is_followed_too(self):
		# the theme serves /de/x as /x for the languages of the website profile: the shop never sees the prefix
		old_addresses.remember("zz-old-group", "/products?category=zz_group")

		with patch.object(listed_addresses, "get_site_language_codes", return_value={"de"}):
			listed = self.listed(
				"/de/zz-old-group", f"/de/products/{self.route}", "/de/products/zz-no-such-page", "/de/about"
			)

		self.assertEqual(
			listed,
			[
				get_url("/de/products?category=zz_group"),
				get_url(f"/de/products/{self.route}"),
				get_url("/de/about"),
			],
		)

	def test_an_address_leading_through_an_ampersand_is_written_for_xml(self):
		old_addresses.remember("zz-old-pair", "/products?category=a&sizes=b")

		self.assertEqual(self.listed("/zz-old-pair"), [get_url("/products?category=a&amp;sizes=b")])

	def test_a_product_address_is_listed_only_when_a_live_page_has_it(self):
		listed = self.listed(f"/products/{self.route}", "/products/zz-no-such-page")

		self.assertEqual(listed, [get_url(f"/products/{self.route}")])

	def test_a_page_taken_off_is_no_longer_listed(self):
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 0)

		self.assertEqual(self.listed(f"/products/{self.route}"), [])

	def test_an_old_address_leading_to_a_page_nobody_serves_is_not_listed(self):
		old_addresses.remember("zz-old-group", "/products/zz-no-such-page")

		self.assertEqual(self.listed("/zz-old-group"), [])

	def test_every_other_address_is_left_as_it_is(self):
		paths = ["/about", "/zz-group/zz-item", "/products", "/products?brands=Canon", "/"]

		self.assertEqual(self.listed(*paths), [get_url(path) for path in paths])

	def test_an_address_of_another_site_is_not_judged(self):
		links = [{"loc": "https://example.org/products/zz-no-such-page"}]

		self.assertEqual(listed_addresses.keep_listed(links), links)

	def test_a_website_item_with_no_article_is_not_listed(self):
		gone = self.make_website_item(self.plain, published=1)
		frappe.db.set_value("Website Item", gone.name, "item_code", "ZZ-NO-SUCH-ITEM")
		kept = self.make_website_item(self.make_priced_plain_item(), published=1)

		links = listed_addresses.keep_listed(
			[
				{"loc": get_url("/zz-group/zz-gone"), "name": gone.name},
				{"loc": get_url("/zz-group/zz-kept"), "name": kept.name},
			]
		)

		self.assertEqual([link["loc"] for link in links], [get_url("/zz-group/zz-kept")])

	def test_the_languages_of_a_listed_address_follow_it(self):
		old_addresses.remember("zz-old-group", "/products?category=zz_group")
		link = {
			"loc": get_url("/zz-old-group"),
			"lastmod": "2026-12-01",
			"alternates": [
				{"hreflang": "x-default", "href": get_url("/zz-old-group")},
				{"hreflang": "fr", "href": get_url("/products/zz-no-such-page")},
			],
		}

		(kept,) = listed_addresses.keep_listed([link])

		self.assertEqual(kept["loc"], get_url("/products?category=zz_group"))
		self.assertEqual(kept["lastmod"], "2026-12-01")
		self.assertEqual(
			kept["alternates"], [{"hreflang": "x-default", "href": get_url("/products?category=zz_group")}]
		)


class TestTheSitemapPages(ListedCase):
	def serve(self, links=None, webshop=True):
		with (
			patch.object(listed_addresses, "is_webshop_installed", return_value=webshop),
			patch.object(listed_addresses, "read_shop_links", return_value=links or []),
		):
			set_request(method="GET", path="/sitemap_products.xml")
			frappe.local.form_dict = frappe._dict()
			return get_response()

	def get_locations(self, response):
		root = ElementTree.fromstring(response.get_data())
		return [loc.text for loc in root.findall("s:url/s:loc", SITEMAP_NAMESPACE)]

	def test_the_page_lists_what_answers(self):
		old_addresses.remember("zz-old-group", "/products?category=zz_group")
		links = [
			{"loc": get_url("/products/zz-no-such-page")},
			{"loc": get_url("/zz-old-group")},
			{
				"loc": get_url(f"/products/{self.route}"),
				"lastmod": "2026-12-01",
				"images": [{"loc": "x.png"}],
			},
		]

		response = self.serve(links)

		self.assertEqual(response.status_code, 200)
		self.assertIn("xml", response.mimetype)
		self.assertTrue(response.get_data(as_text=True).startswith("<?xml"))
		self.assertEqual(
			self.get_locations(response),
			[get_url("/products?category=zz_group"), get_url(f"/products/{self.route}")],
		)

	def test_a_closed_shop_lists_nothing_of_its_catalogue_and_the_website_keeps_its_pages(self):
		use_storefront_languages(self, "en", published=("en", "fr"))
		shop_pages = ["/products", "/fr/products", f"/products/{self.route}", "/products?category=zz_group"]
		site_pages = ["/", "/zz-about", "/fr/zz-about"]
		links = [{"loc": get_url(path)} for path in (*shop_pages, *site_pages)]
		for hidden, listed in ((False, [*shop_pages, *site_pages]), (True, site_pages)):
			with (
				self.subTest(hidden=hidden),
				patch.object(listed_addresses, "is_storefront_hidden", return_value=hidden),
				patch.object(listed_addresses, "is_webshop_installed", return_value=True),
				patch.object(listed_addresses, "read_shop_links", return_value=links),
			):
				kept = {
					kind: [link["loc"] for link in listed_addresses.get_sitemap_links(kind)]
					for kind in listed_addresses.SITEMAP_KINDS
				}
				self.assertEqual(kept.pop("pages"), [get_url(path) for path in listed])
				for kind, addresses in kept.items():
					self.assertEqual(len(addresses), 0 if hidden else len(links), kind)

	def test_a_site_without_the_old_shop_has_no_such_sitemap(self):
		self.assertEqual(self.serve(webshop=False).status_code, 404)


class TestTheCardOfTheOldShop(ListedCase):
	def setUp(self):
		super().setUp()
		old_addresses.remember("zz-old-group", "/products?category=zz_group")
		self.card = "\n".join(
			[
				"# Shop",
				"",
				"## Categories",
				f"- [Group]({get_url('/zz-old-group')}): 3 products",
				f"- [Gone]({get_url('/products/zz-no-such-page')})",
				f"- [Live]({get_url(f'/products/{self.route}')})",
				"- [Elsewhere](https://example.org/products/zz-no-such-page)",
				"- contact@example.ch",
				"",
			]
		)

	def test_its_links_lead_where_they_lead_now(self):
		followed = listed_addresses.follow_card_links(self.card).split("\n")

		self.assertEqual(
			followed,
			[
				"# Shop",
				"",
				"## Categories",
				f"- [Group]({get_url('/products?category=zz_group')}): 3 products",
				f"- [Live]({get_url(f'/products/{self.route}')})",
				"- [Elsewhere](https://example.org/products/zz-no-such-page)",
				"- contact@example.ch",
				"",
			],
		)

	def answer(self, path="/llms.txt", status=200):
		set_request(method="GET", path=path)
		response = Response(self.card, status=status, mimetype="text/markdown")
		listed_addresses.follow_the_card(response, frappe.local.request)
		return response

	def test_the_answer_of_llms_txt_is_followed(self):
		response = self.answer()

		self.assertIn(get_url("/products?category=zz_group"), response.get_data(as_text=True))
		self.assertNotIn(get_url("/products/zz-no-such-page"), response.get_data(as_text=True))
		self.assertEqual(response.status_code, 200)

	def test_nothing_else_is_touched(self):
		for kwargs in ({"path": "/llms-full.txt"}, {"status": 503}):
			with self.subTest(**kwargs):
				self.assertEqual(self.answer(**kwargs).get_data(as_text=True), self.card)
