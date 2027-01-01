# //// Neoffice — added file (no upstream equivalent)
"""The partner API through its door: what a key reads and never reaches, what the merchant allows and takes back.
Two customers on two lists, a Commera Admin without System Manager, each owner making their own key."""

import json
import re
from contextlib import contextmanager
from unittest import mock

import frappe
from erpnext.accounts.utils import get_fiscal_years
from frappe.utils import add_to_date, get_year_ending, get_year_start, getdate, now_datetime, set_request
from frappe.website.serve import get_response

from commera import nora_classes
from commera.api.admin import partner_api as merchant
from commera.api.storefront import partner_api as customer_side
from commera.commera_b2b.partner_api import access, counter, journal, quantity, v1
from commera.commera_b2b.partner_api.renderer import PartnerApiRenderer
from commera.customers.party import get_party
from commera.tests.guest_gate_support import PRICE, SALE_PRICE
from commera.tests.shop_support import use_shop
from commera.tests.test_admin_markets import make_user
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_buyer_price_list import RECORD_RATE, SHOP_RATE, WHOLESALE_RATE, BuyerCase
from commera.tests.test_multi_shop_catalogue import ELSEWHERE, HERE, list_for
from commera.tests.test_order_access import make_website_user

SECOND_RATE = 555.0
THE_SHOPS_FIGURES = {SHOP_RATE, PRICE, SALE_PRICE, WHOLESALE_RATE}
PEER = "198.51.100.7"


def has_shops() -> bool:
	return bool(frappe.db.exists("DocType", "Website Profile"))


def figures_of(value, found=None):
	"""Every number an answer carries, wherever it is."""
	found = set() if found is None else found
	if isinstance(value, dict):
		for item in value.values():
			figures_of(item, found)
	elif isinstance(value, list):
		for item in value:
			figures_of(item, found)
	elif isinstance(value, int | float) and not isinstance(value, bool):
		found.add(float(value))
	return found


class PartnerCase(BuyerCase):
	def setUp(self):
		super().setUp()
		self.merchant = make_user("Commera Admin")
		self.outsider = make_website_user()
		self.second_buyer = self.create_shopper()
		with self.as_user(self.second_buyer):
			self.second_customer = get_party().name
		self.second_list = self.priced_list("Second", SECOND_RATE)
		self.of_the_buyer(default_price_list=self.record_list)
		frappe.db.set_value("Customer", self.second_customer, "default_price_list", self.second_list)
		frappe.clear_document_cache("Customer", self.second_customer)
		self.addCleanup(self.forget_the_counters)
		self.forget_the_counters()
		with self.as_user(self.merchant):
			merchant.save_partner_api_settings(1)
			for customer in (self.customer, self.second_customer):
				merchant.give_partner_access(customer, scope_orders=1)
		self.keys = {"A": self.key_of(self.buyer), "B": self.key_of(self.second_buyer)}
		# the clone sells its own products too: the ones this test made are the newest
		self.recent = v1.utc(add_to_date(now_datetime(), minutes=-30))

	# --- who acts -----------------------------------------------------------------------------------

	@contextmanager
	def as_user(self, user):
		frappe.set_user(user)
		try:
			yield
		finally:
			frappe.set_user("Administrator")

	def key_of(self, user):
		"""The key its owner makes, as themselves: the only time the secret is read."""
		with self.as_user(user):
			return customer_side.create_partner_key()["key"]

	def forget_the_counters(self):
		for customer in (self.customer, self.second_customer):
			for name in ("minute", "day", "request", "key"):
				counter.reset(name, customer)
		counter.reset("miss", PEER)

	def change(self, customer, **choices):
		with self.as_user(self.merchant):
			merchant.save_partner_access_limits(customer, **choices)

	# --- the door -----------------------------------------------------------------------------------

	@contextmanager
	def request_of(self, method, path, key="A", args=None, headers=None):
		"""A program's request: a visitor holding a key (or none), the journal's and the error path's commits held back."""
		sent = {"A": self.keys["A"], "B": self.keys["B"]}.get(key, key)
		sending = {"X-Forwarded-For": PEER, **(headers or {})}
		if sent is not None:
			sending["X-API-Key"] = sent
		previous = getattr(frappe.local, "request", None)
		try:
			with (
				self.as_user("Guest"),
				mock.patch.object(frappe.db, "commit"),
				mock.patch.object(frappe.db, "rollback"),
			):
				set_request(
					method=method,
					path=f"/partner/v1/{path}".rstrip("/"),
					query_string=args or {},
					headers=sending,
				)
				yield
		finally:
			frappe.local.request = previous

	def call(self, method, path, key="A", args=None, headers=None):
		"""One call through the renderer: (status, body, response). `key`: "A", "B", None (none sent) or the text sent."""
		with self.request_of(method, path, key, args, headers):
			response = PartnerApiRenderer(path=f"partner/v1/{path}".rstrip("/")).render()
		raw = response.get_data(as_text=True)
		return (
			response.status_code,
			json.loads(raw) if response.mimetype == "application/json" else raw,
			response,
		)

	def get(self, path, **kwargs):
		return self.call("GET", path, **kwargs)

	def codes_of(self, answer):
		return {product["code"] for product in answer["products"]}

	def products(self, key="A", **args):
		args.setdefault("modified_since", self.recent)
		return self.get("products", key=key, args={"page_size": 100, **args})[1]

	def a_product_page_nobody_published(self):
		template = self.make_item_template()
		sizes = {size: self.make_size_item(size, template) for size in ("S", "M")}
		page = self.make_style_attribute_variant(sizes, item_template=template)
		return page, sizes


class TestWhoMayKnock(PartnerCase):
	def test_a_call_without_a_good_key_is_a_401_with_one_shape(self):
		for key in (None, "", "nonsense", "cmk_" + "0" * 12 + "." + "x" * 40):
			with self.subTest(key=str(key)[:10]):
				status, body, response = self.get("products", key=key)
				self.assertEqual((status, body["error"]["code"]), (401, "invalid_key"))
				self.assertEqual(response.headers["Cache-Control"], "no-store")

	def test_a_wrong_secret_of_a_real_key_is_told_apart_from_nothing(self):
		key_id = self.keys["A"].split(".")[0]
		status, body, _response = self.get("products", key=f"{key_id}.{'y' * 40}")
		self.assertEqual((status, body["error"]["code"]), (401, "invalid_key"))

	def test_the_database_keeps_the_hash_of_the_secret_and_never_the_secret(self):
		secret = self.keys["A"].split(".")[1]
		row = frappe.db.get_value(access.DOCTYPE, self.customer, ["key_id", "secret_hash"], as_dict=True)
		self.assertEqual(row.secret_hash, access.digest(secret))
		for value in frappe.db.sql(
			f"select * from `tab{access.DOCTYPE}` where name = %s", self.customer, as_dict=True
		)[0].values():
			self.assertNotIn(secret, str(value))

	def test_a_suspended_access_is_a_401_at_once_and_resuming_brings_it_back(self):
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)
		with self.as_user(self.merchant):
			merchant.suspend_partner_access(self.customer, "for now")
		status, body, _response = self.get("products")
		self.assertEqual((status, body["error"]["code"]), (401, "access_suspended"))
		self.assertEqual(
			self.get("products", key="B", args={"page_size": 1})[0], 200, "another customer is not cut"
		)
		with self.as_user(self.merchant):
			merchant.resume_partner_access(self.customer)
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)

	def test_a_revoked_key_opens_nothing_and_a_new_key_replaces_the_old_one(self):
		old = self.keys["A"]
		self.keys["A"] = self.key_of(self.buyer)
		self.assertEqual(self.get("products", key=old)[1]["error"]["code"], "invalid_key")
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)
		with self.as_user(self.merchant):
			merchant.revoke_partner_key(self.customer)
		self.assertEqual(self.get("products")[0], 401)

	def test_a_customer_that_is_disabled_is_closed_out(self):
		frappe.db.set_value("Customer", self.customer, "disabled", 1)
		self.assertEqual(self.get("products")[1]["error"]["code"], "access_closed")

	def test_the_door_is_shut_until_the_merchant_opens_it(self):
		with self.as_user(self.merchant):
			merchant.save_partner_api_settings(0)
		self.assertFalse(PartnerApiRenderer(path="partner/v1/products").can_render())
		with self.as_user(self.merchant):
			merchant.save_partner_api_settings(1)
		self.assertTrue(PartnerApiRenderer(path="partner/v1/products").can_render())
		self.assertTrue(PartnerApiRenderer(path="partner/v1").can_render())
		self.assertFalse(PartnerApiRenderer(path="partner/v2/products").can_render())
		self.assertFalse(PartnerApiRenderer(path="products").can_render())

	def test_the_index_and_the_contract_need_no_key(self):
		status, body, _response = self.get("", key=None)
		self.assertEqual((status, body["version"]), (200, "v1"))
		status, text, response = self.get("openapi.yaml", key=None)
		self.assertEqual(status, 200)
		self.assertIn("yaml", response.content_type)
		self.assertIn("/products/{code}", text)

	def test_the_contract_is_valid_yaml_and_names_every_address_the_door_serves(self):
		try:
			import yaml
		except ImportError:
			self.skipTest("PyYAML is not installed on this bench")
		spec = yaml.safe_load(self.get("openapi.yaml", key=None)[1])
		self.assertEqual(spec["info"]["version"], "v1")
		self.assertEqual(
			set(spec["paths"]), {"/products", "/products/{code}", "/orders", "/orders/{id}", "/addresses"}
		)
		self.assertEqual(set(spec["paths"]["/orders"]), {"get", "post"})
		self.assertEqual(spec["components"]["securitySchemes"]["ApiKey"]["name"], "X-API-Key")

	def test_an_unknown_address_and_a_wrong_method_are_told_so(self):
		self.assertEqual(self.get("nothing")[0], 404)
		status, body, response = self.call("DELETE", "orders")
		self.assertEqual(
			(status, body["error"]["code"], response.headers["Allow"]),
			(405, "method_not_allowed", "GET, POST"),
		)
		self.assertEqual(self.call("POST", "products")[0], 405)
		self.assertEqual(self.call("DELETE", "addresses")[0], 405)

	def test_many_wrong_keys_from_one_connection_are_slowed(self):
		for _attempt in range(access.MISSES[0]):
			self.assertEqual(self.get("products", key="nonsense")[0], 401)
		status, body, response = self.get("products", key="nonsense")
		self.assertEqual(
			(status, body["error"]["code"], response.headers["Retry-After"]),
			(429, "too_many_attempts", "600"),
		)


class TestTheAddressIsServedByTheApp(PartnerCase):
	def test_the_address_is_reached_through_the_page_renderers_the_app_declares(self):
		with self.request_of("GET", "products", args={"page_size": 1}):
			response = get_response()
		self.assertEqual(response.status_code, 200)
		self.assertEqual(json.loads(response.get_data(as_text=True))["page_size"], 1)


class TestQuotas(PartnerCase):
	def test_the_minute_allowance_is_a_429_with_a_retry_after(self):
		self.change(self.customer, calls_per_minute=2)
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)
		status, body, response = self.get("products", args={"page_size": 1})
		self.assertEqual((status, body["error"]["code"]), (429, "rate_limited"))
		self.assertTrue(0 < int(response.headers["Retry-After"]) <= 60)
		self.assertEqual(
			self.get("products", key="B", args={"page_size": 1})[0], 200, "the quota is the access's own"
		)

	def test_the_daily_allowance_is_a_429_of_its_own(self):
		self.change(self.customer, calls_per_day=2)
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)
		status, body, response = self.get("products", args={"page_size": 1})
		self.assertEqual((status, body["error"]["code"]), (429, "daily_quota"))
		self.assertTrue(0 < int(response.headers["Retry-After"]) <= 86400)

	def test_a_call_the_minute_refused_does_not_spend_the_day(self):
		self.change(self.customer, calls_per_minute=1, calls_per_day=5)
		for _call in range(4):
			self.get("products", args={"page_size": 1})
		self.assertEqual(
			counter.hit("day", self.customer, 86400)[0], 2, "one call made, one more counted here"
		)

	def test_an_unexpected_failure_is_a_500_that_says_nothing_of_the_inside(self):
		with (
			mock.patch.object(v1, "list_products", side_effect=RuntimeError("secret detail")),
			mock.patch("frappe.log_error") as logged,
		):
			status, body, _response = self.get("products")
		self.assertEqual((status, body["error"]["code"]), (500, "internal_error"))
		self.assertNotIn("secret detail", json.dumps(body))
		self.assertTrue(logged.called)


class TestReadingTheCatalogue(PartnerCase):
	def test_the_list_holds_the_sizes_the_shop_sells_and_never_an_unpublished_page_a_model_or_a_disabled_item(
		self,
	):
		page, hidden = self.a_product_page_nobody_published()
		frappe.db.set_value("Item", self.size_item_codes[1], "disabled", 1)
		answer = self.products()
		self.assertIn(self.size_item_codes[0], self.codes_of(answer))
		self.assertFalse(set(hidden.values()) & self.codes_of(answer), "an unpublished page")
		self.assertNotIn(self.item_template, self.codes_of(answer), "a model")
		self.assertNotIn(self.size_item_codes[1], self.codes_of(answer), "a disabled item")
		self.assertEqual(answer["total"], len(answer["products"]))

	def test_a_product_shows_what_the_catalogue_says_of_it(self):
		product = next(item for item in self.products()["products"] if item["code"] == self.code)
		self.assertEqual(product["model"], self.item_template)
		self.assertEqual(product["name"], frappe.db.get_value("Item", self.code, "item_name"))
		self.assertEqual(product["attributes"]["Size"], "S")
		self.assertIn(product["availability"], ("in_stock", "out_of_stock", "backorder"))
		self.assertRegex(product["modified"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
		self.assertRegex(product["url"], r"^https?://[^/]+/.+")

	def test_a_page_has_its_size_and_the_next_page_the_next_products(self):
		first, second = self.products(page_size=2, page=1), self.products(page_size=2, page=2)
		self.assertEqual((len(first["products"]), first["page"], first["page_size"]), (2, 1, 2))
		self.assertGreater(first["total"], 2)
		self.assertFalse(self.codes_of(first) & self.codes_of(second))

	def test_a_catalogue_can_be_walked_by_modified_since_and_a_page_published_later_is_in_it(self):
		everything = self.products()
		moments = [product["modified"] for product in everything["products"]]
		self.assertEqual(moments, sorted(moments), "sorted by modified, so that a sync can walk it")
		self.assertEqual(self.products(modified_since="2999-01-01T00:00:00Z")["products"], [])
		self.assertGreaterEqual(self.products(modified_since="2000-01-01")["total"], everything["total"])
		page, sizes = self.a_product_page_nobody_published()
		before = v1.utc(add_to_date(now_datetime(), seconds=-30))
		self.assertFalse(set(sizes.values()) & self.codes_of(self.products(modified_since=before)))
		frappe.db.set_value("Style Attribute Variant", page.name, "is_published", 1)
		self.assertTrue(set(sizes.values()) <= self.codes_of(self.products(modified_since=before)))

	def test_the_filters_narrow_the_list(self):
		self.assertEqual(self.codes_of(self.products(code=self.code)), {self.code})
		by_model = self.products(model=self.item_template)
		self.assertEqual(self.codes_of(by_model), set(self.size_item_codes))
		self.assertEqual(self.codes_of(self.products(search=self.code)), {self.code})
		self.assertEqual(self.products(search="no such product anywhere")["products"], [])
		self.assertEqual(self.products(brand="no such brand")["products"], [])
		self.assertEqual(self.products(item_group="no such group")["products"], [])
		# the category is the one the shop draws the page under, not the item's own group
		category = frappe.db.get_value("Style Attribute Variant", self.variant.name, "item_group")
		self.assertTrue(set(self.size_item_codes) <= self.codes_of(self.products(item_group=category)))
		self.assertEqual(self.get(f"products/{self.code}")[1]["category"], category)

	def test_a_parameter_that_is_not_one_is_a_422_naming_it(self):
		for args in (
			{"page_size": 0},
			{"page_size": 101},
			{"page": 0},
			{"page": "x"},
			{"modified_since": "yesterday"},
			{"search": "x" * 141},
		):
			with self.subTest(args=args):
				status, body, _response = self.get("products", args=args)
				self.assertEqual((status, body["error"]["code"]), (422, "invalid_parameter"))

	def test_the_detail_tells_what_the_product_is(self):
		status, product, _response = self.get(f"products/{self.code}")
		self.assertEqual((status, product["code"]), (200, self.code))
		self.assertIn("description", product)
		self.assertIsInstance(product["images"], list)

	def test_a_product_the_shop_does_not_sell_does_not_exist_for_a_key(self):
		_page, hidden = self.a_product_page_nobody_published()
		for code in (hidden["S"], self.item_template, "no such product", "x" * 300):
			with self.subTest(code=code[:20]):
				status, body, _response = self.get(f"products/{code}")
				self.assertEqual((status, body["error"]["code"]), (404, "not_found"))

	def test_the_catalogue_scope_opens_the_products_and_the_orders_scope_the_orders(self):
		self.change(self.customer, scope_catalogue=0)
		status, body, _response = self.get("products")
		self.assertEqual((status, body["error"]["code"]), (403, "scope_missing"))
		self.assertEqual(self.get(f"products/{self.code}")[0], 403)
		self.assertEqual(self.get("orders")[0], 200, "orders have their own scope")
		self.change(self.customer, scope_orders=0)
		self.assertEqual(self.get("orders")[0], 403)
		self.assertEqual(self.get("orders/anything")[0], 403)


class TestThePriceIsTheCallers(PartnerCase):
	def test_two_customers_read_two_prices_and_neither_reads_the_shops(self):
		first = self.get(f"products/{self.code}")[1]
		second = self.get(f"products/{self.code}", key="B")[1]
		self.assertEqual((first["price"], second["price"]), (RECORD_RATE, SECOND_RATE))
		self.assertEqual(first["currency"], second["currency"])

	def test_a_product_no_list_prices_says_null(self):
		self.assertIsNone(self.get(f"products/{self.size_item_codes[1]}")[1]["price"])

	def test_the_shops_own_price_is_in_no_answer(self):
		figures = figures_of(self.products()["products"]) | figures_of(self.get(f"products/{self.code}")[1])
		self.assertIn(RECORD_RATE, figures, "the test reads real figures")
		self.assertFalse(THE_SHOPS_FIGURES & figures)

	def test_a_customer_with_no_list_of_their_own_pays_the_shops_when_the_access_names_that_shop(self):
		if not has_shops():
			self.skipTest("the shops of the theme are not installed on this bench")
		self.of_the_buyer(default_price_list=None)
		self.change(self.customer, shop=HERE)
		self.assertEqual(self.get(f"products/{self.code}")[1]["price"], SHOP_RATE)

	def test_the_price_never_depends_on_the_domain_that_is_called(self):
		if not has_shops():
			self.skipTest("the shops of the theme are not installed on this bench")
		self.of_the_buyer(default_price_list=None)
		self.change(self.customer, shop=HERE)
		before = self.get(f"products/{self.code}")[1]["price"]
		use_shop(self, ELSEWHERE, price_list=self.record_list)  # the request came in on another shop's domain
		after = self.get(f"products/{self.code}")[1]["price"]
		self.assertEqual((before, after), (SHOP_RATE, SHOP_RATE))

	def test_without_the_prices_scope_the_answer_carries_no_price(self):
		self.change(self.customer, scope_prices=0)
		product = self.get(f"products/{self.code}")[1]
		self.assertFalse({"price", "currency"} & set(product))
		self.assertFalse({"price", "currency"} & set(self.products()["products"][0]))


class TestTheShopOfTheAccess(PartnerCase):
	def test_a_product_reserved_for_another_shop_is_not_in_the_catalogue_of_this_one(self):
		if not has_shops():
			self.skipTest("the shops of the theme are not installed on this bench")
		list_for(self.other.name, ELSEWHERE)
		self.change(self.customer, shop=HERE)
		in_the_other_shop = self.other.sizes[0].item_code
		answer = self.products()
		self.assertTrue(set(self.size_item_codes) <= self.codes_of(answer))
		self.assertNotIn(in_the_other_shop, self.codes_of(answer))
		self.assertEqual(self.get(f"products/{in_the_other_shop}")[0], 404)

	def test_an_access_cannot_name_a_shop_that_does_not_exist(self):
		if not has_shops():
			self.skipTest("the shops of the theme are not installed on this bench")
		with self.as_user(self.merchant), self.assertRaises(frappe.ValidationError):
			merchant.save_partner_access_limits(self.customer, shop="ZZ no such shop")


class TestTheStock(PartnerCase):
	def setUp(self):
		super().setUp()
		# //// Neoffice — the shop sells for the company of its own warehouse, whatever the site's default company is: on
		# the CI's site it is another one, and no warehouse made here could be told.
		company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		self.enterContext(mock.patch.object(quantity, "get_store_company", return_value=company))

	def held(self, **by_warehouse):
		"""What each warehouse holds of the first product, in place of the stock ledger: {warehouse: quantity}."""

		def stocks(codes, warehouse):
			return {
				code: {"stock_qty": by_warehouse.get(warehouse, 0), "in_stock": 1, "unlimited": 0}
				for code in codes
			}

		return mock.patch.object(quantity, "get_available_stocks", side_effect=stocks)

	def two_warehouses(self):
		company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		names = []
		for label in ("One", "Two"):
			doc = frappe.get_doc(
				{
					"doctype": "Warehouse",
					"warehouse_name": f"ZZ Partner {label} {self.suffix}",
					"company": company,
				}
			)
			names.append(doc.insert(ignore_permissions=True).name)
		return names

	def test_without_a_choice_the_stock_is_the_shops_own_count(self):
		listed = self.products()["products"]
		from commera.catalog.stock import get_available_stocks

		expected = get_available_stocks([item["code"] for item in listed], self.warehouse)
		for item in listed:
			with self.subTest(code=item["code"]):
				self.assertEqual(item["stock"], quantity.number(expected[item["code"]]["stock_qty"]))
				self.assertEqual(
					item["availability"],
					"in_stock" if expected[item["code"]]["stock_qty"] > 0 else "out_of_stock",
				)

	def test_the_quantity_is_counted_in_the_warehouses_the_merchant_chose(self):
		one, two = self.two_warehouses()
		self.change(self.customer, stock_warehouses=[one, two])
		with self.held(**{one: 3, two: 4.5}):
			product = self.get(f"products/{self.code}")[1]
			self.assertEqual((product["stock"], product["availability"]), (7.5, "in_stock"))
			listed = next(item for item in self.products()["products"] if item["code"] == self.code)
			self.assertEqual(
				(listed["stock"], listed["availability"]),
				(7.5, "in_stock"),
				"the list tells what the page tells",
			)
		self.change(self.customer, stock_warehouses=[one])
		with self.held(**{one: 3, two: 4.5}):
			self.assertEqual(
				self.get(f"products/{self.code}")[1]["stock"], 3, "the other warehouse is not counted"
			)
		with self.held(**{one: 0}):
			product = self.get(f"products/{self.code}")[1]
			self.assertEqual((product["stock"], product["availability"]), (0, "out_of_stock"))

	def test_a_warehouse_that_does_not_exist_cannot_be_chosen(self):
		with self.as_user(self.merchant), self.assertRaises(frappe.ValidationError):
			merchant.save_partner_access_limits(self.customer, stock_warehouses=["ZZ no such warehouse"])

	def test_only_the_stores_own_company_shows_its_warehouses(self):
		"""Another company's stock, goods in transit, in work or refused: neither offered, nor accepted, nor counted."""
		sound, spare = self.two_warehouses()
		barred = {
			"in transit": self.warehouse_named("Moving", warehouse_type="Transit"),
			"refused": self.warehouse_named("Refused", is_rejected_warehouse=1),
			"made with the company": self.warehouse_named("Work In Progress", exact=True),
			"disabled": self.warehouse_named("Closed", disabled=1),
			"refused at a purchase": spare,
		}
		self.receive_refused_goods(spare, docstatus=1)
		self.receive_refused_goods(sound, docstatus=0)
		with self.as_user(self.merchant):
			offered = merchant.get_partner_access_options()["warehouses"]
		self.assertIn(sound, offered, "a draft refuses nothing")
		self.assertIn(self.warehouse, offered)
		for reason, name in barred.items():
			with self.subTest(reason=reason):
				self.assertNotIn(name, offered)
				for method in (merchant.save_partner_access_limits, merchant.give_partner_access):
					with self.as_user(self.merchant), self.assertRaises(frappe.ValidationError):
						method(self.customer, stock_warehouses=[sound, name])
		with (
			mock.patch.object(quantity, "get_store_company", return_value="ZZ Another Company"),
			mock.patch.object(quantity, "get_warehouses_with_a_role", return_value=set()),
			mock.patch.object(quantity, "get_ecommerce_warehouse", return_value=None),
		):
			self.assertEqual(quantity.get_warehouses_to_tell(), [], "another company's are never told")

	def test_a_warehouse_in_work_is_known_in_every_language(self):
		with mock.patch.object(quantity, "_", side_effect=lambda text, lang=None: f"{text} {lang}"):
			quantity.get_made_names.clear_cache()
			names = quantity.get_made_names()
		quantity.get_made_names.clear_cache()
		for language in ("de", "fr", "it", "en"):
			self.assertIn(f"Work In Progress {language}", names)

	def test_the_shops_own_warehouse_is_told_but_not_what_a_group_of_them_holds(self):
		moving = self.warehouse_named("Moving", warehouse_type="Transit")
		group = frappe.db.get_value("Warehouse", moving, "parent_warehouse")
		with mock.patch.object(quantity, "get_ecommerce_warehouse", return_value=group):
			self.assertNotIn(moving, quantity.get_warehouses_to_tell())
		with mock.patch.object(quantity, "get_ecommerce_warehouse", return_value=moving):
			self.assertIn(moving, quantity.get_warehouses_to_tell())

	def receive_refused_goods(self, warehouse, docstatus):
		"""A purchase that set refused goods apart there: the row alone, its entries are ERPNext's to prove."""
		row = {"doctype": "Purchase Receipt Item", "name": f"zz-refused-{docstatus}-{self.suffix}"}
		frappe.get_doc(row | {"rejected_warehouse": warehouse, "docstatus": docstatus}).db_insert()
		quantity.get_reject_warehouses.clear_cache()
		self.addCleanup(quantity.get_reject_warehouses.clear_cache)

	def test_a_warehouse_chosen_before_and_barred_since_is_no_longer_told(self):
		one, two = self.two_warehouses()
		self.change(self.customer, stock_warehouses=[one, two])
		frappe.db.set_value("Warehouse", two, "warehouse_type", "Transit")
		with self.held(**{one: 3, two: 4.5}):
			self.assertEqual(self.get(f"products/{self.code}")[1]["stock"], 3)
		with self.as_user(self.merchant):
			seen = merchant.get_partner_access(self.customer)
			self.assertEqual((seen["stock_warehouses"], seen["stock_warehouses_barred"]), ([one], [two]))

	def test_with_no_chosen_warehouse_left_the_shops_own_stock_is_not_told(self):
		one, two = self.two_warehouses()
		self.change(self.customer, stock_warehouses=[one])
		frappe.db.set_value("Warehouse", one, "disabled", 1)
		with self.held(**{one: 3, self.warehouse: 8}):
			product = self.get(f"products/{self.code}")[1]
			self.assertEqual((product["stock"], product["availability"]), (0, "out_of_stock"))
		with self.as_user(self.merchant):
			shown = merchant.get_partner_access(self.customer)
			self.assertEqual((shown["stock_warehouses"], shown["stock_warehouses_barred"]), ([], [one]))
			saved = merchant.save_partner_access_limits(
				self.customer, stock_warehouses=[], calls_per_minute=7
			)
			self.assertEqual(
				saved["stock_warehouses_barred"], [one], "the drawer sent back what it was shown"
			)
			saved = merchant.save_partner_access_limits(self.customer, stock_warehouses=[two])
			self.assertEqual((saved["stock_warehouses"], saved["stock_warehouses_barred"]), ([two], []))

	def test_an_access_whose_shop_is_gone_reads_nothing(self):
		if not frappe.db.exists("DocType", "Website Profile"):
			self.skipTest("a shop is a record of the Neoffice theme")
		frappe.db.set_value("Commera Partner Access", self.customer, "shop", "ZZ no such shop")

		status, answer = self.get("products")[:2]

		self.assertEqual((status, answer["error"]["code"]), (401, "access_closed"))

	def warehouse_named(self, label, exact=False, **values):
		company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		name = label if exact else f"ZZ Partner {label} {self.suffix}"
		if existing := frappe.db.exists("Warehouse", {"warehouse_name": name, "company": company}):
			return existing
		doc = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": name, "company": company, **values})
		return doc.insert(ignore_permissions=True).name

	def test_an_access_that_may_only_know_if_it_is_in_stock_reads_no_quantity(self):
		self.change(self.customer, stock_as_quantity=0)
		product = self.get(f"products/{self.code}")[1]
		self.assertIn("availability", product)
		self.assertNotIn("stock", product)
		self.assertNotIn("stock", self.products()["products"][0])

	def test_without_the_stock_scope_the_answer_says_nothing_of_the_stock(self):
		self.change(self.customer, scope_stock=0)
		product = self.get(f"products/{self.code}")[1]
		self.assertFalse({"availability", "stock"} & set(product))

	def test_a_product_the_shop_does_not_count_has_no_quantity_and_is_in_stock(self):
		frappe.db.set_value("Item", self.code, "is_stock_item", 0)
		product = self.get(f"products/{self.code}")[1]
		self.assertEqual((product["stock"], product["availability"]), (None, "in_stock"))


class TestReadingOrders(PartnerCase):
	def open_a_year_for(self, company):
		"""The clone's years name their companies: this one, the shop's, gets its own for the test."""
		ensure_fiscal_year()
		today = getdate()
		if get_fiscal_years(today, company=company, boolean=True):
			return
		year = frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": f"ZZ Partner {self.suffix}",
				"year_start_date": get_year_start(today),
				"year_end_date": get_year_ending(today),
				"companies": [{"company": company}],
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "Fiscal Year", year.name, force=True, ignore_permissions=True)

	def order_of(self, customer, reference):
		"""An order that already exists, written the way the shop writes one: scenery for the key to read."""
		company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		self.open_a_year_for(company)
		order = frappe.new_doc("Sales Order")
		order.customer = customer
		order.company = company
		order.currency = frappe.db.get_value("Company", company, "default_currency")
		order.conversion_rate = 1
		order.po_no = reference
		order.transaction_date = order.delivery_date = getdate()
		order.append("items", {"item_code": self.code, "qty": 2, "rate": 40, "warehouse": self.warehouse})
		order.flags.ignore_permissions = True
		order.insert()
		return order.name

	def test_a_customer_reads_their_orders_and_one_order_with_its_lines(self):
		made = self.order_of(self.customer, "PO-one")
		status, listed, _response = self.get("orders")
		self.assertEqual(
			(status, [order["id"] for order in listed["orders"]], listed["total"]), (200, [made], 1)
		)
		_status, one, _response = self.get(f"orders/{made}")
		self.assertEqual(
			(one["lines"][0]["item_code"], one["lines"][0]["qty"], one["lines"][0]["price"]),
			(self.code, 2, 40),
		)
		self.assertEqual((one["reference"], one["submitted"]), ("PO-one", False))
		self.assertEqual(self.get("orders", args={"reference": "PO-one"})[1]["total"], 1)
		self.assertEqual(self.get("orders", args={"reference": "PO-two"})[1]["total"], 0)
		self.assertEqual(self.get("orders", args={"modified_since": "2999-01-01T00:00:00Z"})[1]["orders"], [])

	def test_an_order_of_somebody_else_does_not_exist_for_a_key(self):
		mine = self.order_of(self.customer, "PO-mine")
		theirs = self.order_of(self.second_customer, "PO-theirs")
		status, body, _response = self.get(f"orders/{mine}", key="B")
		self.assertEqual((status, body["error"]["code"]), (404, "not_found"))
		self.assertEqual([order["id"] for order in self.get("orders", key="B")[1]["orders"]], [theirs])
		self.assertEqual(self.get(f"orders/{theirs}")[0], 404)

	def test_a_key_cannot_write_an_order(self):
		before = frappe.db.count("Sales Order", {"customer": self.customer})
		status, answer, _ = self.call("POST", "orders")
		self.assertEqual((status, answer["error"]["code"]), (403, "scope_missing"))
		self.assertEqual(frappe.db.count("Sales Order", {"customer": self.customer}), before)


class TestWhatTheMerchantAndTheCustomerMayDo(PartnerCase):
	def test_the_merchant_gives_and_the_customer_makes_the_key_and_sees_it_once(self):
		self.assertRegex(self.keys["A"], r"^cmk_[0-9a-f]{12}\.[A-Za-z0-9_-]{20,64}$")
		with self.as_user(self.buyer):
			state = customer_side.get_partner_access()
		self.assertNotIn("key", state)
		self.assertNotIn(self.keys["A"].split(".")[1], json.dumps(state))
		with self.as_user(self.merchant):
			self.assertNotIn(
				self.keys["A"].split(".")[1], json.dumps(merchant.get_partner_access(self.customer))
			)

	def test_the_merchant_never_makes_shows_or_renews_a_key_and_neither_does_nora(self):
		names = {key for key in nora_classes.functions() if key.startswith("partner_api.")}
		self.assertTrue(names)
		self.assertFalse(
			[
				name
				for name in names
				if re.search(r"key", name.split(".", 1)[1]) and not name.endswith("revoke_partner_key")
			]
		)
		self.assertEqual(nora_classes.classify("partner_api.revoke_partner_key"), "B")
		self.assertEqual(nora_classes.problems(), [])
		with self.as_user(self.merchant):
			for answer in (
				merchant.get_partner_access(self.customer),
				merchant.give_partner_access(self.customer),
			):
				self.assertFalse({"key", "secret", "secret_hash"} & set(answer))

	def test_a_customer_cannot_give_themselves_an_access_nor_read_the_journal(self):
		for method, arguments in (
			(merchant.give_partner_access, {"customer": self.customer}),
			(merchant.save_partner_access_limits, {"customer": self.customer, "calls_per_minute": 600}),
			(merchant.get_partner_access, {"customer": self.customer}),
			(merchant.get_partner_calls, {}),
			(merchant.save_partner_api_settings, {"enabled": 1}),
			(merchant.revoke_partner_key, {"customer": self.customer}),
		):
			with (
				self.subTest(method=method.__name__),
				self.as_user(self.buyer),
				self.assertRaises(frappe.PermissionError),
			):
				method(**arguments)

	def test_a_stranger_has_no_customer_to_ask_for_a_key_with(self):
		for user in (self.outsider, "Guest"):
			with self.subTest(user=user), self.as_user(user), self.assertRaises(frappe.PermissionError):
				customer_side.create_partner_key()

	def without_an_access(self):
		"""Scenery: a customer the merchant has not given anything yet."""
		frappe.delete_doc(access.DOCTYPE, self.customer, force=True)

	def test_a_customer_asks_and_the_merchant_answers(self):
		self.without_an_access()
		# Only a business account asks: an ordinary account has no API page and no API method.
		self.of_the_buyer(commera_b2b_status="Approved")
		with self.as_user(self.buyer):
			self.assertIsNone(customer_side.get_partner_access()["access"])
			state = customer_side.request_partner_access("Sync my stock", "100 a day")
			with self.assertRaises(frappe.ValidationError):
				customer_side.create_partner_key()  # nothing is given yet
			with self.assertRaises(frappe.ValidationError):
				customer_side.request_partner_access("Again", "")
		self.assertEqual(state["access"]["status"], "Requested")
		with self.as_user(self.merchant):
			self.assertEqual(
				[row["customer"] for row in merchant.list_partner_accesses("Requested")["accesses"]],
				[self.customer],
			)
			given = merchant.give_partner_access(
				self.customer, scope_orders=1, calls_per_minute=10, note="welcome"
			)
		self.assertEqual(
			(given["status"], given["scope_orders"], given["calls_per_minute"]), ("Active", True, 10)
		)
		self.assertTrue(self.key_of(self.buyer).startswith("cmk_"))

	def test_an_access_given_with_no_choices_reads_the_catalogue_and_not_the_orders(self):
		self.without_an_access()
		with self.as_user(self.merchant):
			merchant.give_partner_access(self.customer)
		self.keys["A"] = self.key_of(self.buyer)
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)
		self.assertEqual(self.get("orders")[1]["error"]["code"], "scope_missing")

	def test_a_request_can_be_refused_and_a_refused_customer_has_no_key(self):
		self.without_an_access()
		# Only a business account asks: an ordinary account has no API page and no API method.
		self.of_the_buyer(commera_b2b_status="Approved")
		with self.as_user(self.buyer):
			customer_side.request_partner_access("Sync", "")
		with self.as_user(self.merchant):
			self.assertEqual(merchant.refuse_partner_access(self.customer, "not now")["status"], "Refused")
		with self.as_user(self.buyer):
			with self.assertRaises(frappe.ValidationError):
				customer_side.create_partner_key()
			self.assertEqual(
				customer_side.request_partner_access("Sync, again", "")["access"]["status"], "Requested"
			)

	def test_a_key_cannot_be_made_while_the_api_is_shut_or_without_an_access(self):
		with self.as_user(self.merchant):
			merchant.save_partner_api_settings(0)
		with self.as_user(self.buyer), self.assertRaises(frappe.ValidationError):
			customer_side.create_partner_key()

	def test_keys_are_made_ten_times_an_hour_at_most(self):
		counter.reset("key", self.customer)
		with self.as_user(self.buyer):
			for _attempt in range(access.KEYS_PER_HOUR):
				customer_side.create_partner_key()
			with self.assertRaises(frappe.ValidationError):
				customer_side.create_partner_key()

	def test_the_limits_the_merchant_sets_are_bounded(self):
		for choices in ({"calls_per_minute": 0}, {"calls_per_minute": 100000}, {"calls_per_day": 0}):
			with (
				self.subTest(choices=choices),
				self.as_user(self.merchant),
				self.assertRaises(frappe.ValidationError),
			):
				merchant.save_partner_access_limits(self.customer, **choices)

	def test_the_merchant_sees_the_accesses_and_reads_the_journal(self):
		self.get("products", args={"page_size": 1})
		self.get(f"products/{self.code}")
		with self.as_user(self.merchant):
			listed = merchant.list_partner_accesses()
			state = merchant.get_partner_access(self.customer)
			calls = merchant.get_partner_calls(self.customer)
		mine = next(row for row in listed["accesses"] if row["customer"] == self.customer)
		self.assertEqual((mine["status"], mine["calls_today"]), ("Active", 2))
		self.assertTrue(mine["key_id"].startswith("cmk_"))
		self.assertEqual((state["calls_today"], state["status"]), (2, "Active"))
		self.assertEqual(sorted(call["route"] for call in calls["calls"]), ["products", "products/{code}"])
		self.assertEqual({call["status"] for call in calls["calls"]}, {200})


class TestTheJournal(PartnerCase):
	def test_a_call_leaves_its_route_status_and_time_and_nothing_of_its_content(self):
		self.get(f"products/{self.code}", args={"search": "private words"})
		row = frappe.get_all(journal.DOCTYPE, filters={"access": self.customer}, fields=["*"])[0]
		self.assertEqual((row.route, row.http_method, row.status), ("products/{code}", "GET", 200))
		self.assertEqual(row.key_id, self.keys["A"].split(".")[0].removeprefix("cmk_"))
		self.assertGreaterEqual(row.duration_ms, 0)
		self.assertNotIn(self.code, json.dumps(row, default=str))
		self.assertNotIn("private words", json.dumps(row, default=str))
		self.assertNotIn(PEER, json.dumps(row, default=str))

	def test_a_refused_call_of_a_good_key_is_written_and_a_wrong_key_is_not(self):
		self.change(self.customer, scope_catalogue=0)
		self.get("products")
		self.get("products", key="nonsense")
		statuses = frappe.get_all(journal.DOCTYPE, filters={"access": self.customer}, pluck="status")
		self.assertEqual(statuses, [403])

	def test_the_journal_is_kept_thirty_days(self):
		from commera import hooks

		self.assertEqual(hooks.default_log_clearing_doctypes.get(journal.DOCTYPE), 30)

	def test_last_used_is_written_once_an_hour(self):
		self.assertIsNone(frappe.db.get_value(access.DOCTYPE, self.customer, "last_used_on"))
		self.get("products", args={"page_size": 1})
		first = frappe.db.get_value(access.DOCTYPE, self.customer, "last_used_on")
		self.assertIsNotNone(first)
		frappe.db.set_value(access.DOCTYPE, self.customer, "last_used_on", add_to_date(first, minutes=-5))
		self.get("products", args={"page_size": 1})
		self.assertEqual(
			str(frappe.db.get_value(access.DOCTYPE, self.customer, "last_used_on")),
			str(add_to_date(first, minutes=-5)),
		)
