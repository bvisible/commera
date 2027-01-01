# //// Neoffice — added file (no upstream equivalent)
"""A shop whose warehouse is a group: it counts what the whole group holds, and its orders name a warehouse of the group.
ERPNext refuses a group on an order line, and the order is made after the card is charged."""

import unittest
from unittest.mock import patch

import frappe
from erpnext.stock.utils import get_or_make_bin
from frappe.tests import IntegrationTestCase

from commera.api.admin import stock_sources
from commera.catalog.stock import get_available_stocks
from commera.checkout.placement import place_cod_order
from commera.checkout.review import validate_cart
from commera.commera_b2b import terms
from commera.doctype_owner import is_doctype_loadable
from commera.multi_warehouse import procurement
from commera.multi_warehouse import sources as engine
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import STORE_ORDER_TYPE
from commera.tests import ignore_erp_rule_options, test_quote_payment_methods, test_stock_sources
from commera.tests import test_payment_hooks as hooks
from commera.tests import test_swiss_payments as swiss
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_the_stock_engine_lives_in_commera import make_item
from commera.unplaced_payments import FLAG
from commera.webshop_catalog import order_warehouses, sources, stock

REFUSED = "cannot be ordered right now"


def make_warehouse(label: str, company: str = hooks.COMPANY, **values) -> str:
	name = f"ZZ {label} {frappe.generate_hash(length=6)}"
	warehouse = {"doctype": "Warehouse", "warehouse_name": name, "company": company, **values}
	return frappe.get_doc(warehouse).insert(ignore_permissions=True).name


def switch_off(*warehouses: str):
	for name in warehouses:
		frappe.db.set_value("Warehouse", name, "disabled", 1)
		frappe.clear_document_cache("Warehouse", name)


def sell_from(warehouse: str | None):
	frappe.db.set_single_value("Commera Settings", "ecommerce_warehouse", warehouse)
	frappe.clear_document_cache("Commera Settings", "Commera Settings")


def make_bundle(item_code: str, *parts) -> str:
	"""The item is sold as these parts, and keeps no stock of its own."""
	frappe.db.set_value("Item", item_code, "is_stock_item", 0)
	frappe.clear_document_cache("Item", item_code)
	rows = [{"item_code": code, "qty": qty} for code, qty in parts]
	bundle = {"doctype": "Product Bundle", "new_item_code": item_code, "items": rows}
	return frappe.get_doc(bundle).insert(ignore_permissions=True).name


def name_its_own(item_code: str, warehouse: str):
	frappe.db.delete("Item Default", {"parent": item_code})
	row = {"doctype": "Item Default", "parent": item_code, "parenttype": "Item"}
	row.update(parentfield="item_defaults", company=hooks.COMPANY, default_warehouse=warehouse)
	frappe.get_doc(row).db_insert()
	frappe.clear_document_cache("Item", item_code)


class GroupCase(swiss.SwissGatewayCase):
	"""The buyer pays with a card, and the provider's word makes the order."""

	def setUp(self):
		super().setUp()
		self.enable_gateway("payrexx")
		self.group = make_warehouse("Group", is_group=1)
		self.first, self.second = (
			make_warehouse(label, parent_warehouse=self.group) for label in ("First", "Second")
		)
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		sell_from(self.group)
		self.sold_from = self.group
		self.stock = {self.first: 1, self.second: 5}

	def create_item(self) -> str:
		item_code = super().create_item()
		frappe.db.set_value("Item", item_code, "is_stock_item", 1)
		frappe.clear_document_cache("Item", item_code)
		for warehouse, qty in self.stock.items():
			frappe.db.set_value("Bin", get_or_make_bin(item_code, warehouse), "actual_qty", qty)
		return item_code

	def create_cart_quotation(self):
		"""Two of the item, sold from the warehouse of the shop as the checkout writes them."""
		quotation = super().create_cart_quotation()
		for line in quotation.items:
			line.warehouse = self.sold_from
		quotation.save(ignore_permissions=True)
		return quotation

	def make_cart(self):
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		return self.create_cart_quotation()

	def compare(self, change=None) -> list[str]:
		"""The orders of a paid cart. What the buyer reads before paying is held to what ERPNext does of it after."""
		quotation, request = self.make_quotation_and_request()
		if change:
			change()
		said = None
		with self.set_user("Guest"):
			try:
				order_warehouses.refuse_what_the_erp_would(quotation)
			except frappe.ValidationError as refusal:
				said = str(refusal)
		self.settle(request)
		orders = self.submitted_sales_orders(quotation.name)
		self.assertEqual(bool(orders), not said, said)
		return orders

	def get_warehouses(self, order: str) -> list[str]:
		return frappe.get_all("Sales Order Item", {"parent": order}, pluck="warehouse", order_by="idx")


class TestAPaidCart(GroupCase):
	def pay(self) -> str:
		quotation, request = self.make_quotation_and_request()
		self.settle(request)
		self.assertEqual((request.status, request.get(FLAG)), ("Paid", None))
		[order] = self.submitted_sales_orders(quotation.name)
		self.assertEqual((request.ref_doctype, request.ref_docname), ("Sales Order", order))
		return order

	def test_the_order_leaves_from_the_warehouse_that_holds_the_goods(self):
		order = self.pay()
		self.assertEqual(self.get_warehouses(order), [self.second])
		self.assertEqual(len(self.submitted_sales_invoices(order)), 1)

	def test_the_shop_still_counts_the_whole_group(self):
		self.pay()
		counted = get_available_stocks([self.item_code], self.group)[self.item_code]
		self.assertEqual(counted["stock_qty"], 4)

	def test_goods_spread_over_the_group_are_ordered_from_its_first_warehouse_and_not_sold_again(self):
		self.stock = {self.first: 1, self.second: 2}
		self.assertEqual(self.get_warehouses(self.pay()), [self.second])
		self.stock = {self.first: 1, self.second: 1}
		self.assertEqual(self.get_warehouses(self.pay()), [self.first])
		counted = get_available_stocks([self.item_code], self.group)[self.item_code]
		self.assertEqual((counted["stock_qty"], counted["in_stock"]), (0, 0))
		self.assertEqual(engine.get_bin_quantity(self.item_code, self.group), 0)

	def test_a_warehouse_switched_off_takes_no_order(self):
		self.stock = {self.first: 5, self.second: 1}
		switch_off(self.first)
		self.assertEqual(self.get_warehouses(self.pay()), [self.second])

	def test_an_order_paid_on_delivery_too(self):
		frappe.db.set_single_value("Commera Settings", "cod_enabled", 1)
		quotation = self.make_cart()
		self.contact_person = quotation.contact_person
		hooks.TestPaymentHookIdempotency.address_in_checkout(self, quotation)
		ignore_erp_rule_options(self)
		with patch.object(terms, "get_checkout_terms", return_value=None):  # accepted, had the shop any
			with self.set_user("Guest"):
				order = place_cod_order(quotation.name)
		self.assertEqual(self.get_warehouses(order.name), [self.second])


class TestBeforeThePayment(GroupCase):
	"""What the ERP would refuse once the money is taken is said to the buyer first."""

	def check(self, quotation):
		with self.set_user("Guest"):
			validate_cart(quotation)

	def refuse(self, quotation):
		with patch.object(frappe, "log_error") as logged:
			with self.assertRaisesRegex(frappe.ValidationError, REFUSED) as refusal:
				self.check(quotation)
		self.assertIn("ZZ Payment Hook Item", str(refusal.exception))
		self.assertNotIn(self.group, str(refusal.exception))  # not for the buyer
		self.assertTrue(any(self.group in str(call) for call in logged.call_args_list))

	def test_a_group_with_a_warehouse_in_use_is_paid(self):
		self.check(self.make_cart())

	def test_a_group_whose_warehouses_are_all_switched_off_is_not(self):
		quotation = self.make_cart()
		switch_off(self.first, self.second)
		self.refuse(quotation)

	def test_a_warehouse_the_erp_refuses_is_not(self):
		"""A line that names one warehouse is held to the same rule."""
		company = frappe.db.get_value("Company", {"name": ["!=", hooks.COMPANY]})
		elsewhere = make_warehouse("Elsewhere", company) if company else None
		off = make_warehouse("Off")
		switch_off(off)
		for name in filter(None, (off, elsewhere)):
			with self.subTest(warehouse=name):
				quotation = self.make_cart()
				self.group = quotation.items[0].warehouse = name
				frappe.db.set_value("Bin", get_or_make_bin(self.item_code, name), "actual_qty", 5)
				sell_from(name)
				self.refuse(quotation)

	def test_a_part_of_a_bundle_the_erp_would_refuse_is_not(self):
		"""A part kept out of stock leaves from the warehouse its own item names, whatever the line says."""
		off = make_warehouse("Off")
		self.stock = {self.second: 5}
		held, service = self.create_item(), hooks.TestPaymentHookIdempotency.create_item(self)
		quotation = self.make_cart()
		make_bundle(self.item_code, (held, 1), (service, 1))
		self.check(quotation)
		name_its_own(service, off)
		self.check(quotation)
		switch_off(off)
		with self.assertRaisesRegex(frappe.ValidationError, REFUSED):
			self.check(quotation)

	def test_a_part_the_cart_placed_elsewhere_is_held_to_that_place(self):
		off = make_warehouse("Off")
		held = self.create_item()
		quotation = self.make_cart()
		make_bundle(self.item_code, (held, 1))
		quotation.save(ignore_permissions=True)
		self.assertEqual([part.warehouse for part in quotation.packed_items], [self.group])
		self.check(quotation)
		quotation.packed_items[0].warehouse = off
		self.check(quotation)
		switch_off(off)
		with self.assertRaisesRegex(frappe.ValidationError, REFUSED):
			self.check(quotation)


class TestAPaidBundle(GroupCase):
	"""Two lines of one bundle: a part in stock, and one kept out of stock whose item names its own warehouse."""

	def setUp(self):
		super().setUp()
		self.stock = {self.first: 1, self.second: 9}
		self.own = make_warehouse("Own")

	def create_item(self) -> str:
		self.held, self.service = super().create_item(), hooks.TestPaymentHookIdempotency.create_item(self)
		name_its_own(self.service, self.own)
		self.bundle = hooks.TestPaymentHookIdempotency.create_item(self)
		self.recipe = make_bundle(self.bundle, (self.held, 1), (self.service, 1))
		return self.bundle

	def create_cart_quotation(self):
		quotation = super().create_cart_quotation()
		line = quotation.items[0]
		quotation.append(
			"items", {field: line.get(field) for field in ("item_code", "qty", "rate", "warehouse")}
		)
		quotation.save(ignore_permissions=True)
		return quotation

	def leave_the_bundle(self):
		frappe.db.delete("Product Bundle Item", {"parent": self.recipe, "item_code": self.service})

	def test_its_parts_leave_from_the_group_and_from_their_own_place(self):
		[order] = self.compare()
		packed = frappe.get_all("Packed Item", {"parent": order}, ["item_code", "warehouse"], as_list=True)
		parts = [(self.held, self.second), (self.service, self.own)]
		self.assertEqual(sorted(tuple(row) for row in packed), sorted(parts * 2))

	def test_what_the_erp_refuses_of_a_part_is_said_first(self):
		self.assertEqual(self.compare(lambda: switch_off(self.own)), [])

	def test_a_part_that_has_left_the_bundle_since_still_comes_along(self):
		self.assertEqual(len(self.compare(self.leave_the_bundle)), 1)
		self.assertEqual(self.compare(lambda: (self.leave_the_bundle(), switch_off(self.own))), [])


class TestALineThatNamesNoWarehouse(GroupCase):
	"""The shop names none. What is said before the payment is held to what ERPNext then does of the paid order."""

	def setUp(self):
		super().setUp()
		sell_from(None)
		self.sold_from, self.values = None, {}
		self.name_default(None)

	def name_default(self, warehouse: str | None):
		"""Where ERPNext keeps it: its Stock Settings on 15, the company on 16."""
		if frappe.get_meta("Stock Settings").has_field("default_warehouse"):
			frappe.db.set_single_value("Stock Settings", "default_warehouse", warehouse)
		else:
			frappe.db.set_value("Company", hooks.COMPANY, "default_warehouse", warehouse)
			frappe.clear_document_cache("Company", hooks.COMPANY)

	def create_item(self) -> str:
		item_code = super().create_item()
		# ERPNext 15 writes the default warehouse of a site on each new item, which then names its own.
		frappe.db.delete("Item Default", {"parent": item_code})
		frappe.db.set_value("Item", item_code, self.values)
		frappe.clear_document_cache("Item", item_code)
		return item_code

	def is_ordered(self, **values) -> bool:
		self.values = {"is_stock_item": 1, **values}
		return bool(self.compare())

	def test_goods_nobody_places_are_refused_and_what_needs_no_place_is_not(self):
		self.assertFalse(self.is_ordered())
		self.assertTrue(self.is_ordered(is_stock_item=0))

	def test_what_the_supplier_delivers_needs_a_place_all_the_same(self):
		"""ERPNext reads that box of the item on the desk only: the line of a cart does not carry it."""
		self.assertFalse(self.is_ordered(delivered_by_supplier=1))
		self.name_default(self.second)
		self.assertTrue(self.is_ordered(delivered_by_supplier=1))

	def test_the_default_of_the_erp_is_taken_a_group_included(self):
		for name in (self.second, self.group):
			self.name_default(name)
			self.assertTrue(self.is_ordered())
		switch_off(self.first, self.second)
		self.assertFalse(self.is_ordered())

	def test_the_default_of_another_company_is_not_taken(self):
		company = frappe.db.get_value("Company", {"name": ["!=", hooks.COMPANY]})
		if not company or not frappe.get_meta("Stock Settings").has_field("default_warehouse"):
			self.skipTest("ERPNext 16 keeps one for each company")
		self.name_default(make_warehouse("Elsewhere", company))
		self.assertTrue(self.is_ordered(is_stock_item=0))


class TestWhatIsOwed(GroupCase):
	"""An order spread over the group names one warehouse, and the others hold a part of its goods."""

	def setUp(self):
		super().setUp()
		self.stock = {self.first: 1, self.second: 1}

	def order(self) -> str:
		quotation, request = self.make_quotation_and_request()
		self.settle(request)
		[order] = self.submitted_sales_orders(quotation.name)
		self.assertEqual(self.get_warehouses(order), [self.first])
		return order

	def read(self, item_code: str) -> float:
		return stock.get_owed_to_shoppers([item_code], self.first).get(item_code, 0)

	def test_what_is_delivered_or_closed_is_no_longer_owed(self):
		order = self.order()
		self.assertEqual(self.read(self.item_code), 2)
		frappe.db.set_value("Sales Order Item", {"parent": order}, "delivered_qty", 1)
		self.assertEqual(self.read(self.item_code), 1)
		frappe.db.set_value("Sales Order", order, "status", "Closed")
		self.assertEqual(self.read(self.item_code), 0)

	def test_an_order_of_the_desk_owes_nothing_to_a_shopper(self):
		frappe.db.set_value("Sales Order", self.order(), "order_type", "Sales")
		self.assertEqual(self.read(self.item_code), 0)

	def test_the_parts_of_a_bundle_are_owed_too(self):
		part, bundle = self.create_item(), self.create_item()
		make_bundle(bundle, (part, 1))
		with patch.object(self, "create_item", return_value=bundle):
			order = self.order()
		packed = frappe.get_all("Packed Item", {"parent": order}, ["item_code", "warehouse"], as_list=True)
		self.assertEqual([tuple(row) for row in packed], [(part, self.first)])
		self.assertEqual(self.read(part), 2)
		self.assertEqual(get_available_stocks([bundle], self.group)[bundle]["stock_qty"], 0)


class TestTheWarehouseOfALine(GroupCase):
	"""Sales Order before_insert, on every order of the shop."""

	def make_order(self, *lines, **values):
		order = frappe.new_doc("Sales Order")
		order.update({"company": hooks.COMPANY, "order_type": STORE_ORDER_TYPE, **values})
		for line in lines:
			order.append("items", {"conversion_factor": 1, "warehouse": self.group, **line})
		order.run_method("before_insert")
		return [line.warehouse for line in order.items]

	def test_two_lines_do_not_take_the_same_goods(self):
		self.stock = {self.first: 3, self.second: 3}
		item = {"item_code": self.create_item(), "qty": 2}
		self.assertEqual(self.make_order(item, item), [self.first, self.second])
		self.assertEqual(self.make_order(item, {**item, "warehouse": self.first}), [self.second, self.first])

	def test_a_box_takes_what_it_holds(self):
		self.stock = {self.first: 5, self.second: 12}
		item = self.create_item()
		self.assertEqual(
			self.make_order({"item_code": item, "qty": 1, "conversion_factor": 12}), [self.second]
		)

	def test_a_bundle_leaves_from_where_all_its_parts_are(self):
		self.stock = {self.first: 9, self.second: 9}
		one = self.create_item()
		self.stock = {self.first: 1, self.second: 4}
		bundle = make_bundle(self.create_item(), (one, 1), (self.create_item(), 2))
		self.assertEqual(self.make_order({"item_code": bundle, "qty": 2}), [self.second])
		self.assertEqual(self.make_order({"item_code": bundle, "qty": 3}), [self.first])

	def test_an_item_kept_out_of_stock_takes_the_first(self):
		service = hooks.TestPaymentHookIdempotency.create_item(self)
		self.assertEqual(self.make_order({"item_code": service, "qty": 2}), [self.first])

	def test_goods_set_aside_for_another_order_are_not_there(self):
		self.stock = {self.first: 3, self.second: 3}
		item = self.create_item()
		frappe.db.set_value("Bin", {"item_code": item, "warehouse": self.first}, "reserved_qty", 2)
		self.assertEqual(self.make_order({"item_code": item, "qty": 2}), [self.second])

	def test_groups_in_the_group_are_searched_too(self):
		inner = make_warehouse("Inner", parent_warehouse=self.group, is_group=1)
		deep = make_warehouse("Deep", parent_warehouse=inner)
		self.stock = {self.first: 1, deep: 5}
		self.assertEqual(self.make_order({"item_code": self.create_item(), "qty": 2}), [deep])

	def test_an_order_collected_in_store_is_held_there_when_it_can_be(self):
		place = make_warehouse("Place")
		self.stock = {self.second: 5, place: 5}
		item = {"item_code": self.create_item(), "qty": 5}
		collected = {"custom_is_store_pickup": 1, "custom_store": place}
		self.assertEqual(self.make_order(item, **collected), [place])
		self.assertEqual(self.make_order({**item, "qty": 6}, **collected), [self.first])

	def test_the_parts_of_a_bundle_never_name_the_group(self):
		"""ERPNext copies them from the cart, with the warehouse they had there: a line held elsewhere since included."""
		bundle = make_bundle(self.create_item(), (self.create_item(), 1))
		for warehouse in (self.group, self.second):
			order = frappe.new_doc("Sales Order")
			order.update({"company": hooks.COMPANY, "order_type": STORE_ORDER_TYPE})
			order.append(
				"items", {"item_code": bundle, "qty": 1, "conversion_factor": 1, "warehouse": warehouse}
			)
			for name in (self.group, self.first):
				order.append("packed_items", {"warehouse": name})
			order.run_method("before_insert")
			self.assertEqual([part.warehouse for part in order.packed_items], [None, self.first])
		# Frappe 15 gives no warehouse to the parts of an order that amends another: ERPNext refuses the group.
		order = frappe.new_doc("Sales Order")
		order.update({"company": hooks.COMPANY, "order_type": STORE_ORDER_TYPE, "amended_from": "SO-1"})
		order.append("packed_items", {"warehouse": self.group})
		order.run_method("before_insert")
		self.assertEqual(order.packed_items[0].warehouse, self.group)

	def test_an_order_of_the_desk_is_left_as_typed(self):
		item = {"item_code": self.create_item(), "qty": 2}
		self.assertEqual(self.make_order(item, order_type="Sales"), [self.group])

	def test_a_group_with_nothing_in_use_is_left_for_the_erp_to_refuse(self):
		switch_off(self.first, self.second)
		self.assertEqual(self.make_order({"item_code": self.create_item(), "qty": 2}), [self.group])


class TestAnAcceptedQuote(test_quote_payment_methods.TestQuotePaidWithoutAGateway):
	"""A quote is paid by its own path."""

	# What it takes from there is the quote and its buyer: those tests are played there.
	locals().update(
		dict.fromkeys(
			filter(
				lambda name: name.startswith("test_"),
				dir(test_quote_payment_methods.TestQuotePaidWithoutAGateway),
			)
		)
	)

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(frappe.db.rollback)

	def setUp(self):
		# The site it is played on may name the QR bill of another company.
		frappe.db.set_single_value(test_quote_payment_methods.TRANSFER_SETTINGS, "mode_of_payment", None)
		super().setUp()
		self.group = make_warehouse("Group", self.company, is_group=1)
		self.first, self.warehouse = (
			make_warehouse(label, self.company, parent_warehouse=self.group) for label in ("First", "Second")
		)
		frappe.db.set_value("Bin", get_or_make_bin(self.item, self.warehouse), "actual_qty", 5)
		sell_from(self.group)

	def test_a_quote_is_ordered_from_the_warehouse_that_holds_the_goods(self):
		order = self.pay(test_quote_payment_methods.TRANSFER)
		self.assertEqual([line.warehouse for line in order.items], [self.warehouse])

	def test_a_quote_the_erp_refuses_is_not_paid(self):  # role-check: ok quoted() leaves the buyer signed in
		name = self.quoted()
		switch_off(self.first, self.warehouse)
		with self.assertRaisesRegex(frappe.ValidationError, REFUSED):
			test_quote_payment_methods.b2b_api.start_quote_payment(name, test_quote_payment_methods.TRANSFER)


class TestAGroupAmongSeveralStocks(GroupCase):
	"""An order line names a warehouse of the group: the stock it was sold from is still the group."""

	def setUp(self):
		super().setUp()
		self.supplier = make_warehouse("Supplier", is_group=1)
		self.shelf = make_warehouse("Shelf", parent_warehouse=self.supplier)
		self.engine = test_stock_sources.FakeEngine(self.group, self.supplier)
		patcher = patch.object(sources, "get_engine", lambda: self.engine)
		patcher.start()
		self.addCleanup(patcher.stop)

	def create_item(self) -> str:
		item_code = super().create_item()
		self.engine.quantities[item_code] = {self.group: 6, self.supplier: 9}
		return item_code

	def test_a_warehouse_of_the_group_that_is_a_stock_of_its_own_is_left_to_it(self):
		self.engine.rows[self.first] = frappe._dict(self.engine.rows[self.supplier], warehouse=self.first)
		self.stock = {self.first: 9, self.second: 5}
		self.assertEqual(self.order().items[0].warehouse, self.second)

	def test_it_is_named_when_it_alone_holds_the_goods_and_its_debt_is_its_own(self):
		self.engine.rows[self.first] = frappe._dict(self.engine.rows[self.supplier], warehouse=self.first)
		self.stock = {self.first: 9, self.second: 1}
		self.assertEqual(self.order().items[0].warehouse, self.first)
		self.assertEqual(stock.get_owed_to_shoppers([self.item_code], self.first), {})

	def order(self):
		quotation, request = self.make_quotation_and_request()
		self.settle(request)
		[order] = self.submitted_sales_orders(quotation.name)
		return frappe.get_doc("Sales Order", order)

	def test_the_buyer_and_the_merchant_still_read_which_stock_it_is(self):
		from commera.webshop_catalog.supply import read_line_supply

		[line] = self.order().items
		self.assertEqual(line.warehouse, self.second)
		self.assertIn("Store", sources.get_order_line_notes([line.name]).get(line.name, ""))
		self.assertEqual(read_line_supply(line.parent)[line.name].label, "Store")

	def test_the_goods_of_a_supplier_are_still_bought(self):  # role-check: ok the shop buys in its own name
		self.stock, self.sold_from = {self.shelf: 9}, self.supplier
		order = self.order()
		self.assertEqual(order.items[0].warehouse, self.shelf)
		maker = {"doctype": "Supplier", "supplier_name": f"ZZ {frappe.generate_hash(length=6)}"}
		row = frappe._dict(self.engine.rows[self.supplier])
		row.supplier = frappe.get_doc(maker).insert(ignore_permissions=True).name
		self.engine.rows[self.supplier] = row
		with (
			patch.object(procurement, "get_source_map", return_value=self.engine.rows),
			patch.object(procurement, "_make_purchase_order") as bought,
		):
			procurement._process(order, frappe._dict(procurement_mode="Purchase Order"), linked=True)
		self.assertEqual([call.args[1] for call in bought.call_args_list], [row.supplier])

	def test_what_is_bought_is_received_in_a_warehouse_of_the_shop(self):
		"""The page of the item names the group, which ERPNext refuses on a purchase too."""
		[line] = self.order().items
		with patch.object(procurement, "get_primary_warehouse", return_value=self.group):
			payload = procurement._line_payload(
				frappe._dict(company=hooks.COMPANY), line, frappe._dict(), linked=False
			)
		self.assertEqual(payload["warehouse"], self.first)

	def test_a_line_moved_out_of_the_group_is_no_longer_its(self):
		[line] = self.order().items
		frappe.db.set_value("Sales Order Item", line.name, "warehouse", make_warehouse("Other"))
		self.assertEqual(sources.get_order_line_notes([line.name]), {})


class TestWhatTheMerchantReads(IntegrationTestCase):
	"""The settings, under « Stock and sources », say where the shop counts, and what stops its orders."""

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		if is_doctype_loadable("Webshop Settings"):  # one stock, whatever the site has
			frappe.db.set_single_value("Webshop Settings", "enable_multi_warehouse", 0)
			self.addCleanup(frappe.clear_document_cache, "Webshop Settings", "Webshop Settings")
		self.company = frappe.get_cached_doc("Commera Settings").company
		self.group = make_warehouse("Group", self.company, is_group=1)
		self.leaves = [
			make_warehouse(label, self.company, parent_warehouse=self.group) for label in ("First", "Second")
		]

	def read(self) -> dict:
		with self.set_user(make_staff_user(COMMERA_ADMIN)):
			return stock_sources.get_stock_settings()["shop"]

	def test_a_group_is_read_with_its_warehouses(self):
		sell_from(self.group)
		shop = self.read()
		names = [frappe.db.get_value("Warehouse", name, "warehouse_name") for name in self.leaves]
		self.assertEqual((shop["is_group"], shop["warehouses"], shop["problems"]), (1, names, []))
		switch_off(self.leaves[0])
		self.assertEqual(self.read()["warehouses"], names[1:])

	def test_what_stops_the_orders_is_said(self):
		company = frappe.db.get_value("Company", {"name": ["!=", self.company]})
		off = make_warehouse("Off", self.company)
		switch_off(off, *self.leaves)
		elsewhere = [(make_warehouse("Elsewhere", company), "another company")] if company else []
		for name, problem in [(self.group, "no warehouse in use"), (off, "switched off"), *elsewhere]:
			with self.subTest(problem=problem):
				sell_from(name)
				[said] = self.read()["problems"]
				label = frappe.db.get_value("Warehouse", name, "warehouse_name")
				self.assertEqual((said["warehouse"], said["label"]), (name, label))
				self.assertIn(problem, said["problem"])

	@unittest.skipUnless(is_doctype_loadable("Webshop Settings"), "this site has no settings of the shop")
	def test_with_several_stocks_what_stops_each_of_them_is_said_too(self):
		"""The one of a source, and the one the page of a product names."""
		source, page = (make_warehouse(label, self.company) for label in ("Source", "Page"))
		settings = frappe.get_doc("Webshop Settings")
		settings.enable_multi_warehouse = 1
		settings.set("warehouse_sources", [{"warehouse": source, "display_label": "Source"}])
		settings.save(ignore_permissions=True)
		item = make_item()
		described = {"doctype": "Website Item", "item_code": item, "web_item_name": item, "published": 1}
		frappe.get_doc({**described, "website_warehouse": page}).insert(ignore_permissions=True)
		switch_off(source, page)
		said = {row["warehouse"] for row in self.read()["problems"]}
		self.assertLessEqual({source, page}, said)
		# A page of services names one for nothing.
		frappe.db.set_value("Item", item, "is_stock_item", 0)
		self.assertNotIn(page, {row["warehouse"] for row in self.read()["problems"]})

	def test_one_warehouse_in_use_has_no_problem(self):
		sell_from(self.leaves[0])
		shop = self.read()
		self.assertEqual((shop["is_group"], shop["warehouses"], shop["problems"]), (0, [], []))

	def test_it_is_read_without_the_several_stocks_too(self):
		sell_from(self.group)
		with patch.object(stock_sources, "is_available", return_value=False):
			self.assertEqual(self.read()["is_group"], 1)
