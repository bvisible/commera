# //// Neoffice — added file (no upstream equivalent): what a seller sets for Google on the product's page is what the shop's page
# //// and its Shopping feed say, and the Website Item the product follows never puts the former words back.

import secrets
from unittest.mock import patch

import frappe

from commera import merchant_feed_rules, old_addresses
from commera.api.admin.catalog import get_product
from commera.api.admin.product_sheet import save_product_sheet
from commera.discovery.seo import get_gtins, is_gtin
from commera.tests.test_admin_product_sheet import COLOURS, ProductSheetCase


def make_ean() -> str:
	"""A valid one of the numbers kept for a shop's own use: no product has it."""
	digits = "20" + str(secrets.randbelow(10**10)).zfill(10)
	return next(digits + str(last) for last in range(10) if is_gtin(digits + str(last)))


class ProductGoogleCase(ProductSheetCase):
	def google(self, item_code):
		return get_product(item_code)["google"]

	def save_page(self, item_code, position=0, **changes):
		pages = self.google(item_code)["google_pages"]
		pages[position].update(changes)
		save_product_sheet(item_code, {"google_pages": pages})

	def stored(self, page, field):
		return frappe.db.get_value("Style Attribute Variant", page, field)


class TestWhatGoogleShowsOfThePage(ProductGoogleCase):
	def test_the_texts_are_those_of_the_page_and_stay_when_the_website_item_changes(self):
		item_code = self.online()
		self.write_on_website_item(item_code, seo_title="The former title", seo_description="The former text")
		self.follow(item_code)
		self.assertEqual(self.google(item_code)["google_pages"][0]["title"], "The former title")

		self.save_page(item_code, title=" A blown glass carafe ", description="One litre, with its cork.")
		self.follow(item_code)

		page = self.page_of(item_code)
		self.assertEqual(self.stored(page, "meta_title"), "A blown glass carafe")
		self.assertEqual(self.stored(page, "meta_description"), "One litre, with its cork.")

	def test_an_emptied_text_does_not_come_back(self):
		item_code = self.online()
		self.write_on_website_item(item_code, seo_title="The former title")
		self.follow(item_code)

		self.save_page(item_code, title="")
		self.follow(item_code)

		self.assertFalse(self.stored(self.page_of(item_code), "meta_title"))

	def test_each_colour_keeps_its_own_texts(self):
		item_code = self.online(options=COLOURS)
		names = [page["name"] for page in self.google(item_code)["google_pages"]]
		self.assertEqual(len(names), 2)

		self.save_page(item_code, 0, title="The black one")
		self.save_page(item_code, 1, title="The white one")
		self.follow(item_code)

		self.assertEqual(
			[self.stored(name, "meta_title") for name in names], ["The black one", "The white one"]
		)

	def test_the_former_address_leads_to_the_new_one(self):
		item_code = self.online()
		former = self.google(item_code)["google_pages"][0]["route"]
		mark = frappe.generate_hash(length=6)

		self.save_page(item_code, route=f"/products/Carafe Soufflée_{mark}")
		self.follow(item_code)

		page = self.google(item_code)["google_pages"][0]
		self.assertEqual(page["route"], f"carafe-soufflée-{mark}")
		self.assertEqual(
			old_addresses.get_recorded(f"products/{former}"), f"/products/carafe-soufflée-{mark}"
		)
		website_item = frappe.db.get_value("Website Item", {"item_code": item_code}, "route")
		self.assertEqual(website_item, f"products/carafe-soufflée-{mark}")

	def test_an_address_of_the_old_shop_stays_when_only_a_title_is_written(self):
		item_code = self.online()
		page, address = self.page_of(item_code), f"lamps/{frappe.generate_hash(length=8)}"
		frappe.db.set_value("Style Attribute Variant", page, "route", address)

		self.save_page(item_code, title="A desk lamp")

		self.assertEqual(self.stored(page, "meta_title"), "A desk lamp")
		self.assertEqual(self.stored(page, "route"), address)
		self.assertFalse(old_addresses.get_recorded(f"products/{address}"))

	def test_an_address_taken_or_empty_is_refused(self):
		first, second = self.online(), self.online()
		taken = self.google(first)["google_pages"][0]["route"]

		with self.assertRaises(frappe.ValidationError):
			self.save_page(second, route=taken)
		with self.assertRaises(frappe.ValidationError):
			self.save_page(second, route=" / ")

	def test_a_page_hidden_from_google_stays_on_sale(self):
		item_code = self.online()

		self.save_page(item_code, hidden=True)
		self.follow(item_code)

		page = self.page_of(item_code)
		self.assertEqual((self.stored(page, "noindex"), self.stored(page, "is_published")), (1, 1))
		self.save_page(item_code, hidden=False)
		self.assertEqual(self.stored(page, "noindex"), 0)

	def test_the_page_of_another_product_is_refused(self):
		first, second = self.add(price=5), self.add(price=5)
		pages = self.google(first)["google_pages"]

		with self.assertRaises(frappe.DoesNotExistError):
			save_product_sheet(second, {"google_pages": pages})


class TestWhatTheShoppingFeedTakes(ProductGoogleCase):
	def test_a_product_kept_out_stays_out_until_it_is_put_back(self):
		item_code = self.online(options=COLOURS)
		codes = [row["item_code"] for row in self.google(item_code)["barcodes"]]

		save_product_sheet(item_code, {"kept_out_of_google": True})
		self.follow(item_code)
		self.assertEqual(merchant_feed_rules.get_excluded_items(codes), set(codes))
		self.assertTrue(self.sheet(item_code)["kept_out_of_google"])

		save_product_sheet(item_code, {"kept_out_of_google": False})
		self.follow(item_code)
		self.assertEqual(merchant_feed_rules.get_excluded_items([item_code, *codes]), set())

	def test_a_barcode_is_checked_and_replaces_the_former_one_only(self):
		item_code = self.online()
		frappe.set_user("Administrator")
		item = frappe.get_doc("Item", item_code)
		item.append("barcodes", {"barcode": f"SHELF-{item_code}"[:40]})
		item.save()
		self.as_merchant()

		for barcode in (make_ean(), make_ean()):
			save_product_sheet(item_code, {"barcodes": [{"item_code": item_code, "barcode": barcode}]})
			self.assertEqual(
				self.google(item_code)["barcodes"], [{"item_code": item_code, "barcode": barcode}]
			)
			self.assertEqual(get_gtins([item_code]), {item_code: barcode})
		with self.assertRaises(frappe.ValidationError):
			save_product_sheet(
				item_code, {"barcodes": [{"item_code": item_code, "barcode": "7612345678901"}]}
			)

		save_product_sheet(item_code, {"barcodes": [{"item_code": item_code, "barcode": ""}]})
		kept = frappe.get_all("Item Barcode", filters={"parent": item_code}, pluck="barcode")
		self.assertEqual(kept, [f"SHELF-{item_code}"[:40]])

	def test_each_variant_has_its_barcode(self):
		item_code = self.online(options=COLOURS)
		rows = self.google(item_code)["barcodes"]
		rows[1]["barcode"] = barcode = make_ean()

		save_product_sheet(item_code, {"barcodes": rows})

		self.assertEqual(get_gtins([row["item_code"] for row in rows]), {rows[1]["item_code"]: barcode})

	def test_the_barcode_of_another_product_is_refused(self):
		first, second = self.add(price=5), self.add(price=5)

		with self.assertRaises(frappe.DoesNotExistError):
			save_product_sheet(second, {"barcodes": [{"item_code": first, "barcode": make_ean()}]})


class TestWhatThePageStillLacks(ProductGoogleCase):
	def missing(self, item_code):
		return self.google(item_code)["missing"]

	def test_a_point_leaves_the_list_once_it_is_filled(self):
		item_code = self.online()
		self.use_feed(on=True)
		self.assertLessEqual({"photo", "barcode", "google_category"}, set(self.missing(item_code)))

		save_product_sheet(
			item_code,
			{
				"google_category": "Home & Garden > Kitchen & Dining",
				"barcodes": [{**row, "barcode": make_ean()} for row in self.google(item_code)["barcodes"]],
			},
		)

		self.assertFalse({"barcode", "google_category"} & set(self.missing(item_code)))
		self.assertIn("photo", self.missing(item_code))

	def test_google_asks_nothing_of_a_product_it_does_not_get(self):
		item_code = self.online()
		self.use_feed(on=True)

		save_product_sheet(item_code, {"kept_out_of_google": 1})

		self.assertFalse({"barcode", "google_category"} & set(self.missing(item_code)))

	def test_a_shop_that_sends_no_used_unit_says_it_of_a_used_one(self):
		new, used = self.online(), self.online()
		save_product_sheet(used, {"condition": "Second-hand"})
		self.use_feed(on=True, second_hand=False)

		self.assertEqual(
			[self.google(code)["feed"]["leaves_used_out"] for code in (new, used)], [False, True]
		)

	def use_feed(self, **chosen):
		settings = {"on": False, "token": "", "second_hand": True, **chosen}
		feed = patch.object(merchant_feed_rules, "get_settings", return_value=settings)
		feed.start()
		self.addCleanup(feed.stop)
