# //// Neoffice — added file (no upstream equivalent)
"""The products a merchant ticks: what each still lacks, one action on all of them, and the report that says what was
done and what stays aside. Played by the shop's admin, who is no System Manager."""

import base64
import os
from unittest.mock import patch

import frappe

from commera import google_taxonomy, shop_catalogue
from commera.api.admin import bulk_products, catalog
from commera.catalog import bulk_prices
from commera.catalog import bulk_products as jobs
from commera.tests.guest_gate_support import CUSTOMER, PRICE, PRODUCT, SALE_PRICE
from commera.tests.shop_sheet_support import read
from commera.tests.test_admin_shops import CLERK, MERCHANT
from commera.tests.test_completeness import ProductsCase

WHOLE = "ZZ Bulk Whole"
CHOSEN = "ZZ Bulk Chosen"
GOOGLE_LIST = {"436": "Furniture", "443": "Furniture > Chairs", "536": "Home & Garden"}
GOOGLE_SHOWN = {"436": "Furniture", "443": "Furniture \u203a Chairs"}


class BulkCase(ProductsCase):
	def do(self, action: str, products=None, **values) -> dict:
		"""Ask for the action as the screen does, then do the worker's part in this transaction."""
		queued = {}
		with patch.object(jobs.frappe, "enqueue", lambda method, **asked: queued.update(asked)):
			answer = bulk_products.start(action, products, values)
		self.assertEqual(answer["status"], "queued")
		self.work(queued)
		return bulk_products.get_status(answer["job"])

	def work(self, queued: dict):
		with patch.object(frappe.db, "commit", lambda: None), patch.object(jobs, "start_fresh", lambda: None):
			jobs.run(queued["report"], queued["products"], queued["values"], queued["language"])

	def is_online(self, product: str) -> bool:
		return bool(jobs.get_online_pages(product))

	def rates(self, product: str) -> set:
		"""What the shop's two price lists hold: an ERP may price a new item in a list of its own as well."""
		filters = {
			"item_code": ["in", catalog.get_size_item_codes(product)],
			"price_list": ["in", [self.default_price_list, self.sale_price_list]],
		}
		fields = ["price_list", "price_list_rate"]
		return {
			tuple(row) for row in frappe.get_all("Item Price", filters=filters, fields=fields, as_list=True)
		}

	def names(self, rows: list) -> list:
		return [row["item"] for row in rows]


class TestPublishing(BulkCase):
	def test_the_window_says_what_goes_what_stays_and_why(self):
		self.use_feed(on=True)
		answer = bulk_products.preview_publish([self.online, self.ready, self.unpriced])

		self.assertEqual((answer["selected"], answer["ready"]), (3, 2))
		self.assertEqual([(row["item"], row["fix"]) for row in answer["aside"]], [(self.unpriced, "price")])
		self.assertIn("price", answer["aside"][0]["reason"])
		self.assertEqual((answer["to_complete"], answer["for_google"]), (2, True))
		self.assertFalse(self.is_online(self.ready))

	def test_the_ready_ones_go_online_and_the_other_does_not_stop_them(self):
		report = self.do("publish", [self.unpriced, self.ready, self.online])

		self.assertEqual((report["status"], report["seen"], report["total"]), ("done", 3, 3))
		self.assertEqual((report["changed"], report["unchanged"]), (1, 1))
		self.assertEqual(self.names(report["aside"]), [self.unpriced])
		self.assertTrue(self.is_online(self.ready))
		self.assertFalse(self.is_online(self.unpriced))

	def test_an_archived_product_stays_aside(self):
		catalog.update_product(self.ready, disabled=1)

		self.assertEqual(self.names(bulk_products.preview_publish([self.ready])["aside"]), [self.ready])
		self.assertEqual(self.names(self.do("publish", [self.ready])["aside"]), [self.ready])
		self.assertFalse(self.is_online(self.ready))

	def test_the_shops_ticked_are_written_with_the_publication_or_not_at_all(self):
		self.make_shop(WHOLE, "zz-bulk-whole.example.test")
		self.make_shop(CHOSEN, "zz-bulk-chosen.example.test", catalogue="chosen")
		before = shop_catalogue.get_sold_in([self.ready, self.unpriced])

		self.do("publish", [self.ready, self.unpriced], add_shops=[CHOSEN], remove_shops=[WHOLE])

		after = shop_catalogue.get_sold_in([self.ready, self.unpriced])
		self.assertEqual(after[self.ready], (before[self.ready] | {CHOSEN}) - {WHOLE})
		self.assertEqual(after[self.unpriced], before[self.unpriced])

	def test_unpublishing_takes_off_the_ones_that_are_online(self):
		report = self.do("unpublish", [self.online, self.ready])

		self.assertEqual((report["changed"], report["unchanged"]), (1, 1))
		self.assertFalse(self.is_online(self.online))

	def test_a_failure_nobody_expected_leaves_that_product_alone(self):
		publish = jobs.save_product_published

		def fail_on_the_first(product, state):
			publish(product, state)
			if product == self.ready:
				raise RuntimeError("no such luck")
			return publish(product, state)

		other = self.make_product("ZZ Bulk Other", price=5)
		with patch.object(jobs, "save_product_published", fail_on_the_first):
			report = self.do("publish", [self.ready, other])

		self.assertEqual(self.names(report["aside"]), [self.ready])
		self.assertNotIn("luck", report["aside"][0]["reason"])
		self.assertEqual((self.is_online(self.ready), self.is_online(other)), (False, True))


class TestFiling(BulkCase):
	def test_a_category(self):
		frappe.set_user("Administrator")
		self.suffix += "-other"
		group = self.make_item_group()
		frappe.set_user(MERCHANT)

		report = self.do("category", [self.ready, self.online], category=group)

		self.assertEqual(report["changed"], 2)
		self.assertEqual(frappe.db.get_value("Item", self.ready, "item_group"), group)
		self.assertRaises(
			frappe.ValidationError, bulk_products.start, "category", [self.ready], {"category": "ZZ none"}
		)

	def test_a_brand_and_its_removal(self):
		if not frappe.db.exists("Brand", "ZZ Bulk Brand"):
			frappe.get_doc({"doctype": "Brand", "brand": "ZZ Bulk Brand"}).insert(ignore_permissions=True)

		self.assertIn("ZZ Bulk Brand", bulk_products.get_brand_choices("ZZ Bulk"))
		self.assertEqual(self.do("brand", [self.ready], brand="ZZ Bulk Brand")["changed"], 1)
		self.assertEqual(frappe.db.get_value("Item", self.ready, "brand"), "ZZ Bulk Brand")
		self.assertEqual(self.do("brand", [self.ready], brand="ZZ Bulk Brand")["unchanged"], 1)
		self.do("brand", [self.ready], brand="")
		self.assertFalse(frappe.db.get_value("Item", self.ready, "brand"))
		self.assertRaises(
			frappe.DoesNotExistError, bulk_products.start, "brand", [self.ready], {"brand": "ZZ none"}
		)

	def google_choices(self, text) -> dict:
		with patch.object(google_taxonomy, "get_categories", return_value=GOOGLE_LIST):
			return {row["value"]: row["label"] for row in bulk_products.get_google_category_choices(text)}

	def test_the_categories_of_google_are_offered_after_those_the_shop_uses(self):
		self.do("google_category", [self.ready], google_category="Furniture > ZZ Own")

		self.assertEqual(
			list(self.google_choices("furniture").items())[-3:],
			[("Furniture > ZZ Own", "Furniture \u203a ZZ Own"), *list(GOOGLE_SHOWN.items())],
		)
		self.assertEqual(self.google_choices("furniture chairs"), {"443": GOOGLE_SHOWN["443"]})

	def test_a_number_google_does_not_know_is_refused_only_once_its_list_is_read(self):
		values = {"google_category": "999999"}
		with patch.object(google_taxonomy, "get_categories", return_value=GOOGLE_LIST):
			self.assertRaises(
				frappe.ValidationError, bulk_products.start, "google_category", [self.ready], values
			)
		with patch.object(google_taxonomy, "get_categories", return_value={}):
			self.assertEqual(self.do("google_category", [self.ready], **values)["changed"], 1)

	def test_google(self):
		self.do("google_category", [self.ready], google_category=" Home &  Garden > Kitchen ")
		self.do("google_shopping", [self.ready], sent=0)

		written = read(self.ready, "google_product_category", "exclude_from_google_shopping")
		self.assertEqual(written, ("Home & Garden > Kitchen", 1))
		self.assertIn("Home & Garden > Kitchen", self.google_choices("garden"))
		self.do("google_shopping", [self.ready], sent=1)
		self.assertFalse(read(self.ready, "exclude_from_google_shopping"))


class TestPrices(BulkCase):
	def preview(self, mode, value, *products) -> dict:
		return bulk_products.preview_prices(list(products or [self.online]), mode, value)

	def test_the_preview_shows_every_price_and_writes_none(self):
		before = self.rates(self.online)

		answer = self.preview("raise", 10, self.online, self.unpriced)

		row = answer["products"][0]
		self.assertEqual(
			(row["before"], row["after"]), ([SALE_PRICE] * 2, [bulk_prices.to_cash(SALE_PRICE * 1.1)] * 2)
		)
		self.assertEqual(self.names(answer["aside"]), [self.unpriced])
		self.assertEqual(self.rates(self.online), before)

	def test_a_percentage_moves_the_price_and_the_crossed_out_one(self):
		report = self.do("price", preview=self.preview("lower", 25)["preview"])

		self.assertEqual((report["changed"], report["aside"]), (1, []))
		self.assertEqual(
			self.rates(self.online),
			{
				(self.default_price_list, bulk_prices.to_cash(PRICE * 0.75)),
				(self.sale_price_list, bulk_prices.to_cash(SALE_PRICE * 0.75)),
			},
		)

	def test_a_price_is_what_the_shopper_pays_and_the_crossed_out_one_goes(self):
		answer = self.preview("set", 33, self.online, self.unpriced)
		self.assertEqual([row["loses_discount"] for row in answer["products"]], [True, False])

		self.do("price", preview=answer["preview"])

		self.assertEqual(
			self.rates(self.online), {(self.default_price_list, 33.0), (self.sale_price_list, 33.0)}
		)
		self.assertEqual(self.rates(self.unpriced), {(self.default_price_list, 33.0)})

	def test_a_preview_is_written_once(self):
		name = self.preview("raise", 10)["preview"]
		self.do("price", preview=name)
		after = self.rates(self.online)

		self.assertRaises(frappe.ValidationError, bulk_products.start, "price", None, {"preview": name})
		self.assertEqual(self.rates(self.online), after)

	def test_a_preview_and_a_report_outlive_a_clearing_of_the_cache(self):
		"""Frappe clears the whole cache of a site for a renamed customer or a role changed: nothing a merchant sees."""
		preview = self.preview("raise", 10)["preview"]
		frappe.clear_cache()

		report = self.do("price", preview=preview)
		self.assertEqual((report["status"], report["changed"]), ("done", 1))

		frappe.clear_cache()
		self.assertEqual(bulk_products.get_status(report["job"])["changed"], 1)

	def test_a_price_changed_since_the_preview_is_left_alone(self):
		answer = self.preview("raise", 10, self.online, self.ready)
		catalog.save_all_variant_values(self.online, default_rate=PRICE + 7, sale_rate=SALE_PRICE)
		before = self.rates(self.online)

		report = self.do("price", preview=answer["preview"])

		self.assertEqual((report["changed"], self.names(report["aside"])), (1, [self.online]))
		self.assertEqual(self.rates(self.online), before)
		self.assertEqual(self.rates(self.ready), {(self.default_price_list, 44.0)})

	def test_a_discount_born_since_the_preview_leaves_the_product_alone(self):
		answer = self.preview("set", 33, self.ready)
		catalog.save_all_variant_values(self.ready, default_rate=40, sale_rate=20)

		report = self.do("price", preview=answer["preview"])

		self.assertEqual((report["changed"], self.names(report["aside"])), (0, [self.ready]))
		self.assertEqual(
			self.rates(self.ready), {(self.default_price_list, 40.0), (self.sale_price_list, 20.0)}
		)

	def test_a_price_that_would_not_change_is_compared_too(self):
		catalog.save_all_variant_values(self.ready, default_rate=33, sale_rate=20)
		answer = self.preview("set", 33, self.ready)
		catalog.save_all_variant_values(self.ready, default_rate=30, sale_rate=20)

		report = self.do("price", preview=answer["preview"])

		self.assertEqual(self.names(report["aside"]), [self.ready])
		self.assertEqual(
			self.rates(self.ready), {(self.default_price_list, 30.0), (self.sale_price_list, 20.0)}
		)

	def test_a_stopped_change_goes_on_without_raising_twice(self):
		answer = self.preview("raise", 10, self.ready, self.online)
		queued = []
		with patch.object(jobs.frappe, "enqueue", lambda method, **asked: queued.append(asked)):
			job = bulk_products.start("price", None, {"preview": answer["preview"]})["job"]
			# The worker dies once the first product is written, before it is counted.
			first = queued[0] | {"products": queued[0]["products"][:1]}
			with patch.object(jobs, "save_status", lambda report: None):
				self.work(first)
			with patch.object(jobs, "get_job_status", return_value=None):
				self.assertEqual(bulk_products.get_status(job)["status"], "stopped")
				again = bulk_products.resume(job)
				self.assertRaises(frappe.ValidationError, bulk_products.resume, job)
		self.work(queued[1])

		report = bulk_products.get_status(again["job"])
		self.assertEqual((report["status"], report["seen"], report["total"]), ("done", 2, 2))
		self.assertEqual(self.rates(self.ready), {(self.default_price_list, 44.0)})
		self.assertIn((self.sale_price_list, bulk_prices.to_cash(SALE_PRICE * 1.1)), self.rates(self.online))

	def test_a_price_that_ends_on_a_day_is_left_to_its_page(self):
		codes = catalog.get_size_item_codes(self.ready)
		filters = {"item_code": ["in", codes], "price_list": self.default_price_list}
		rows = frappe.get_all("Item Price", filters=filters, pluck="name")
		frappe.db.set_value(
			"Item Price", rows[0], "valid_upto", frappe.utils.add_days(frappe.utils.nowdate(), 9)
		)

		answer = self.preview("raise", 10, self.ready)

		self.assertEqual((answer["preview"], self.names(answer["aside"])), (None, [self.ready]))

	def test_a_product_sold_by_another_unit_than_its_price_is_left_to_its_page(self):
		codes = catalog.get_size_item_codes(self.ready)
		with patch.object(bulk_prices, "get_sales_units", return_value={code: "Box" for code in codes}):
			self.assertEqual(self.names(self.preview("raise", 10, self.ready)["products"]), [self.ready])
		codes = catalog.get_size_item_codes(self.unpriced)
		with patch.object(bulk_prices, "get_sales_units", return_value={code: "Box" for code in codes}):
			self.assertEqual(self.names(self.preview("set", 10, self.unpriced)["aside"]), [self.unpriced])

	def test_a_small_raise_never_lowers_a_price(self):
		with patch.object(bulk_prices, "to_cash", lambda amount: 1.05):
			self.assertEqual(bulk_prices.get_change("raise", 1)({"list": 1.06}, "list"), {"list": 1.06})
			self.assertEqual(bulk_prices.get_change("lower", 1)({"list": 1.04}, "list"), {"list": 1.04})

	def test_the_crossed_out_price_is_shown_too(self):
		row = self.preview("raise", 10)["products"][0]

		self.assertEqual(row["crossed_before"], [PRICE] * 2)
		self.assertEqual(row["crossed_after"], [bulk_prices.to_cash(PRICE * 1.1)] * 2)

	def test_a_failure_after_the_commit_does_not_call_the_product_refused(self):
		ran = []

		def commit():
			frappe.db.after_commit.run()

		def fails():
			raise frappe.ValidationError("queue full")

		with patch.object(frappe.db, "commit", commit), patch.object(frappe, "log_error"):
			frappe.db.after_commit.reset()
			frappe.db.after_commit.add(fails)
			frappe.db.after_commit.add(lambda: ran.append(True))
			jobs.keep()

		self.assertEqual(ran, [True])

	def test_another_person_does_not_write_my_preview(self):
		name = self.preview("raise", 10)["preview"]
		frappe.set_user("Administrator")

		self.assertRaises(frappe.ValidationError, bulk_products.start, "price", None, {"preview": name})

	def test_a_price_on_request_keeps_none(self):
		with patch.object(bulk_prices, "get_on_request_item_codes", lambda codes: set(codes)):
			answer = self.preview("set", 33)

		self.assertEqual((answer["preview"], self.names(answer["aside"])), (None, [self.online]))

	def test_what_makes_no_price_is_refused(self):
		for mode, value in (
			("set", 0),
			("set", -4),
			("set", "nan"),
			("set", "12,5"),
			("raise", "2,5"),
			("raise", 0),
			("lower", 100),
			("raise", 501),
			("half", 5),
		):
			with self.subTest(mode=mode, value=value):
				self.assertRaises(frappe.ValidationError, self.preview, mode, value)

	def test_the_amounts_fall_on_the_coins_of_the_currency(self):
		for coin, amount, expected in (
			(0.05, 21.37, 21.35),
			(0.05, 21.38, 21.4),
			(0.01, 21.374, 21.37),
			(0, 21.376, 21.38),
		):
			with (
				self.subTest(coin=coin, amount=amount),
				patch.object(bulk_prices, "get_store_currency", return_value="CHF"),
				patch.object(bulk_prices.frappe, "get_cached_value", return_value=coin),
			):
				self.assertEqual(bulk_prices.to_cash(amount), expected)


class TestWhoMay(BulkCase):
	def test_a_clerk_a_customer_and_a_visitor_are_refused(self):
		name = bulk_products.preview_prices([self.online], "raise", 10)["preview"]
		for user in (CLERK, CUSTOMER, "Guest"):
			frappe.set_user(user)
			for call in (
				lambda: bulk_products.preview_publish([self.ready]),
				lambda: bulk_products.preview_prices([self.ready], "raise", 5),
				lambda: bulk_products.start("publish", [self.ready]),
				lambda: bulk_products.start("price", None, {"preview": name}),
				lambda: bulk_products.get_labels([self.ready]),
				lambda: bulk_products.print_labels([self.ready], "ZZ", 1),
				bulk_products.get_brand_choices,
				bulk_products.get_google_category_choices,
			):
				with self.subTest(user=user):
					self.assertRaises(frappe.PermissionError, call)

	def test_a_report_is_read_by_the_one_who_asked(self):
		report = self.do("unpublish", [self.online])
		frappe.set_user("Administrator")

		self.assertRaises(frappe.DoesNotExistError, bulk_products.get_status, report["job"])

	def test_an_action_or_a_product_that_does_not_exist_is_refused(self):
		self.assertRaises(frappe.ValidationError, bulk_products.start, "delete", [self.ready])
		self.assertRaises(frappe.DoesNotExistError, bulk_products.start, "publish", ["ZZ none"])
		self.assertRaises(frappe.ValidationError, bulk_products.start, "publish", [])


class TestLabels(BulkCase):
	def test_one_label_is_printed_for_each_variant_and_piece(self):
		asked = []
		path = frappe.get_site_path("public", "files", "zz-bulk-labels.pdf")

		class Engine:
			@staticmethod
			def list_label_printers():
				return [frappe._dict(name="ZZ Label")]

			@staticmethod
			def generate_labels_for_products(details, codes):
				asked.append((details["label_print"], details["label_quantity"], sorted(codes)))
				with open(path, "wb") as made:
					made.write(b"%PDF")
				return {"pdf": "/files/zz-bulk-labels.pdf", "errors": []}

		with patch.object(bulk_products, "get_label_engine", lambda: Engine):
			self.assertEqual(
				bulk_products.get_labels([self.online]), {"designs": ["ZZ Label"], "variants": 2}
			)
			answer = bulk_products.print_labels([self.online], "ZZ Label", 3)
			self.assertRaises(
				frappe.ValidationError, bulk_products.print_labels, [self.online], "ZZ Label", 0
			)

		self.assertEqual(answer, {"pdf": base64.b64encode(b"%PDF").decode(), "left_out": 0})
		self.assertFalse(os.path.exists(path), "the labels stayed among the public files")
		self.assertEqual(asked, [("ZZ Label", 3, sorted(self.size_item_codes))])
