# //// Neoffice — added file (no upstream equivalent)
"""The products of each shop: what the merchant reads, puts in and takes out, and what the other shops keep."""

from unittest.mock import patch

import frappe

from commera import shop as shops_module
from commera import shop_catalogue
from commera.api.admin import catalog, shop_listings, shops
from commera.tests.guest_gate_support import CUSTOMER, SALE_PRICE
from commera.tests.test_admin_shops import CLERK, MERCHANT, ShopScreenCase
from commera.webshop_catalog import shop_listing

WHOLE = "ZZ Listing Whole"
OTHER = "ZZ Listing Other"
CHOSEN = "ZZ Listing Chosen"
MINE = {WHOLE, OTHER, CHOSEN}


class ShopListingCase(ShopScreenCase):
	"""Two shops of the whole catalogue and one of chosen products, beside those the site already has."""

	def setUp(self):
		super().setUp()
		self.make_shop(WHOLE, "zz-whole.example.test")
		self.make_shop(OTHER, "zz-other.example.test")
		self.make_shop(CHOSEN, "zz-chosen.example.test", catalogue="chosen")
		self.product = self.variant.item_style

	def sold_in(self, product=None) -> set:
		product = product or self.product
		return shop_catalogue.get_sold_in([product])[product]

	def rows(self) -> list:
		filters = {"parenttype": shops_module.PAGE, "parent": self.variant.name}
		return sorted(frappe.get_all(shops_module.LISTING, filters=filters, pluck="shop"))


class TestWhereAProductIsSold(ShopListingCase):
	def test_a_product_that_names_no_shop_is_in_every_whole_catalogue(self):
		answer = shop_listings.get_product_shops(self.product)

		listed = {row["shop"]: row["listed"] for row in answer["shops"]}
		self.assertEqual((listed[WHOLE], listed[OTHER], listed[CHOSEN]), (True, True, False))
		self.assertEqual(answer["listed_in"], sum(listed.values()))
		self.assertEqual(answer["of"], len(answer["shops"]))

	def test_each_shop_says_its_own_price(self):
		self.assertEqual(self.price_in(WHOLE), (SALE_PRICE, "Public price"))
		self.assertEqual(self.price_in(CHOSEN), (None, None))

		name = self.make_list()
		shops.save_shop(OTHER, {"price_list": name})

		self.assertEqual(self.price_in(OTHER), (None, name))
		self.assertEqual(self.price_in(WHOLE), (SALE_PRICE, "Public price"))

	def test_the_window_counts_what_each_shop_has_already(self):
		shop_listings.add_products_to_shops([self.product], [CHOSEN])

		status = shop_listings.get_shop_listing_status(frappe.as_json([self.product]))

		counts = {row["shop"]: row["already_in"] for row in status["shops"]}
		self.assertEqual((status["selected"], counts[WHOLE], counts[CHOSEN]), (1, 1, 1))

	def price_in(self, shop: str) -> tuple:
		rows = shop_listings.get_product_shops(self.product)["shops"]
		row = next(row for row in rows if row["shop"] == shop)
		return row["price"], row["price_label"]

	def make_list(self) -> str:
		currency = shop_listings.MarketPrices.of(None).currency
		frappe.set_user("Administrator")
		values = {"doctype": "Price List", "price_list_name": "ZZ Listing Rates", "currency": currency}
		name = frappe.get_doc(values | {"selling": 1, "enabled": 1}).insert().name
		frappe.set_user(MERCHANT)
		return name


class TestPuttingProductsIn(ShopListingCase):
	def test_adding_to_a_chosen_shop_keeps_the_product_in_the_others(self):
		before = self.sold_in()

		answer = shop_listings.add_products_to_shops([self.product], [CHOSEN])

		self.assertEqual(answer, {"changed": 1, "unchanged": 0, "shops": [CHOSEN]})
		self.assertEqual(self.sold_in(), before | {CHOSEN})
		again = shop_listings.add_products_to_shops([self.product], [CHOSEN])
		self.assertEqual((again["changed"], again["unchanged"]), (0, 1))

	def test_taking_out_of_a_whole_catalogue_leaves_the_other_shops_alone(self):
		before = self.sold_in()

		shop_listings.remove_products_from_shops([self.product], [WHOLE])

		self.assertEqual(self.sold_in(), before - {WHOLE})
		self.assertEqual(self.rows(), sorted(before - {WHOLE}))

		shop_listings.add_products_to_shops([self.product], [WHOLE])
		self.assertEqual((self.sold_in(), self.rows()), (before, []))

	def test_the_last_shop_is_not_taken_and_nothing_is_written(self):
		self.assertRaises(frappe.ValidationError, shop_listings.set_product_shops, self.product, [])
		self.assertEqual(self.rows(), [])

		answer = shop_listings.set_product_shops(self.product, [OTHER])
		self.assertEqual((answer["listed_in"], self.rows()), (1, [OTHER]))

	def test_a_shopper_of_the_shop_reads_what_was_chosen(self):
		shop_listings.set_product_shops(self.product, [CHOSEN])

		self.assertEqual(self.sold_to_a_shopper_of(CHOSEN), [self.variant.name])
		self.assertEqual(self.sold_to_a_shopper_of(WHOLE), [])

	def test_a_size_stands_for_its_product(self):
		shop_listings.set_product_shops(self.size_item_codes[0], [OTHER])

		self.assertEqual(self.sold_in(), {OTHER})

	def test_what_does_not_exist_is_refused(self):
		for codes, names in (
			([], [WHOLE]),
			(["ZZ no such product"], [WHOLE]),
			([self.product], []),
			([self.product], ["ZZ no such shop"]),
			("not a list", [WHOLE]),
			([self.product], '{"shop": 1}'),
		):
			with self.subTest(names=names, codes=codes):
				self.assertRaises(frappe.ValidationError, shop_listings.add_products_to_shops, codes, names)

	def test_too_many_products_at_once_are_refused(self):
		with patch.object(shop_listings, "MAX_PRODUCTS", 1):
			shop_listings.add_products_to_shops([self.product], [CHOSEN])
			self.assertRaises(
				frappe.ValidationError,
				shop_listings.add_products_to_shops,
				[self.product, *self.size_item_codes],
				[CHOSEN],
			)

	def test_a_product_without_a_page_is_refused(self):
		template = frappe.get_doc("Item", self.product)
		item = {"doctype": "Item", "item_code": "ZZ Listing No Page", "item_group": template.item_group}
		frappe.get_doc(item | {"stock_uom": template.stock_uom}).insert(ignore_permissions=True)
		frappe.db.delete(shops_module.PAGE, {"item_style": "ZZ Listing No Page"})

		self.assertRaises(
			frappe.ValidationError, shop_listings.set_product_shops, "ZZ Listing No Page", [WHOLE]
		)

	def test_the_last_shop_is_not_taken_when_every_shop_is_chosen(self):
		only_chosen = [frappe._dict(name=CHOSEN, title=CHOSEN, only_listed=1)]
		self.assertRaises(frappe.ValidationError, shop_catalogue.to_rows, set(), only_chosen, self.product)

	def sold_to_a_shopper_of(self, shop: str) -> list:
		profile = frappe.db.get_value("Website Profile", shop, ["name", "is_default"], as_dict=True)
		frappe.local.website_profile_doc = profile
		self.addCleanup(setattr, frappe.local, "website_profile_doc", None)
		return shops_module.sold_pages([self.variant.name])


class TestTheWholeCatalogue(ShopListingCase):
	LATER = "ZZ Listing Later"

	def test_a_new_whole_catalogue_takes_what_every_other_one_sells(self):
		shop_listings.add_products_to_shops([self.product], [CHOSEN])
		self.assertIn(CHOSEN, self.rows())

		self.make_shop(self.LATER, "zz-later.example.test")

		self.assertIn(self.LATER, self.sold_in())

	def test_a_new_whole_catalogue_leaves_what_is_kept_to_a_shop(self):
		shop_listings.set_product_shops(self.product, [OTHER])

		self.make_shop(self.LATER, "zz-later.example.test")

		self.assertEqual(self.sold_in(), {OTHER})

	def test_a_product_kept_to_every_other_shop_stays_kept(self):
		"""Kept to the shops of the whole catalogue but one: that one, sent away and back, does not get it."""
		shop_listings.remove_products_from_shops([self.product], [OTHER])
		kept = self.sold_in()

		shops.save_shop(OTHER, {"catalogue": "chosen"})
		shops.save_shop(OTHER, {"catalogue": "all"})

		self.assertEqual((self.sold_in(), self.rows()), (kept, sorted(kept)))

	def test_a_first_whole_catalogue_takes_no_product_kept_to_a_shop(self):
		rows = [frappe._dict(name=WHOLE, only_listed=0), frappe._dict(name=CHOSEN, only_listed=1)]
		shop_listings.set_product_shops(self.product, [CHOSEN])

		with patch.object(shop_catalogue, "get_shops", return_value=rows):
			shop_catalogue.take_whole_catalogue(WHOLE)

		self.assertEqual(self.rows(), [CHOSEN])

	def test_a_chosen_shop_that_takes_the_whole_catalogue(self):
		self.assertNotIn(CHOSEN, self.sold_in())
		shop_listings.add_products_to_shops([self.product], [CHOSEN])
		before = self.sold_in()

		shops.save_shop(CHOSEN, {"catalogue": "all"})

		self.assertEqual((self.sold_in(), self.rows()), (before, sorted(before)))
		shop_listings.remove_products_from_shops([self.product], [WHOLE])
		shop_listings.add_products_to_shops([self.product], [WHOLE])
		self.assertEqual(self.rows(), [])

	def test_the_last_whole_catalogue_is_not_given_up(self):
		rows = [frappe._dict(name=WHOLE, only_listed=0), frappe._dict(name=CHOSEN, only_listed=1)]
		with patch.object(shop_catalogue, "get_shops", return_value=rows):
			self.assertRaises(frappe.ValidationError, shops.save_shop, WHOLE, {"catalogue": "chosen"})
		self.assertEqual(shops.get_shop(WHOLE)["catalogue"], "all")

		self.assertEqual(shops.save_shop(WHOLE, {"catalogue": "chosen"})["catalogue"], "chosen")
		self.assertNotIn(WHOLE, self.sold_in())

	def test_a_shop_that_is_offline_does_not_stand_in_for_one_that_sells(self):
		def shops_with(online: bool) -> list:
			mine = frappe._dict(name=WHOLE, only_listed=0, online=True)
			return [mine, frappe._dict(name=OTHER, only_listed=0, online=online)]

		with patch.object(shop_catalogue, "get_shops", return_value=shops_with(online=False)):
			self.assertRaises(frappe.ValidationError, shop_catalogue.refuse_an_empty_catalogue, WHOLE)
		with patch.object(shop_catalogue, "get_shops", return_value=shops_with(online=True)):
			shop_catalogue.refuse_an_empty_catalogue(WHOLE)

	def test_a_new_colour_is_sold_where_its_product_is(self):
		shop_listings.set_product_shops(self.product, [CHOSEN])
		frappe.set_user("Administrator")

		page = frappe.copy_doc(frappe.get_doc(shops_module.PAGE, self.variant.name))
		page.update({"attribute_value": "ZZ Other Colour", "route": None, "sizes": [], "custom_shops": []})
		page.insert()

		self.assertEqual([row.shop for row in page.custom_shops], [CHOSEN])


class TestWhatTheOldShopSays(ShopListingCase):
	def test_a_product_it_does_not_know_keeps_its_shops(self):
		shop_listings.set_product_shops(self.product, [CHOSEN])
		with (
			patch.object(shop_listing, "has_source", return_value=True),
			patch.object(shop_listing, "get_items", return_value=[]),
		):
			self.assertEqual(shop_listing.sync_products([self.product]), 0)

		self.assertEqual(self.rows(), [CHOSEN])

	def test_its_items_say_the_same_as_the_pages(self):
		if not shop_listing.has_source():
			self.skipTest("no webshop Website Item with shops on this site")
		item = frappe.get_doc({"doctype": "Website Item", "item_code": self.product, "published": 1})
		item.web_item_name = item.name = "ZZ-LISTING-ITEM"
		item.db_insert()

		shop_listings.set_product_shops(self.product, [OTHER])

		self.assertEqual(shop_listing.get_listed_shops(self.product), [OTHER])
		self.assertEqual((shop_listing.sync_products([self.product]), self.rows()), (0, [OTHER]))

	def test_an_item_born_later_opens_the_product_to_no_other_shop(self):
		if not shop_listing.has_source():
			self.skipTest("no webshop Website Item with shops on this site")
		shop_listings.set_product_shops(self.product, [CHOSEN])
		item = frappe.get_doc({"doctype": "Website Item", "item_code": self.size_item_codes[0]})

		item.run_method("before_insert")

		self.assertEqual([row.website_profile for row in item.neo_website_profiles], [CHOSEN])


class TestTheProductList(ShopListingCase):
	def test_the_list_names_and_filters_the_shops(self):
		shop_listings.set_product_shops(self.product, [CHOSEN])

		chosen = catalog.get_products(shop=CHOSEN)
		self.assertEqual([row["name"] for row in chosen["products"]], [self.product])
		self.assertEqual([row["shop"] for row in chosen["products"][0]["shops"]], [CHOSEN])
		whole = catalog.get_products(shop=WHOLE, page_length=500)
		self.assertNotIn(self.product, [row["name"] for row in whole["products"]])
		self.assertRaises(frappe.ValidationError, catalog.get_products, shop="ZZ no such shop")

	def test_a_filter_on_a_total_keeps_the_shop(self):
		shop_listings.set_product_shops(self.product, [CHOSEN])

		found = catalog.get_products(shop=CHOSEN, sort_by="price")

		self.assertEqual((found["total"], found["products"][0]["name"]), (1, self.product))

	def test_the_short_titles_leave_out_the_words_they_share(self):
		def short(*titles):
			rows = [frappe._dict(name=title, title=title) for title in titles]
			return list(shop_catalogue.get_short_titles(rows).values())

		self.assertEqual(short("Maison Blanche", "Maison Rouge"), ["Blanche", "Rouge"])
		self.assertEqual(short("Maison", "Maison Pro"), ["Maison", "Maison Pro"])
		self.assertEqual(short("Atelier"), ["Atelier"])
		self.assertEqual(short("Atelier", "Maison"), ["Atelier", "Maison"])


class TestWhoPutsProductsIn(ShopListingCase):
	def test_a_commera_user_reads_and_a_buyer_does_neither(self):
		writes = (
			lambda: shop_listings.set_product_shops(self.product, [WHOLE]),
			lambda: shop_listings.add_products_to_shops([self.product], [CHOSEN]),
			lambda: shop_listings.remove_products_from_shops([self.product], [WHOLE]),
		)
		reads = (
			lambda: shop_listings.get_product_shops(self.product),
			lambda: shop_listings.get_shop_listing_status([self.product]),
		)
		frappe.set_user(CLERK)
		self.assertEqual(reads[0]()["item_code"], self.product)
		for call in writes:
			self.assertRaises(frappe.PermissionError, call)

		frappe.set_user(CUSTOMER)
		for call in reads + writes:
			self.assertRaises(frappe.PermissionError, call)
