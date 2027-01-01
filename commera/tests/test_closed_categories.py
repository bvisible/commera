# //// Neoffice — added file (no upstream equivalent)
"""The address of a category this shop does not show leads, for the time being, to the category above or to the list."""

from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.website.serve import get_response
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.discovery.sitemap import SEGMENT_CONFIG, get_segment_filters
from commera.localization.routing import localize_request
from commera.sdk import catalog
from commera.search import typeahead
from commera.tests.shop_support import TRADE_SHOP, use_shop
from commera.tests.test_shop_category_tree import SwitchCase
from commera.webshop_catalog import closed_categories, listing

COLLECTION = "Commera Collection"
OTHER_SHOP = "ZZ Other Shop"


class ClosedCase(SwitchCase):
	def setUp(self):
		super().setUp()
		keeper = frappe.new_doc("User")
		keeper.update({"email": f"switch-{self.suffix}@example.com".lower(), "first_name": "Keeper"})
		keeper.send_welcome_email = 0
		keeper.append("roles", {"role": "Item Manager"})
		self.keeper = keeper.insert(ignore_permissions=True).name
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")

	def set_shown(self, group, shown):
		"""As the person who keeps the articles flips the switch in the ERP."""
		with self.set_user(self.keeper):
			doc = frappe.get_doc("Item Group", group)
			doc.show_in_website = shown
			doc.save()
		self.refresh()

	def visit(self, method="GET", path="/products", **query):
		frappe.local.request = Request(
			EnvironBuilder(path=path, query_string=query, method=method).get_environ()
		)
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		response = get_response()
		frappe.set_user("Administrator")
		return response

	def leads_to(self, **query):
		"""(status, the path, its query) of where the address leads."""
		response = self.visit(**query)
		target = urlsplit(response.headers.get("Location") or "")
		return response.status_code, target.path, {k: v[0] for k, v in parse_qs(target.query).items()}


class TestSwitchedOffCategory(ClosedCase):
	def test_it_leads_to_the_category_above_and_comes_back_when_switched_on(self):
		above = (302, "/products", {"category": self.handle_of(self.parent)})
		tents = self.handle_of(self.tents)
		self.assertEqual(self.visit(category=tents).status_code, 200)

		self.set_shown(self.tents, 0)
		self.assertEqual(self.leads_to(category=tents), above)
		self.assertEqual(self.leads_to(method="HEAD", category=tents), above)
		self.assertEqual(self.visit(category=tents).headers["Cache-Control"], "no-store")
		self.assertEqual(self.visit(category=self.handle_of(self.parent)).status_code, 200)

		self.set_shown(self.tents, 1)
		self.assertEqual(self.visit(category=tents).status_code, 200)

	def test_under_a_switched_off_parent_both_lead_to_the_list(self):
		self.set_shown(self.parent, 0)

		for group in (self.parent, self.tents):
			self.assertEqual(self.leads_to(category=self.handle_of(group)), (302, "/products", {}), group)

	def test_the_filters_of_the_closed_page_go_and_what_was_searched_stays(self):
		self.set_shown(self.tents, 0)
		tents, above = self.handle_of(self.tents), self.handle_of(self.parent)

		self.assertEqual(
			self.leads_to(category=tents, colors="Red", page="3", min="5"),
			(302, "/products", {"category": above}),
		)
		self.assertEqual(
			self.leads_to(category=tents, search="coat & hat", utm_source="mail")[2],
			{"category": above, "search": "coat & hat", "utm_source": "mail"},
		)

	def test_the_address_of_a_subcategory_follows_the_same_rule(self):
		self.set_shown(self.tents, 0)
		tents, chairs, above = (self.handle_of(g) for g in (self.tents, self.chairs, self.parent))

		self.assertEqual(self.leads_to(subcategory=tents)[2], {"category": above})
		self.assertEqual(self.leads_to(category=above, subcategory=tents)[2], {"category": above})
		self.assertEqual(self.leads_to(subcategory=f"{tents},{chairs}")[2], {"subcategory": chairs})
		self.assertEqual(self.visit(subcategory=chairs).status_code, 200)

	def test_what_is_no_closed_category_stays_as_it_was(self):
		self.set_shown(self.tents, 0)
		empty = self.make_group("Lamps", self.parent)
		lamps = frappe.get_doc({"doctype": COLLECTION, "title": empty, "enabled": 1}).insert()
		self.refresh()

		self.assertEqual(self.visit(category="no-such-category").status_code, 200)
		self.assertEqual(self.visit(category=lamps.route_slug).status_code, 200)
		self.assertEqual(self.visit().status_code, 200)

	def test_a_selection_named_as_the_category_keeps_its_page(self):
		frappe.db.set_value(COLLECTION, self.chairs_collection, listing.GROUP_FIELD, "Collection")

		self.set_shown(self.chairs, 0)

		self.assertEqual(self.visit(category=self.handle_of(self.chairs)).status_code, 200)

	def test_it_leaves_the_sitemap_the_filters_and_the_suggestions(self):
		self.assertEqual(self.surfaces(), {"sitemap", "filters", "suggestions", "collections"})

		self.set_shown(self.chairs, 0)

		self.assertEqual(self.surfaces(), set())

	def surfaces(self):
		config = SEGMENT_CONFIG["collections"]
		listed = frappe.get_all(config["doctype"], filters=get_segment_filters(config), pluck="name")
		handle = self.handle_of(self.chairs)
		shown = {
			"sitemap": self.chairs_collection in listed,
			"filters": self.get_facet(self.chairs) is not None,
			"suggestions": bool(typeahead.get_category_links([self.chairs_collection])),
			"collections": handle in [row["handle"] for row in catalog.list_collections(menu_only=False)],
		}
		return {name for name, is_shown in shown.items() if is_shown}


class TestCategoryOfAnotherShop(ClosedCase):
	"""A category is closed in a shop that sells nothing of it, and open in the one that does."""

	def reserve_the_chairs(self):
		row = {"doctype": "Commera Shop Listing", "parenttype": "Style Attribute Variant"}
		frappe.get_doc(
			{**row, "parent": self.chairs_page, "parentfield": "custom_shops", "idx": 1, "shop": OTHER_SHOP}
		).db_insert()
		self.refresh()

	def test_it_leads_to_the_category_above_in_the_shop_that_does_not_sell_it(self):
		self.reserve_the_chairs()
		chairs = self.handle_of(self.chairs)
		use_shop(self, TRADE_SHOP)

		self.assertEqual(
			self.leads_to(category=chairs), (302, "/products", {"category": self.handle_of(self.parent)})
		)
		self.assertIn(self.chairs_collection, closed_categories.get_closed_collections())

		use_shop(self, OTHER_SHOP)
		self.assertEqual(self.visit(category=chairs).status_code, 200)
		self.assertNotIn(self.chairs_collection, closed_categories.get_closed_collections())

	def test_an_empty_category_is_not_closed(self):
		self.reserve_the_chairs()
		frappe.db.set_value("Style Attribute Variant", self.chairs_page, "is_published", 0)
		self.refresh()
		use_shop(self, TRADE_SHOP)

		self.assertEqual(self.visit(category=self.handle_of(self.chairs)).status_code, 200)
