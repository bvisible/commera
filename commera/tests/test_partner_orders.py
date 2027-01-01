# //// Neoffice — added file (no upstream equivalent)
"""The partner API's orders through its door: what a key may send, what it never decides, how an order waits.
The cart of the customer's own owner is the measure: same prices, taxes, charges and rules, to the cent."""

import hashlib
import json
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

import frappe
from erpnext.accounts.utils import get_fiscal_years
from erpnext.controllers.accounts_controller import AccountsController
from frappe.utils import (
	add_days,
	flt,
	get_year_ending,
	get_year_start,
	getdate,
	now_datetime,
	nowdate,
	set_request,
)

from commera import buyer_standing
from commera.api.admin import partner_api as merchant
from commera.api.admin.orders import confirm_order
from commera.api.admin.payments import save_payment_integration
from commera.checkout.charges import get_charge_amount
from commera.checkout.payments import open_checkout, resolve_checkout_payment
from commera.commera.doctype.commera_cart.commera_cart import get_session_cart
from commera.commera_b2b.offline import ACCOUNT, TRANSFER, get_open_request, get_qr_modes
from commera.commera_b2b.partner_api import access, journal, orders
from commera.commera_b2b.partner_api.renderer import PartnerApiRenderer
from commera.commera_b2b.terms import ACCEPTED_FIELD
from commera.commera_b2b.terms import SETTING as TERMS_SETTING
from commera.localization.address_countries import AddressCountries
from commera.localization.markets import normalize_country
from commera.platform.store_config import get_store_company
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout as checkout_sdk
from commera.setup.onboarding import get_default_company
from commera.tests.guest_gate_support import set_gate
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_buyer_price_list import RECORD_RATE
from commera.tests.test_cart_checkout import COUNTRY
from commera.tests.test_multi_shop_catalogue import ELSEWHERE, HERE, list_for
from commera.tests.test_multi_shop_front_door import allow_items_without_a_website_item
from commera.tests.test_partner_api import PEER, PartnerCase, has_shops
from commera.webshop_catalog.stock import get_stock_default_warehouse

ORDERS = "orders"
DOCTYPE = "Commera Partner Order"
ABANDONED = "Commera Abandoned Checkout"


def allow_the_old_shops_items(test) -> None:
	"""The cart's rule for the old shop's items, where the site still has it.

	The CI site has the document and not the field."""
	if frappe.db.exists("DocType", "Webshop Settings") and frappe.get_meta("Webshop Settings").has_field(
		"allow_non_website_items_in_cart_quotation"
	):
		allow_items_without_a_website_item(test)


class OrderCase(PartnerCase):
	def setUp(self):
		super().setUp()
		frappe.flags.mute_emails = True
		allow_the_old_shops_items(self)  # the cart's own rule, for the items of the old shop
		self.sell_from_a_warehouse_of_the_store()
		# The transfer names the account its QR bill is paid to, when the company has more than one.
		modes = get_qr_modes(get_default_company())
		save_payment_integration("on_account", 1, {})
		save_payment_integration(
			"transfer_before_shipping", 1, {"mode_of_payment": modes[0]} if modes else {}
		)
		for customer in (self.customer, self.second_customer):
			if frappe.get_meta("Customer").has_field("commera_b2b_status"):
				frappe.db.set_value("Customer", customer, "commera_b2b_status", "Approved")
			frappe.clear_document_cache("Customer", customer)
			self.change(customer, scope_send_orders=1, **({"shop": HERE} if has_shops() else {}))
		self.open_a_year_for(frappe.db.get_value("Warehouse", self.warehouse, "company"))
		self.address = self.an_address(self.customer, "1 Order Street")
		self.strangers_address = self.an_address(self.second_customer, "2 Stranger Road")
		self.rows_before = self.rows()

	# --- the scenery ---------------------------------------------------------------------------------

	def sell_from_a_warehouse_of_the_store(self):
		"""The first warehouse of a site may be another company's or a transit one: an order cannot ship from it."""
		own = [
			name
			for name in frappe.get_all(
				"Warehouse", {"company": get_store_company(), "is_group": 0, "disabled": 0}, pluck="name"
			)
			if frappe.db.get_value("Warehouse", name, "warehouse_type") != "Transit"
		]
		if not own or self.warehouse in own:
			return
		default = get_stock_default_warehouse()  # ERPNext 15 keeps it in Stock Settings, 16 on the Company
		self.warehouse = default if default in own else sorted(own)[0]
		settings = "Commera Settings"
		self.addCleanup(frappe.clear_document_cache, settings, settings)
		frappe.db.set_single_value(settings, "ecommerce_warehouse", self.warehouse)
		frappe.clear_document_cache(settings, settings)
		for code in self.size_item_codes:
			stock = {"doctype": "Bin", "item_code": code, "warehouse": self.warehouse, "actual_qty": 5}
			frappe.get_doc(stock).insert(ignore_permissions=True)

	def open_a_year_for(self, company):
		ensure_fiscal_year()
		today = getdate()
		if get_fiscal_years(today, company=company, boolean=True):
			return
		year = frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": f"ZZ Partner Orders {self.suffix}",
				"year_start_date": get_year_start(today),
				"year_end_date": get_year_ending(today),
				"companies": [{"company": company}],
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "Fiscal Year", year.name, force=True, ignore_permissions=True)

	def an_address(self, customer, line1, country=COUNTRY):
		return (
			frappe.get_doc(
				{
					"doctype": "Address",
					"address_title": f"ZZ {line1}",
					"address_type": "Shipping",
					"address_line1": line1,
					"city": "Riyadh",
					"country": country,
					"phone": "+966500000123",
					"is_shipping_address": 1,
					"links": [{"link_doctype": "Customer", "link_name": customer}],
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def rows(self) -> dict:
		"""What an order leaves behind, per customer: the documents it makes and the key it keeps."""
		made = {}
		for label, customer in (("A", self.customer), ("B", self.second_customer)):
			made[label] = {
				"orders": frappe.db.count("Sales Order", {"customer": customer}),
				"quotations": frappe.db.count("Quotation", {"party_name": customer}),
				"keys": frappe.db.count(DOCTYPE, {"customer": customer}),
			}
		return made

	def order(self, **changes) -> dict:
		body = {
			"idempotency_key": f"key-{frappe.generate_hash(length=10)}",
			"reference": "PO-1001",
			"lines": [{"item_code": self.code, "qty": 1}],
			"shipping_address": self.address,
		}
		body.update(changes)
		return {name: value for name, value in body.items() if value is not None}

	@contextmanager
	def request_with(self, body, key="A", headers=None, content_type="application/json"):
		"""A program's POST: a visitor holding a key; the commits are held back, but a savepoint is really undone."""
		sent = self.keys.get(key, key)
		sending = {"X-Forwarded-For": PEER, **(headers or {})}
		if sent is not None:
			sending["X-API-Key"] = sent
		real_rollback = frappe.db.rollback
		self.commits = []

		def only_savepoints(*args, **kwargs):
			if kwargs.get("save_point"):
				return real_rollback(*args, **kwargs)

		def noted(*args, **kwargs):
			"""Each commit: the function that asked for it, and whether the customer's key held its order."""
			frame = sys._getframe(1)
			while frame.f_code.co_filename.endswith("unittest/mock.py"):
				frame = frame.f_back
			held = bool(frappe.db.get_value(DOCTYPE, {"customer": self.customer}, "result"))
			self.commits.append((frame.f_code.co_name, held))

		previous = getattr(frappe.local, "request", None)
		data = body if isinstance(body, str | bytes) else json.dumps(body)
		try:
			with (
				self.as_user("Guest"),
				mock.patch.object(frappe.db, "commit", side_effect=noted),
				mock.patch.object(frappe.db, "rollback", side_effect=only_savepoints),
			):
				set_request(
					method="POST",
					path=f"/partner/v1/{ORDERS}",
					headers=sending,
					data=data,
					content_type=content_type,
				)
				yield
		finally:
			frappe.local.request = previous

	def committed_by(self):
		return [name for name, _held in self.commits]

	def send(self, body, **kwargs):
		"""(status, body, response) of one POST /orders."""
		with self.request_with(body, **kwargs):
			response = PartnerApiRenderer(path=f"partner/v1/{ORDERS}").render()
		raw = response.get_data(as_text=True)
		return (
			response.status_code,
			json.loads(raw) if response.mimetype == "application/json" else raw,
			response,
		)

	def sent_ok(self, **changes):
		status, body, _response = self.send(self.order(**changes))
		self.assertIn(status, (200, 201), body)
		return body

	def refused(self, body, status=422, code=None, **kwargs):
		got, answer, _response = self.send(body, **kwargs)
		self.assertEqual(got, status, answer)
		if code:
			self.assertEqual(answer["error"]["code"], code, answer)
		return answer["error"]

	def nothing_was_made(self):
		self.assertEqual(self.rows(), self.rows_before)

	# --- what a real buyer does ------------------------------------------------------------------------

	def the_buyer_checks_out(self, qty=1, method=ACCOUNT, place=False):
		"""The owner's own way: their cart, their saved address, the method. The quotation, or the order if placed."""
		frappe.set_user(self.buyer)
		self.in_the_shop()
		cart_sdk.add_lines([{"item_code": self.code, "qty": qty}])
		state = checkout_sdk.set_addresses(self.address)
		quotation = frappe.get_doc("Quotation", state["cart"])
		if place:
			open_checkout(quotation, method, quotation.custom_delivery_option)
			resolve_checkout_payment(quotation.name, method)
		frappe.set_user("Administrator")
		if not place:
			return frappe.get_doc("Quotation", quotation.name)
		name = frappe.db.get_value("Sales Order Item", {"prevdoc_docname": quotation.name}, "parent")
		return frappe.get_doc("Sales Order", name)


class TestWhoMaySend(OrderCase):
	def test_reading_orders_does_not_allow_sending_one(self):
		self.change(self.customer, scope_send_orders=0)
		self.refused(self.order(), status=403, code="scope_missing")
		self.nothing_was_made()

	def test_sending_orders_does_not_allow_reading_them(self):
		self.change(self.customer, scope_orders=0)
		self.assertEqual(self.get(ORDERS)[0], 403)
		self.assertIn(
			self.send(self.order(dry_run=True))[0], (200, 422)
		)  # the door is open: scope_send_orders

	def test_a_key_without_a_known_owner_is_told_to_make_a_new_key(self):
		frappe.db.set_value(access.DOCTYPE, self.customer, "key_user", None)
		self.refused(self.order(), status=403, code="key_owner_unknown")

	def test_an_owner_who_is_disabled_sends_nothing(self):
		frappe.db.set_value("User", self.buyer, "enabled", 0)
		self.refused(self.order(), status=401)
		self.nothing_was_made()

	def test_an_owner_taken_off_the_customer_sends_nothing_at_once(self):
		if not frappe.get_meta("Customer").has_field("commera_b2b_status"):
			self.skipTest("the shop remembers the owner's party by their e-mail without this field")
		self.sent_ok(dry_run=True)  # the party of the owner is remembered now
		frappe.db.delete("Portal User", {"parent": self.customer, "user": self.buyer})
		frappe.clear_document_cache("Customer", self.customer)
		self.refused(self.order(), status=401)
		self.nothing_was_made()

	def test_a_person_taken_off_the_portal_users_sends_nothing_and_is_not_added_back(self):
		if not frappe.get_meta("Customer").has_field("commera_b2b_status"):
			self.skipTest("the shop remembers the owner's party by their e-mail without this field")
		frappe.db.set_value("Customer", self.customer, "commera_b2b_status", None)
		frappe.db.delete("Portal User", {"parent": self.customer, "user": self.buyer})
		frappe.clear_document_cache("Customer", self.customer)
		self.refused(self.order(), status=401)
		self.refused(self.order(dry_run=True), status=401)
		self.assertEqual(self.get("addresses")[0], 401)
		self.assertFalse(frappe.db.exists("Portal User", {"parent": self.customer, "user": self.buyer}))
		self.nothing_was_made()

	def test_a_person_taken_off_while_the_call_waits_for_the_lock_sends_nothing(self):
		if not frappe.get_meta("Customer").has_field("commera_b2b_status"):
			self.skipTest("the shop remembers the owner's party by their e-mail without this field")
		locked = orders.one_at_a_time

		@contextmanager
		def removing_while_waiting(customer):
			with locked(customer):
				frappe.db.set_value("Customer", customer, "commera_b2b_status", None)
				frappe.db.delete("Portal User", {"parent": customer, "user": self.buyer})
				frappe.clear_document_cache("Customer", customer)
				yield

		with mock.patch.object(orders, "one_at_a_time", removing_while_waiting):
			self.refused(self.order(), status=401)
		self.assertFalse(frappe.db.exists("Portal User", {"parent": self.customer, "user": self.buyer}))
		self.nothing_was_made()

	def every_reading(self):
		"""The four addresses a key reads: the products, the orders, one order, the addresses of the customer."""
		found = self.sent_ok()
		return ("products", ORDERS, f"{ORDERS}/{found['id']}", "addresses")

	def test_a_key_whose_owner_is_disabled_reads_nothing(self):
		paths = self.every_reading()
		frappe.db.set_value("User", self.buyer, "enabled", 0)
		for path in paths:
			status, answer, _response = self.get(path)
			self.assertEqual((status, answer["error"]["code"]), (401, "access_closed"), path)
			self.assertEqual(answer["error"]["message"], access.API_TEXT["invalid_key"], path)

	def test_a_key_whose_owner_was_taken_off_the_customer_reads_nothing(self):
		if not frappe.get_meta("Customer").has_field("commera_b2b_status"):
			self.skipTest("the shop remembers the owner's party by their e-mail without this field")
		paths = self.every_reading()
		frappe.db.set_value("Customer", self.customer, "commera_b2b_status", None)
		frappe.db.delete("Portal User", {"parent": self.customer, "user": self.buyer})
		frappe.clear_document_cache("Customer", self.customer)
		for path in paths:
			status, answer, _response = self.get(path)
			self.assertEqual((status, answer["error"]["code"]), (401, "access_closed"), path)
		self.assertFalse(frappe.db.exists("Portal User", {"parent": self.customer, "user": self.buyer}))

	def test_a_key_without_a_known_owner_reads_nothing(self):
		frappe.db.set_value(access.DOCTYPE, self.customer, "key_user", None)
		for path in ("products", ORDERS):
			status, answer, _response = self.get(path)
			self.assertEqual((status, answer["error"]["code"]), (403, "key_owner_unknown"), path)

	def test_the_key_is_the_owners_who_made_it(self):
		self.assertEqual(frappe.db.get_value(access.DOCTYPE, self.customer, "key_user"), self.buyer)
		self.assertEqual(
			frappe.db.get_value(access.DOCTYPE, self.second_customer, "key_user"), self.second_buyer
		)

	def test_the_merchant_cannot_confirm_at_once_an_access_that_may_not_send(self):
		self.change(self.customer, scope_send_orders=0)
		with self.assertRaises(frappe.ValidationError):
			self.change(self.customer, auto_confirm_orders=1)

	def test_taking_the_send_scope_back_takes_the_confirmation_back(self):
		self.change(self.customer, auto_confirm_orders=1)
		self.change(self.customer, scope_send_orders=0)
		self.assertEqual(frappe.db.get_value(access.DOCTYPE, self.customer, "auto_confirm_orders"), 0)

	def test_the_confirmation_is_off_at_the_start_and_the_scopes_are_in_what_the_merchant_reads(self):
		with self.as_user(self.merchant):
			state = merchant.get_partner_access(self.second_customer)
		self.assertTrue(state["scope_send_orders"])
		self.assertFalse(state["auto_confirm_orders"])

	def test_the_call_is_in_the_journal(self):
		self.sent_ok(dry_run=True)
		self.assertTrue(
			frappe.db.exists(
				journal.DOCTYPE, {"access": self.customer, "route": ORDERS, "http_method": "POST"}
			)
		)


class TestTheShapeOfAnOrder(OrderCase):
	def test_a_key_is_required_and_has_a_shape(self):
		for key in (None, "", "x" * 101, "has space", "semi;colon", 12, "key-1\n"):
			with self.subTest(key=str(key)[:12]):
				self.refused(
					self.order(idempotency_key=key)
					if key is not None
					else self.order_without("idempotency_key")
				)
		self.nothing_was_made()

	def order_without(self, name):
		body = self.order()
		body.pop(name)
		return body

	def test_what_the_shop_decides_is_never_taken_from_the_program(self):
		for field, value in (
			("price", 1),
			("total", 1),
			("grand_total", 1),
			("discount", 5),
			("taxes", 0),
			("delivery_charge", 0),
			("payment_method", "Stripe"),
			("payment", "card"),
			("currency", "EUR"),
			("customer", self.second_customer),
			("company", "x"),
		):
			with self.subTest(field=field):
				error = self.refused(self.order(**{field: value}), code="invalid_order")
				self.assertIn(field, json.dumps(error))
		self.nothing_was_made()

	def test_a_line_is_an_item_and_a_whole_quantity_and_nothing_else(self):
		line = {"item_code": self.code, "qty": 1}
		for lines in (
			[],
			"lines",
			[{"item_code": self.code}],
			[{"qty": 1}],
			[{**line, "price": 1}],
			[{**line, "rate": 1}],
			[{**line, "warehouse": "x"}],
			[{**line, "qty": 0}],
			[{**line, "qty": -1}],
			[{**line, "qty": 1.5}],
			[{**line, "qty": "1"}],
			[{**line, "qty": True}],
			[{**line, "qty": 10**9}],
			[line, line],
			[dict(line, item_code="ZZ-NO-SUCH-ITEM")],
			[line] * 51,
			["x"],
		):
			with self.subTest(lines=str(lines)[:50]):
				self.refused(self.order(lines=lines))
		self.nothing_was_made()

	def test_the_body_is_one_json_object(self):
		self.refused([1, 2], code="invalid_order")
		self.refused("{not json", status=400, code="invalid_json")
		self.refused(json.dumps(self.order()), status=415, content_type="text/plain")
		self.refused("{" + '"reference": "' + "x" * 70000 + '"}', status=413, code="too_large")
		self.nothing_was_made()

	def test_a_reference_and_a_date_have_limits(self):
		for changes in (
			{"reference": "x" * 141},
			{"reference": "<b>"},
			{"reference": 5},
			{"requested_delivery_date": "tomorrow"},
			{"requested_delivery_date": add_days(nowdate(), 3) + "\n"},
			{"requested_delivery_date": add_days(nowdate(), -1)},
			{"requested_delivery_date": add_days(nowdate(), 400)},
			{"dry_run": "yes"},
			{"accept_terms": "yes"},
		):
			with self.subTest(changes=str(changes)):
				self.refused(self.order(**changes))
		self.nothing_was_made()


class TestTheOrderIsTheCarts(OrderCase):
	def test_a_dry_run_is_the_total_of_the_cart_to_the_cent_and_leaves_nothing(self):
		cart = self.the_buyer_checks_out(qty=1)
		before = self.rows()
		status, body, _response = self.send(self.order(dry_run=True))
		self.assertEqual(status, 200, body)
		self.assertTrue(body["dry_run"])
		self.assertIsNone(body["id"])
		for field in ("net_total", "grand_total"):
			self.assertEqual(round(body[field], 2), round(cart.get(field), 2), field)
		self.assertGreater(body["grand_total"], 0)
		self.assertEqual(self.rows(), before, "a dry run is undone")

	def test_the_amount_due_is_what_the_cart_charges_in_a_shop_that_rounds(self):
		rounding = mock.patch.object(AccountsController, "is_rounded_total_disabled", lambda self: False)
		with rounding:
			cart = self.the_buyer_checks_out(qty=1)
			body = self.sent_ok(dry_run=True)
		self.assertEqual(body["amount_due"], flt(get_charge_amount(cart)))
		self.assertGreater(body["amount_due"], 0)

	def test_the_amount_due_is_the_rounded_total_when_there_is_one(self):
		class Made(SimpleNamespace):
			def get(self, name, default=None):
				return getattr(self, name, default)

			def is_rounded_total_disabled(self):
				return self.rounding_off

		made = Made(
			name="SAL-ORD-X",
			po_no=None,
			status="Draft",
			docstatus=0,
			transaction_date=nowdate(),
			delivery_date=None,
			currency="CHF",
			net_total=114.6,
			grand_total=123.42,
			rounded_total=123.40,
			modified=now_datetime(),
			total_taxes_and_charges=8.82,
			items=[],
			rounding_off=False,
		)
		access = frappe._dict(auto_confirm_orders=0)
		answer = orders.describe(made, ACCOUNT, access, False)
		self.assertEqual((answer["grand_total"], answer["amount_due"]), (123.42, 123.40))
		made.rounding_off = True
		self.assertEqual(orders.describe(made, ACCOUNT, access, False)["amount_due"], 123.42)

	def test_a_dry_run_leaves_its_numbers_to_the_next_real_order(self):
		seen = []
		describe = orders.describe

		def watching(sales_order, *args, **kwargs):
			seen.append((sales_order.name, sales_order.items[0].prevdoc_docname))
			return describe(sales_order, *args, **kwargs)

		with mock.patch.object(orders, "describe", watching):
			self.sent_ok(dry_run=True)
			real = self.sent_ok()
		(dry_order, dry_quotation), (real_order, real_quotation) = seen
		self.assertEqual(real_order, real["id"])
		self.assertTrue(dry_order.startswith("DRY-") and dry_quotation.startswith("DRY-"), seen)
		self.assertFalse(real_order.startswith("DRY-") or real_quotation.startswith("DRY-"), seen)

	def test_a_real_order_even_refused_never_takes_a_number_of_the_carts_series(self):
		named = []
		get_quotation = orders.get_quotation_for_cart

		def watching(cart, quotation, **kwargs):
			named.append(str(quotation.name))
			return get_quotation(cart, quotation, **kwargs)

		customer = frappe.get_doc("Customer", self.customer)
		customer.set(
			"credit_limits",
			[{"company": get_store_company(), "credit_limit": 1, "bypass_credit_limit_check": 0}],
		)
		customer.save(ignore_permissions=True)
		frappe.clear_document_cache("Customer", self.customer)
		with mock.patch.object(orders, "get_quotation_for_cart", watching):
			self.refused(self.order(), code="credit_limit_exceeded")
			customer.set("credit_limits", [])
			customer.save(ignore_permissions=True)
			frappe.clear_document_cache("Customer", self.customer)
			self.sent_ok(reference="PO-1002")
		self.assertEqual(len(named), 2)
		self.assertTrue(all(name.startswith("API-") for name in named), named)

	def test_a_real_order_costs_what_the_owners_own_order_costs(self):
		own = self.the_buyer_checks_out(qty=1, place=True)
		body = self.sent_ok(dry_run=True)
		self.assertEqual(round(body["grand_total"], 2), round(own.grand_total, 2))
		real = self.sent_ok()
		self.assertEqual(round(real["grand_total"], 2), round(own.grand_total, 2))
		self.assertEqual(real["lines"][0]["price"], own.items[0].rate)
		self.assertEqual(real["currency"], own.currency)

	def test_the_price_is_the_customers_own_never_one_the_program_says(self):
		real = self.sent_ok()
		order = frappe.get_doc("Sales Order", real["id"])
		self.assertEqual(order.items[0].rate, RECORD_RATE)

	def test_the_order_arrives_as_a_draft_marked_api_and_waits_for_the_merchant(self):
		status, body, _response = self.send(self.order(reference="PO-77"))
		self.assertEqual(status, 201, body)
		order = frappe.get_doc("Sales Order", body["id"])
		self.assertEqual(order.docstatus, 0)
		self.assertTrue(order.commera_via_api)
		self.assertEqual(order.po_no, "PO-77")
		self.assertEqual(order.customer, self.customer)
		self.assertEqual(order.custom_ecommerce_payment_mode, ACCOUNT)
		self.assertEqual(order.owner, self.buyer)
		self.assertFalse(frappe.db.exists("Sales Invoice Item", {"sales_order": order.name}))
		self.assertTrue(body["awaiting_confirmation"])
		self.assertFalse(body["submitted"])
		self.assertEqual(body["reference"], "PO-77")
		self.assertEqual(body["payment_method"], ACCOUNT)
		quotation = frappe.get_doc("Quotation", order.items[0].prevdoc_docname)
		self.assertEqual(quotation.docstatus, 1)
		self.assertTrue(
			frappe.db.exists("Comment", {"reference_doctype": "Sales Order", "reference_name": order.name})
		)

	def test_the_owner_of_the_order_reads_it_back_with_the_read_scope(self):
		real = self.sent_ok()
		status, body, _response = self.get(f"{ORDERS}/{real['id']}")
		self.assertEqual(status, 200, body)
		self.assertEqual((body["id"], body["submitted"], body["status"]), (real["id"], False, "Draft"))

	def test_the_owners_own_cart_is_never_touched(self):
		frappe.set_user(self.buyer)
		self.in_the_shop()
		cart_sdk.add_lines([{"item_code": self.code, "qty": 3}])
		checkout_sdk.set_addresses(self.address)
		quotation = frappe.db.get_value(
			"Quotation", checkout_sdk.get()["cart"], ["name", "grand_total", "docstatus"]
		)
		lines = [(line.item_code, line.qty) for line in get_session_cart().lines]
		frappe.set_user("Administrator")
		abandoned = frappe.db.count(ABANDONED)
		self.sent_ok()
		self.sent_ok(dry_run=True, reference="PO-1002")
		frappe.set_user(self.buyer)
		self.assertEqual(
			frappe.db.get_value("Quotation", quotation[0], ["name", "grand_total", "docstatus"]), quotation
		)
		self.assertEqual([(line.item_code, line.qty) for line in get_session_cart().lines], lines)
		self.assertEqual(frappe.db.count(ABANDONED), abandoned)

	def test_the_requested_date_is_the_orders_delivery_date(self):
		day = add_days(nowdate(), 12)
		real = self.sent_ok(requested_delivery_date=day)
		self.assertEqual(real["requested_delivery_date"], day)
		self.assertEqual(frappe.get_doc("Sales Order", real["id"]).items[0].delivery_date, getdate(day))

	def test_the_billing_address_defaults_to_the_shipping_one_and_may_differ(self):
		other = self.an_address(self.customer, "3 Billing Lane")
		order = frappe.get_doc("Sales Order", self.sent_ok(billing_address=other)["id"])
		self.assertEqual((order.customer_address, order.shipping_address_name), (other, self.address))
		order = frappe.get_doc("Sales Order", self.sent_ok(reference="PO-1002")["id"])
		self.assertEqual((order.customer_address, order.shipping_address_name), (self.address, self.address))

	def test_the_transfer_is_the_method_when_the_account_is_not_offered(self):
		save_payment_integration("on_account", 0, {})
		self.assertEqual(self.sent_ok()["payment_method"], TRANSFER)

	def test_no_offline_method_is_no_order_and_never_a_card(self):
		for slug in ("on_account", "transfer_before_shipping"):
			save_payment_integration(slug, 0, {})
		self.refused(self.order(), code="no_payment_terms")
		self.nothing_was_made()


class TestTheSameKey(OrderCase):
	def test_the_same_key_and_content_gives_the_same_order_without_a_second_one(self):
		body = self.order(idempotency_key="same-key-1")
		status, first, _response = self.send(body)
		self.assertEqual(status, 201, first)
		after_first = self.rows()
		status, again, _response = self.send(dict(body))
		self.assertEqual(status, 200, again)
		self.assertEqual(again["id"], first["id"])
		self.assertTrue(again["idempotent_replay"])
		self.assertFalse(first.get("idempotent_replay"))
		self.assertEqual(self.rows(), after_first)

	def test_a_closed_shop_takes_no_new_order_and_still_answers_for_the_one_it_took(self):
		body = self.order(idempotency_key="same-key-3")
		first = self.sent_ok(idempotency_key="same-key-3")
		self.addCleanup(set_gate, custom_maintenance=0)
		set_gate(custom_maintenance=1)
		self.refused(self.order(), status=503, code="shop_closed")
		status, again, _response = self.send(dict(body))
		self.assertEqual((status, again["id"]), (200, first["id"]))

	def test_the_same_key_with_other_content_is_refused_for_each_thing_that_can_change(self):
		other_address = self.an_address(self.customer, "4 Another Street")
		self.sent_ok(idempotency_key="same-key-2")
		for changes in (
			{"lines": [{"item_code": self.code, "qty": 2}]},
			{"reference": "PO-OTHER"},
			{"shipping_address": other_address},
			{"requested_delivery_date": add_days(nowdate(), 5)},
		):
			with self.subTest(changes=str(changes)[:40]):
				self.refused(self.order(idempotency_key="same-key-2", **changes), code="idempotency_conflict")
		self.assertEqual(self.rows()["A"]["orders"] - self.rows_before["A"]["orders"], 1)

	def test_the_order_of_the_lines_and_a_dry_run_flag_do_not_make_other_content(self):
		first = self.sent_ok(idempotency_key="same-key-3")
		again = self.sent_ok(idempotency_key="same-key-3")
		self.assertEqual(again["id"], first["id"])

	def test_a_dry_run_never_takes_the_key(self):
		self.sent_ok(idempotency_key="same-key-4", dry_run=True)
		self.assertEqual(self.rows()["A"]["keys"], self.rows_before["A"]["keys"])
		real = self.sent_ok(idempotency_key="same-key-4")
		self.assertTrue(real["id"])
		self.assertTrue(
			self.sent_ok(idempotency_key="same-key-4", dry_run=True, reference="PO-1002")["dry_run"]
		)

	def test_two_keys_are_two_orders(self):
		first, second = self.sent_ok(reference="PO-A"), self.sent_ok(reference="PO-B")
		self.assertNotEqual(first["id"], second["id"])

	def test_the_key_belongs_to_the_customer_that_sent_it(self):
		mine = self.sent_ok(idempotency_key="shared-name")
		status, theirs, _response = self.send(
			self.order(idempotency_key="shared-name", shipping_address=self.strangers_address), key="B"
		)
		self.assertEqual(status, 201, theirs)
		self.assertNotEqual(theirs["id"], mine["id"])
		self.assertEqual(frappe.db.get_value("Sales Order", theirs["id"], "customer"), self.second_customer)

	def test_a_refused_order_leaves_the_key_free(self):
		self.refused(
			self.order(idempotency_key="same-key-5", lines=[{"item_code": "ZZ-NO-SUCH-ITEM", "qty": 1}])
		)
		self.assertEqual(self.rows()["A"]["keys"], self.rows_before["A"]["keys"])
		self.assertEqual(self.sent_ok(idempotency_key="same-key-5")["reference"], "PO-1001")

	def test_an_order_the_merchant_removed_is_told_so_not_made_again(self):
		first = self.sent_ok(idempotency_key="same-key-6")
		frappe.delete_doc("Sales Order", first["id"], force=True, ignore_permissions=True)
		self.refused(self.order(idempotency_key="same-key-6"), status=409, code="order_removed")

	def lock_holder(self):
		"""The connection that holds the customer's lock now, or None."""
		return frappe.db.sql("SELECT IS_USED_LOCK(%s)", (orders.lock_name(self.customer),))[0][0]

	def test_a_real_order_is_made_under_the_customers_lock_and_the_lock_is_let_go(self):
		watched = []
		make = orders.make

		def watching(*args, **kwargs):
			watched.append(self.lock_holder() == frappe.db.sql("SELECT CONNECTION_ID()")[0][0])
			return make(*args, **kwargs)

		with mock.patch.object(orders, "make", watching):
			self.sent_ok()
			self.refused(self.order(lines=[{"item_code": "ZZ-NO-SUCH-ITEM", "qty": 1}]))
			self.sent_ok(dry_run=True, reference="PO-1002")
		self.assertEqual(watched, [True, True, False], "a dry run takes no lock")
		self.assertIsNone(self.lock_holder(), "the lock is let go after an order and after a refusal")

	def test_the_order_is_kept_before_the_answer_is_built(self):
		self.sent_ok(idempotency_key="commit-1")
		names = self.committed_by()
		self.assertLess(names.index("one_at_a_time"), names.index("place"), "the view starts after the lock")
		self.assertLess(names.index("place"), names.index("record"), "the order is kept before the journal")
		self.assertIn(("place", True), self.commits, "what is kept holds the order")
		self.refused(self.order(lines=[{"item_code": "ZZ-NO-SUCH-ITEM", "qty": 1}]))
		self.assertNotIn("place", self.committed_by(), "a refusal keeps nothing")
		self.sent_ok(idempotency_key="commit-1")
		self.assertNotIn("place", self.committed_by(), "the first answer again keeps nothing either")
		self.sent_ok(dry_run=True, reference="PO-1002")
		self.assertFalse({"one_at_a_time", "place"} & set(self.committed_by()), "a dry run keeps nothing")

	def test_a_call_that_cannot_have_the_lock_says_to_send_it_again(self):
		real_sql = frappe.db.sql

		def taken(query, *args, **kwargs):
			if "GET_LOCK" in str(query):
				return ((0,),)
			return real_sql(query, *args, **kwargs)

		with mock.patch.object(frappe.db, "sql", side_effect=taken):
			self.refused(self.order(), status=409, code="request_in_progress")
		self.nothing_was_made()

	def test_a_claim_that_made_no_order_is_taken_over_by_the_next_content(self):
		name = orders.hashlib.sha256(json.dumps([self.customer, "stale-1"]).encode()).hexdigest()
		now = frappe.utils.now()
		frappe.db.sql(
			"INSERT INTO `tabCommera Partner Order` (name, customer, idempotency_key, fingerprint, creation, modified, owner)"
			" VALUES (%s, %s, %s, %s, %s, %s, %s)",
			(name, self.customer, "stale-1", "0" * 64, now, now, self.buyer),
		)
		real = self.sent_ok(idempotency_key="stale-1")
		self.assertTrue(real["id"])
		self.assertEqual(frappe.db.get_value(DOCTYPE, name, "sales_order"), real["id"])


class TestTheLedgerForgetsOldKeys(OrderCase):
	def aged(self, key, days):
		name = frappe.db.get_value(DOCTYPE, {"customer": self.customer, "idempotency_key": key})
		self.assertTrue(name, key)
		frappe.db.set_value(DOCTYPE, name, "creation", add_days(now_datetime(), -days), update_modified=False)
		return name

	def a_claim(self, key, days):
		"""A row of the ledger that made no order (a call that ended before it kept one), `days` old."""
		name = hashlib.sha256(json.dumps([self.customer, key]).encode()).hexdigest()
		when, table = add_days(now_datetime(), -days), frappe.qb.DocType(DOCTYPE)
		frappe.qb.into(table).columns(
			table.name,
			table.customer,
			table.idempotency_key,
			table.fingerprint,
			table.creation,
			table.modified,
			table.owner,
		).insert(name, self.customer, key, "x", when, when, "Administrator").run()

	def kept(self, key):
		return bool(frappe.db.exists(DOCTYPE, {"customer": self.customer, "idempotency_key": key}))

	def test_a_key_is_forgotten_after_ninety_days_unless_its_order_waits(
		self,
	):  # role-check: ok the scheduler runs the purge as Administrator in real life
		waiting = self.sent_ok(idempotency_key="key-waiting", reference="PO-W")
		billed = self.sent_ok(idempotency_key="key-billed", reference="PO-B")
		gone = self.sent_ok(idempotency_key="key-gone", reference="PO-G")
		recent = self.sent_ok(idempotency_key="key-recent", reference="PO-R")
		with self.as_user(self.merchant):
			frappe.get_doc("Sales Order", billed["id"]).submit()
		frappe.delete_doc("Sales Order", gone["id"], force=True, ignore_permissions=True)
		for key in ("key-waiting", "key-billed", "key-gone"):
			self.aged(key, 91)
		self.aged("key-recent", 89)
		orders.purge_old_keys()
		self.assertTrue(self.kept("key-waiting"), "a draft still waits for the merchant: its key stays")
		self.assertFalse(self.kept("key-billed"))
		self.assertFalse(self.kept("key-gone"))
		self.assertTrue(self.kept("key-recent"))
		self.assertTrue(frappe.db.exists("Sales Order", waiting["id"]))
		self.assertTrue(frappe.db.exists("Sales Order", recent["id"]))

	def test_a_claim_that_made_no_order_goes_when_old_and_stays_while_young(
		self,
	):  # role-check: ok the scheduler runs the purge as Administrator in real life
		self.a_claim("claim-dead", 91)
		self.a_claim("claim-live", 0)
		orders.purge_old_keys()
		self.assertFalse(self.kept("claim-dead"))
		self.assertTrue(self.kept("claim-live"))

	def test_a_waiting_draft_keeps_answering_its_key_whatever_its_age(
		self,
	):  # role-check: ok the scheduler runs the purge as Administrator in real life
		first = self.sent_ok(idempotency_key="key-old-draft")
		self.aged("key-old-draft", 400)
		orders.purge_old_keys()
		status, answer, _response = self.send(self.order(idempotency_key="key-old-draft"))
		self.assertEqual((status, answer["id"]), (200, first["id"]))

	def test_the_purge_is_a_nightly_job(self):  # role-check: ok a hook read
		from commera import hooks

		self.assertIn(
			"commera.commera_b2b.partner_api.orders.purge_old_keys", hooks.scheduler_events["daily"]
		)


class TestWhatTheShopRefuses(OrderCase):
	def test_an_address_that_is_not_the_customers_is_refused_and_nothing_is_made(self):
		self.refused(self.order(shipping_address=self.strangers_address), code="invalid_address")
		self.refused(self.order(billing_address=self.strangers_address), code="invalid_address")
		self.refused(self.order(shipping_address="ZZ no such address"), code="invalid_address")
		self.refused(self.order(shipping_address=None), code="invalid_order")
		self.nothing_was_made()

	def test_a_disabled_address_is_not_one_to_ship_to(self):
		frappe.db.set_value("Address", self.address, "disabled", 1)
		self.refused(self.order(), code="invalid_address")

	def test_a_reference_stands_behind_one_order_of_a_customer(self):
		first = self.sent_ok(reference="PO-ONE")
		self.refused(self.order(reference="PO-ONE"), code="reference_already_used")
		self.refused(self.order(reference="PO-ONE", dry_run=True), code="reference_already_used")
		self.assertTrue(self.sent_ok(reference="PO-TWO")["id"] != first["id"])
		settings = "Selling Settings"
		before = frappe.db.get_single_value(settings, "allow_against_multiple_purchase_orders")
		self.addCleanup(
			frappe.db.set_single_value, settings, "allow_against_multiple_purchase_orders", before
		)
		self.addCleanup(frappe.clear_document_cache, settings, settings)
		frappe.db.set_single_value(settings, "allow_against_multiple_purchase_orders", 1)
		frappe.clear_document_cache(settings, settings)
		self.assertTrue(self.sent_ok(reference="PO-ONE")["id"])

	def test_an_address_outside_the_market_is_the_shops_refusal(self):
		abroad = self.an_address(self.customer, "9 Far Away", country="Iceland")
		# A shop with no other market ships everywhere: here another market claims Iceland.
		with mock.patch.object(
			AddressCountries, "allows", lambda market, code: normalize_country(code) != "is"
		):
			answer = self.refused(self.order(shipping_address=abroad), code="order_refused")
		self.assertTrue(answer["message"])
		self.nothing_was_made()

	def test_a_frozen_customer_orders_nothing_even_to_try(self):
		frappe.db.set_value("Customer", self.customer, "is_frozen", 1)
		frappe.clear_document_cache("Customer", self.customer)
		self.refused(self.order(), status=403, code="customer_frozen")
		self.refused(self.order(dry_run=True), status=403, code="customer_frozen")
		self.nothing_was_made()

	def test_a_customer_past_the_credit_limit_is_refused_and_a_dry_run_says_so(self):
		customer = frappe.get_doc("Customer", self.customer)
		customer.set(
			"credit_limits",
			[{"company": get_store_company(), "credit_limit": 1, "bypass_credit_limit_check": 0}],
		)
		customer.save(ignore_permissions=True)
		frappe.clear_document_cache("Customer", self.customer)
		self.refused(self.order(), code="credit_limit_exceeded")
		self.refused(self.order(dry_run=True), code="credit_limit_exceeded")
		self.nothing_was_made()

	def test_a_line_the_stock_does_not_cover_is_refused(self):
		def short(codes, warehouse):
			return {code: {"stock_qty": 1, "in_stock": 1, "unlimited": 0} for code in codes}

		with mock.patch("commera.checkout.stock.get_available_stocks", side_effect=short):
			error = self.refused(self.order(lines=[{"item_code": self.code, "qty": 2}]), code="out_of_stock")
			self.assertEqual(error["details"]["items"], [{"item_code": self.code, "requested": 2}])
			self.assertNotIn("Stock", json.dumps(error), "the stock is told through /products, by its scope")
			self.assertFalse(any(char.isdigit() for char in error["message"]))
			self.assertTrue(self.sent_ok(dry_run=True))
		self.nothing_was_made()

	def test_an_item_the_shop_does_not_sell_is_named_by_the_code_sent_and_nothing_else(self):
		error = self.refused(
			self.order(
				lines=[{"item_code": self.code, "qty": 1}, {"item_code": "ZZ-NO-SUCH-ITEM", "qty": 1}]
			),
			code="item_not_for_sale",
		)
		self.assertEqual(error["details"]["items"], ["ZZ-NO-SUCH-ITEM"])
		self.nothing_was_made()

	def test_a_size_the_shop_unticked_is_not_for_sale_here(self):
		"""The checkout refuses it: the partner is told which code, before."""
		with mock.patch("commera.commera_b2b.partner_api.orders.get_variants_off_sale", side_effect=set):
			error = self.refused(self.order(), code="item_not_for_sale")
		self.assertEqual(error["details"]["items"], [self.code])
		self.nothing_was_made()

	def test_a_gift_card_has_no_amount_through_the_api_so_it_is_not_for_sale_here(self):
		offer = {"item_code": self.code, "allow_custom": True, "amounts": []}
		with mock.patch("commera.commera_loyalty.product.get_gift_card_offer", return_value=offer):
			error = self.refused(self.order(), code="item_not_for_sale")
		self.assertEqual(error["details"]["items"], [self.code])
		self.nothing_was_made()

	def test_the_credit_limit_counts_the_orders_waiting_as_drafts(self):
		one = self.sent_ok(dry_run=True)["grand_total"]
		customer = frappe.get_doc("Customer", self.customer)
		customer.set(
			"credit_limits",
			[
				{
					"company": get_store_company(),
					"credit_limit": round(one * 1.5, 2),
					"bypass_credit_limit_check": 0,
				}
			],
		)
		customer.save(ignore_permissions=True)
		frappe.clear_document_cache("Customer", self.customer)
		self.sent_ok()  # one draft fits
		error = self.refused(self.order(reference="PO-1002"), code="credit_limit_exceeded")  # two would not
		self.assertEqual(error["message"], "This order would take the customer past its credit limit.")
		self.refused(self.order(reference="PO-1003", dry_run=True), code="credit_limit_exceeded")
		self.assertEqual(self.rows()["A"]["orders"] - self.rows_before["A"]["orders"], 1)

	def test_the_credit_limit_is_asked_of_the_total_with_the_surcharge_of_the_method(self):
		total = self.sent_ok(dry_run=True)["grand_total"]
		customer = frappe.get_doc("Customer", self.customer)
		limit = [{"company": get_store_company(), "credit_limit": round(total * 1.5, 2)}]
		customer.set("credit_limits", [{**limit[0], "bypass_credit_limit_check": 0}])
		customer.save(ignore_permissions=True)
		frappe.clear_document_cache("Customer", self.customer)

		def surcharge(quotation, method):
			"""A fee as big as the order, put on as the engine puts its own: the same call, any number of times."""
			if quotation.flags.get("plain_total") is None:
				quotation.flags.plain_total = flt(quotation.base_grand_total)
			quotation.base_grand_total = quotation.flags.plain_total + total
			return True

		with (
			mock.patch.object(orders, "apply_method_fee", surcharge, create=True),
			mock.patch("commera.checkout.payments.apply_method_fee", surcharge),
			mock.patch("commera.commera_b2b.method_rules.apply_method_fee", surcharge),
		):
			error = self.refused(self.order(), code="credit_limit_exceeded")
		self.assertEqual(error["message"], "This order would take the customer past its credit limit.")
		self.nothing_was_made()

	def test_the_drafts_waiting_are_counted_in_the_shops_company(self):  # role-check: ok a sum read, no act
		self.sent_ok()
		self.assertGreater(buyer_standing.waiting_total(self.customer, get_store_company()), 0)
		self.assertEqual(buyer_standing.waiting_total(self.customer, "ZZ Another Company"), 0)

	def test_the_cart_counts_the_drafts_the_api_holds_as_the_api_does(self):
		one = self.sent_ok(dry_run=True)["grand_total"]
		customer = frappe.get_doc("Customer", self.customer)
		limit = {
			"company": get_store_company(),
			"credit_limit": round(one * 1.5, 2),
			"bypass_credit_limit_check": 0,
		}
		customer.set("credit_limits", [limit])
		customer.save(ignore_permissions=True)
		frappe.clear_document_cache("Customer", self.customer)
		self.sent_ok()  # one draft waits, and fits
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.ValidationError):  # the buyer's own cart would be the second
			self.the_buyer_checks_out(qty=1, place=True)
		frappe.set_user("Administrator")

	def test_the_reference_is_the_purchase_order_number_of_a_wholesale_cart(self):
		wholesale = frappe._dict(commera_is_wholesale=1, db_set=mock.Mock())
		shop_settings = mock.Mock(get=lambda name: 1)
		with mock.patch.object(frappe, "get_cached_doc", return_value=shop_settings):
			orders.set_purchase_order_number(wholesale, {"reference": "PO-9"})
			wholesale.db_set.assert_called_once_with("commera_b2b_po_no", "PO-9", update_modified=False)
			with self.assertRaises(orders.ApiError) as asked:
				orders.set_purchase_order_number(wholesale, {"reference": None})
			self.assertEqual(asked.exception.details, {"field": "reference"})
			retail = frappe._dict(commera_is_wholesale=0, db_set=mock.Mock())
			orders.set_purchase_order_number(retail, {"reference": None})
			orders.set_purchase_order_number(retail, {"reference": "PO-9"})
			retail.db_set.assert_not_called()

	def test_a_product_the_shop_of_the_access_does_not_sell_is_refused(self):
		if not has_shops():
			self.skipTest("the shops of the theme are not installed on this bench")
		list_for(self.other.name, ELSEWHERE)
		self.refused(self.order(lines=[{"item_code": self.other.sizes[0].item_code, "qty": 1}]))
		self.nothing_was_made()

	def test_the_shop_that_asks_for_its_terms_gets_them_accepted_in_words(self):
		frappe.db.set_single_value("Commera Settings", TERMS_SETTING, self.terms())
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.refused(self.order(), code="terms_not_accepted")
		self.refused(self.order(accept_terms=False), code="terms_not_accepted")
		real = self.sent_ok(accept_terms=True)
		self.assertTrue(frappe.db.get_value("Sales Order", real["id"], ACCEPTED_FIELD))

	def terms(self):
		name = f"ZZ Partner Terms {self.suffix}"
		if not frappe.db.exists("Terms and Conditions", name):
			frappe.get_doc(
				{"doctype": "Terms and Conditions", "title": name, "terms": "Pay on time.", "selling": 1}
			).insert(ignore_permissions=True)
		return name

	def test_a_delivery_option_that_does_not_exist_is_refused(self):
		self.refused(self.order(delivery_option="Teleport"), code="delivery_option_unknown")


class TestConfirmingAtOnce(OrderCase):
	def test_when_the_merchant_allows_it_the_order_is_placed_as_the_cart_places_it(self):
		self.change(self.customer, auto_confirm_orders=1)
		real = self.sent_ok()
		order = frappe.get_doc("Sales Order", real["id"])
		self.assertEqual(order.docstatus, 1)
		self.assertTrue(order.commera_via_api)
		self.assertTrue(real["submitted"])
		self.assertFalse(real["awaiting_confirmation"])
		self.assertTrue(frappe.db.exists("Sales Invoice Item", {"sales_order": order.name}))

	def test_a_dry_run_confirms_nothing_even_then(self):
		self.change(self.customer, auto_confirm_orders=1)
		before = self.rows()
		self.assertTrue(self.sent_ok(dry_run=True)["dry_run"])
		self.assertEqual(self.rows(), before)

	def test_the_owners_cart_keeps_its_lines_when_an_order_is_confirmed_at_once(self):
		self.change(self.customer, auto_confirm_orders=1)
		frappe.set_user(self.buyer)
		self.in_the_shop()
		cart_sdk.add_lines([{"item_code": self.code, "qty": 3}])
		frappe.set_user("Administrator")
		self.sent_ok()
		frappe.set_user(self.buyer)
		self.assertEqual([(line.item_code, line.qty) for line in get_session_cart().lines], [(self.code, 3)])


class TestTheMerchantsClick(OrderCase):
	"""A draft is placed unpaid and unbilled; the merchant's submit asks for the money as the cart's checkout does."""

	def test_a_transfer_draft_is_held_with_its_payment_request_when_the_merchant_confirms_it(self):
		save_payment_integration("on_account", 0, {})
		real = self.sent_ok()
		self.assertFalse(get_open_request(real["id"]))
		with self.as_user(self.merchant):
			confirm_order(real["id"])
		order = frappe.get_doc("Sales Order", real["id"])
		self.assertEqual((order.docstatus, order.status), (1, "On Hold"))
		self.assertEqual(frappe.db.count("Payment Request", {"reference_name": order.name}), 1)
		self.assertFalse(frappe.db.exists("Sales Invoice Item", {"sales_order": order.name}))

	def test_an_account_draft_is_billed_when_the_merchant_submits_it(self):
		own = self.the_buyer_checks_out(qty=1, place=True)  # what the cart makes of the same order
		real = self.sent_ok()
		self.assertFalse(frappe.db.exists("Sales Invoice Item", {"sales_order": real["id"]}))
		with self.as_user(self.merchant):
			submitted = frappe.get_doc("Sales Order", real["id"])
			submitted.submit()
		billed = frappe.get_all("Sales Invoice Item", {"sales_order": real["id"]}, pluck="parent")
		self.assertEqual(len(set(billed)), 1)
		self.assertEqual(
			frappe.db.get_value("Sales Order", real["id"], "status"),
			frappe.db.get_value("Sales Order", own.name, "status"),
		)
		self.assertEqual(submitted.status, frappe.db.get_value("Sales Order", real["id"], "status"))

	def test_the_click_bills_and_holds_in_the_language_of_the_order(self):
		langs = []

		def watching(real):
			def inner(*args, **kwargs):
				langs.append(frappe.local.lang)
				return real(*args, **kwargs)

			return inner

		billed = self.sent_ok()["id"]
		save_payment_integration("on_account", 0, {})
		held = self.sent_ok(reference="PO-1002")["id"]
		for name in (billed, held):
			frappe.db.set_value("Sales Order", name, "language", "de")
		with (
			mock.patch.object(orders, "create_sales_invoice", watching(orders.create_sales_invoice)),
			mock.patch.object(orders, "hold_for_payment", watching(orders.hold_for_payment)),
			self.as_user(self.merchant),
		):
			for name in (billed, held):
				confirm_order(name)
		self.assertEqual(langs, ["de", "de"])

	def test_an_order_confirmed_at_once_is_settled_once(self):
		self.change(self.customer, auto_confirm_orders=1)
		billed = self.sent_ok()["id"]
		self.assertEqual(
			len(set(frappe.get_all("Sales Invoice Item", {"sales_order": billed}, pluck="parent"))), 1
		)
		save_payment_integration("on_account", 0, {})
		held = self.sent_ok(reference="PO-1002")["id"]
		self.assertEqual(frappe.db.get_value("Sales Order", held, "status"), "On Hold")
		self.assertEqual(frappe.db.count("Payment Request", {"reference_name": held}), 1)


class TestTheAddressesOfTheCustomer(OrderCase):
	def test_the_key_reads_its_customers_addresses_and_no_one_elses(self):
		status, body, _response = self.get("addresses")
		self.assertEqual(status, 200, body)
		names = {row["id"] for row in body["addresses"]}
		self.assertIn(self.address, names)
		self.assertNotIn(self.strangers_address, names)
		self.assertEqual(self.get("addresses", key="B")[1]["addresses"][0]["id"], self.strangers_address)

	def test_an_address_is_read_without_phone_or_mail(self):
		row = next(row for row in self.get("addresses")[1]["addresses"] if row["id"] == self.address)
		self.assertTrue({"line1", "city", "country"} <= set(row))
		self.assertFalse({"phone", "email", "email_id"} & set(row))

	def test_reading_addresses_needs_the_send_scope(self):
		self.change(self.customer, scope_send_orders=0)
		self.assertEqual(self.get("addresses")[0], 403)
