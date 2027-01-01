# //// Neoffice — added file (no upstream equivalent). An order its buyer collects in store: ready, handed over, paid at the counter.
"""The order is prepared as Administrator; setting its goods aside, handing them over and taking the money are the merchant's acts."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.stock_balance import get_reserved_qty, update_bin_qty
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt, getdate, now_datetime

from commera.api.admin import fulfilment, neo_pickup, orders
from commera.api.admin.payments import save_payment_integration
from commera.api.admin.refunds import get_sales_order_refund_status
from commera.commera_b2b.offline import PICKUP
from commera.emails import notifications
from commera.orders import erp_delivery, till
from commera.orders import neo_pickup as pickup
from commera.orders.invoicing import get_order_due
from commera.orders.refunds import get_order_payments
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.roles import COMMERA_ADMIN
from commera.shop_themes.neo_orders_view import is_payable
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.stand_ins import stand_in
from commera.tests.test_account_papers import pay
from commera.tests.test_admin_fulfilment import locking_reads_before_insert, record_queries
from commera.tests.test_admin_orders import COMPANY, ensure_fiscal_year
from commera.tests.test_stock_sources import FakeEngine
from commera.tests.test_swiss_payments import ensure_bank_account
from commera.webshop_catalog import sources

MERCHANT = "pickup-merchant@example.com"
SHOPPER = "pickup-shopper@example.com"
RATE = 31.0
SESSION = "POSA-OS-TEST"


class FakeTills:
	"""What `pos_next.counter_payments` answers. The CI has no POS Next: test_pickup_and_the_till.py plays the real one where it is."""

	def __init__(self, sessions: list[dict] = (), others: int = 0):
		self.sessions, self.others, self.taken = list(sessions), others, []

	def open_sessions(self, company, currency=None):
		return {"sessions": self.sessions, "others": self.others}

	def take_session(self, session, company, mode_of_payment, currency=None):
		self.taken.append((session, frappe.session.user, mode_of_payment))
		# Fields every site has: what a till writes on the payment is its own.
		return {"custom_remarks": 1, "remarks": f"counted in {session}"}


def describe_session(name: str = SESSION, modes=(("Cash", "Cash"),), is_mine: bool = True) -> dict:
	return {
		"name": name,
		"till": f"Till {name}",
		"cashier": "Cashier",
		"is_mine": is_mine,
		"opened_at": "2026-12-24 08:00:00",
		"modes": [{"name": mode, "type": kind, "is_cash": kind == "Cash"} for mode, kind in modes],
	}


class PickupCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		self.addCleanup(frappe.clear_cache)
		ensure_fiscal_year()
		ensure_bank_account()
		self.ensure_mode("Cash", "Cash")
		save_payment_integration("pay_at_pickup", 1, {})
		create_user(MERCHANT, COMMERA_ADMIN)
		self.place = self.create_warehouse("ZZ Pickup Counter", custom_store_pickup=1)
		self.reserve = self.create_warehouse("ZZ Pickup Reserve")
		self.use_shop_warehouse(self.reserve)
		self.item = self.create_item()
		self.set_no_till()

	def ensure_mode(self, name: str, kind: str):
		"""A site set up in another language calls its cash otherwise, and may have no « Cash »."""
		if frappe.db.exists("Mode of Payment", name):
			mode = frappe.get_doc("Mode of Payment", name)
		else:
			mode = frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": name})
		mode.update({"type": kind, "enabled": 1})
		if not any(row.company == COMPANY and row.default_account for row in mode.accounts):
			leaf = {"company": COMPANY, "account_type": kind, "is_group": 0}
			mode.append(
				"accounts", {"company": COMPANY, "default_account": frappe.db.get_value("Account", leaf)}
			)
		mode.save(ignore_permissions=True)

	def set_no_till(self):
		patcher = patch.object(till, "is_here", lambda: False)
		patcher.start()
		self.addCleanup(patcher.stop)

	def use_shop_warehouse(self, warehouse: str):
		before = frappe.db.get_single_value("Commera Settings", "ecommerce_warehouse")
		self.addCleanup(self.write_shop_warehouse, before)
		self.write_shop_warehouse(warehouse)

	def write_shop_warehouse(self, warehouse: str):
		frappe.db.set_single_value("Commera Settings", "ecommerce_warehouse", warehouse)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def create_warehouse(self, label: str, **values) -> str:
		name = f"{label} {frappe.generate_hash(length=6)}"
		return (
			frappe.get_doc({"doctype": "Warehouse", "warehouse_name": name, "company": COMPANY, **values})
			.insert(ignore_permissions=True)
			.name
		)

	def create_item(self) -> str:
		code = f"ZZ-PICKUP-{frappe.generate_hash(length=8)}"
		group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": "ZZ Pickup Shampoo",
				"item_group": group,
				"stock_uom": "Nos",
				"is_stock_item": 1,
			}
		).insert(ignore_permissions=True)
		return code

	def stock(self, warehouse: str, qty: float, item_code: str | None = None):
		make_stock_entry(
			item_code=item_code or self.item, to_warehouse=warehouse, qty=qty, company=COMPANY, rate=10
		)

	def make_order(self, qty: float = 2, payment_mode: str = PICKUP, **values):
		customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": f"ZZ Lou Berger {frappe.generate_hash(length=6)}",
				"customer_type": "Individual",
			}
		).insert(ignore_permissions=True)
		order = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": customer.name,
				"company": COMPANY,
				"currency": frappe.get_cached_value("Company", COMPANY, "default_currency"),
				"conversion_rate": 1,
				"transaction_date": getdate(),
				"delivery_date": getdate(),
				"order_type": "Shopping Cart",
				"contact_email": SHOPPER,
				"custom_is_store_pickup": 1,
				"custom_store": self.place,
				"commera_pickup_person": "Lou Berger",
				"custom_ecommerce_payment_mode": payment_mode,
				"items": [{"item_code": self.item, "qty": qty, "rate": RATE, "warehouse": self.reserve}],
				**values,
			}
		)
		order.flags.ignore_permissions = True
		order.insert()
		order.submit()
		return order.reload()

	def make_ready(self, order, items=None) -> str:
		with self.set_user(MERCHANT):
			return neo_pickup.mark_pickup_ready(order.name, items)["delivery_note"]

	def hand_over(self, order, note: str, **payment) -> dict:
		with self.set_user(MERCHANT):
			return neo_pickup.hand_over_pickup(order.name, note, **payment)

	def read(self, order) -> dict:
		with self.set_user(MERCHANT):
			return orders.get_order(order.name)

	def held(self, warehouse: str) -> float:
		return flt(frappe.db.get_value("Bin", {"item_code": self.item, "warehouse": warehouse}, "actual_qty"))

	def tabs(self) -> dict:
		with self.set_user(MERCHANT):
			return orders.get_orders(status="to_collect", page_length=1)

	@contextmanager
	def tills(self, *sessions: dict, others: int = 0):
		fake = FakeTills(sessions, others)
		package = type("pos_next", (), {"counter_payments": fake})
		with (
			patch.object(till, "is_here", lambda: True),
			patch.object(till, "_modes_of_the_tills", lambda company: set()),
			stand_in({"pos_next": package, "pos_next.counter_payments": fake}),
		):
			yield fake


class TestReadyForPickup(PickupCase):
	def test_reserved_at_the_place_that_holds_it(self):  # role-check: ok the checkout places the order
		self.stock(self.place, 5)
		self.stock(self.reserve, 5)

		self.assertEqual(self.make_order(2).items[0].warehouse, self.place)

	def test_reserved_where_its_goods_are_otherwise(self):  # role-check: ok the checkout places the order
		self.stock(self.place, 1)
		self.stock(self.reserve, 5)

		self.assertEqual(self.make_order(2).items[0].warehouse, self.reserve)

	def test_a_delivery_is_reserved_as_before(self):  # role-check: ok the checkout places the order
		self.stock(self.place, 5)

		order = self.make_order(2, custom_is_store_pickup=0, custom_store=None)

		self.assertEqual(order.items[0].warehouse, self.reserve)

	def test_ready_sets_the_goods_aside_at_the_place_and_nothing_leaves_the_stock(self):
		self.stock(self.place, 5)
		order = self.make_order(2)

		note = frappe.get_doc("Delivery Note", self.make_ready(order))

		self.assertEqual((note.docstatus, note.items[0].warehouse, note.items[0].qty), (0, self.place, 2))
		self.assertEqual(self.held(self.place), 5)
		state = self.read(order)["state"]
		self.assertEqual((state["key"], state["pickup"]), ("delivery_note_drafted", True))

	def test_ready_brings_what_the_place_lacks_from_the_other_stock(self):
		self.stock(self.place, 1)
		self.stock(self.reserve, 5)
		order = self.make_order(3)

		with self.set_user(MERCHANT):
			planned = neo_pickup.get_pickup_preview(order.name)["lines"][0]
		self.make_ready(order)

		self.assertEqual([move["qty"] for move in planned["moves"]], [2])
		self.assertEqual((self.held(self.place), self.held(self.reserve)), (3, 3))
		order.reload()
		self.assertEqual(order.items[0].warehouse, self.place)
		self.assertEqual(self.reserved(self.place), 3)
		self.assertEqual(self.reserved(self.reserve), 0)

	def reserved(self, warehouse: str) -> float:
		return flt(
			frappe.db.get_value("Bin", {"item_code": self.item, "warehouse": warehouse}, "reserved_qty")
		)

	def test_ready_is_refused_when_nobody_holds_the_goods(self):
		self.stock(self.place, 1)
		order = self.make_order(3)

		with self.assertRaisesRegex(frappe.ValidationError, "3 to set aside, 1 available"):
			self.make_ready(order)

		self.assertEqual(self.read(order)["state"]["key"], "to_fulfil")

	def test_what_another_order_set_aside_is_not_there_for_this_one(self):
		self.switch_reservations(0)
		self.stock(self.place, 2)
		here = [{"item_code": self.item, "qty": 1, "rate": RATE, "warehouse": self.place}]
		first, elsewhere, held_here = self.make_order(2), self.make_order(1), self.make_order(items=here)
		self.make_ready(first)

		for order in (elsewhere, held_here):
			with self.assertRaisesRegex(frappe.ValidationError, "1 to set aside, 0 available"):
				self.make_ready(order)

	def test_a_part_set_aside_is_not_there_for_another_order(self):
		"""The line stays counted where the rest of it is: only the draft says that this unit is promised."""
		self.switch_reservations(0)
		self.stock(self.place, 1)
		order = self.make_order(3)
		self.make_ready(order, self.part(order, 1))

		with self.assertRaisesRegex(frappe.ValidationError, "1 to set aside, 0 available"):
			self.make_ready(self.make_order(1))

	def test_an_order_waiting_there_does_not_hold_the_goods_of_the_first_one_ready(self):
		self.stock(self.place, 2)
		order, _waiting = self.make_order(2), self.make_order(2)

		self.make_ready(order)

		self.assertEqual(self.read(order)["state"]["key"], "delivery_note_drafted")

	def test_goods_promised_twice_over_count_once(self):
		"""Another order's part, set aside here while its line waits elsewhere, and its reservation, are one promise."""
		self.stock(self.place, 5)
		self.stock(self.reserve, 5)
		other = self.make_order(5)
		self.reserve_goods(other, self.place, 2)
		self.set_aside(other, self.place, 2)

		self.assertEqual(pickup.read_free(self.item, self.place, is_home=True), 3)
		# Its whole line of 5 is counted where it waits, the two units set aside being a part of it.
		self.assertEqual(pickup.read_free(self.item, self.place), 0)
		frappe.db.set_value("Sales Order Item", other.items[0].name, "warehouse", self.reserve)
		self.count_reserved()
		self.assertEqual(pickup.read_free(self.item, self.place), 3)

	def set_aside(self, order, warehouse: str, qty: float):  # role-check: ok a decor, not the act under test
		note = frappe.get_doc("Delivery Note", self.make_ready(order, self.part(order, qty)))
		self.assertEqual((note.items[0].warehouse, note.items[0].qty), (warehouse, qty))

	def switch_reservations(self, enabled: int):
		before = frappe.db.get_single_value("Stock Settings", "enable_stock_reservation")
		self.addCleanup(frappe.db.set_single_value, "Stock Settings", "enable_stock_reservation", before)
		frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", enabled)

	def reserve_goods(self, order, warehouse: str, qty: float):
		"""ERPNext's own reservation, as a shop that switched it on has them."""
		self.switch_reservations(1)
		row = order.items[0]
		entry = frappe.get_doc(
			{
				"doctype": "Stock Reservation Entry",
				"item_code": self.item,
				"warehouse": warehouse,
				"voucher_type": "Sales Order",
				"voucher_no": order.name,
				"voucher_detail_no": row.name,
				"voucher_qty": row.stock_qty,
				"available_qty": self.held(warehouse),
				"reserved_qty": qty,
				"company": COMPANY,
				"stock_uom": "Nos",
			}
		)
		entry.insert(ignore_permissions=True)
		entry.submit()
		return entry

	def count_reserved(self):
		for warehouse in (self.place, self.reserve):
			update_bin_qty(self.item, warehouse, {"reserved_qty": get_reserved_qty(self.item, warehouse)})

	def test_a_part_ready_keeps_the_rest_of_the_line_reserved(self):
		self.stock(self.reserve, 5)
		order = self.make_order(5)
		self.reserve_goods(order, self.reserve, 5)

		note = self.make_ready(order, self.part(order, 2))

		detail = order.items[0].name
		self.assertEqual(pickup.read_reserved(self.item, self.place), {detail: 2})
		self.assertEqual(pickup.read_reserved(self.item, self.reserve), {detail: 3})
		self.hand_over(order, note)
		self.assertEqual(self.held(self.place), 0)
		self.make_ready(order)
		self.assertEqual(pickup.read_reserved(self.item, self.place), {detail: 3})

	def test_a_shelf_another_person_just_promised_is_read_again(self):
		"""Two people press « Ready » for the last unit: the second one's request read the shelves before the first one was done."""
		self.stock(self.place, 1)
		order = self.make_order(1)
		get_all = frappe.get_all

		def before_the_other(doctype, *args, **kwargs):
			rows = get_all(doctype, *args, **kwargs)
			if doctype == "Bin" and kwargs.get("fields") == ["name", "modified"]:
				frappe.db.set_value(
					"Bin", rows[0][0], "modified", "2027-01-01 08:00:00", update_modified=False
				)
			return rows

		with (
			patch.object(frappe, "get_all", side_effect=before_the_other),
			self.assertRaisesRegex(frappe.ValidationError, "has just changed"),
		):
			self.make_ready(order)

		self.assertEqual(self.read(order)["state"]["key"], "to_fulfil")

	def test_the_shelves_are_read_under_a_lock_and_stamped_for_the_next_one(self):
		self.stock(self.place, 1)
		order = self.make_order(1)
		shelf = {"item_code": self.item, "warehouse": self.place}
		before = frappe.db.get_value("Bin", shelf, "modified")

		queries = record_queries(lambda: self.make_ready(order))

		locks = locking_reads_before_insert(queries, "Delivery Note")
		self.assertTrue(any('"tabbin"' in query for query in locks))
		self.assertGreater(frappe.db.get_value("Bin", shelf, "modified"), before)

	def test_one_item_on_two_lines_held_in_two_places_is_ready(self):
		self.stock(self.place, 1)
		self.stock(self.reserve, 2)
		lines = [
			{"item_code": self.item, "qty": qty, "rate": RATE, "warehouse": self.reserve} for qty in (2, 1)
		]
		order = self.make_order(items=lines)
		self.assertEqual([row.warehouse for row in order.items], [self.reserve, self.place])

		self.make_ready(order)

		self.assertEqual((self.held(self.place), self.held(self.reserve)), (3, 0))

	def test_a_line_leaves_the_units_the_place_holds_for_another_one(self):
		"""The shop sells from the counter alone: the line of the counter could find no unit elsewhere."""
		self.use_shop_warehouse(self.place)
		self.stock(self.place, 1)
		self.stock(self.reserve, 2)
		lines = [
			{"item_code": self.item, "qty": qty, "rate": RATE, "warehouse": self.reserve} for qty in (2, 1)
		]
		order = self.make_order(items=lines)
		self.assertEqual([row.warehouse for row in order.items], [self.reserve, self.place])

		self.make_ready(order)

		self.assertEqual((self.held(self.place), self.held(self.reserve)), (3, 0))

	def test_a_line_prepared_alone_leaves_what_the_place_holds_for_the_others(self):
		self.use_shop_warehouse(self.place)
		self.stock(self.place, 1)
		self.stock(self.reserve, 2)
		lines = [
			{"item_code": self.item, "qty": qty, "rate": RATE, "warehouse": self.reserve} for qty in (2, 1)
		]
		order = self.make_order(items=lines)

		self.make_ready(order, self.part(order, 2))

		self.assertEqual((self.held(self.place), self.held(self.reserve)), (3, 0))
		self.make_ready(order)
		self.assertEqual(self.read(order)["state"]["key"], "delivery_note_drafted")

	def test_the_units_another_order_waits_for_there_stay_there(self):
		self.stock(self.place, 3)
		self.stock(self.reserve, 1)
		self.make_order(2)
		lines = [{"item_code": self.item, "qty": 1, "rate": RATE, "warehouse": self.reserve}] * 2
		order = self.make_order(items=[dict(line) for line in lines])
		self.assertEqual([row.warehouse for row in order.items], [self.place, self.reserve])
		first, second = order.items
		first.db_set("idx", 2)
		second.db_set("idx", 1)

		self.make_ready(order)

		self.assertEqual((self.held(self.place), self.held(self.reserve)), (4, 0))

	def test_what_was_set_aside_stays_so_when_its_order_is_put_on_hold(self):
		self.stock(self.place, 3)
		other = self.make_order(2)
		self.make_ready(other)
		self.assertEqual(pickup.read_free(self.item, self.place), 1)

		frappe.get_doc("Sales Order", other.name).update_status("On Hold")

		self.assertEqual(self.reserved(self.place), 0)
		self.assertEqual(pickup.read_free(self.item, self.place), 1)

	def test_an_order_to_collect_announces_no_delivery(self):
		supplier_stock = self.create_warehouse("ZZ Pickup Supplier")
		engine = FakeEngine(self.reserve, supplier_stock)
		with patch.object(sources, "get_engine", lambda: engine):
			items = [{"item_code": self.item, "qty": 1, "rate": RATE, "warehouse": self.reserve}]
			collected = self.make_order(items=items)
			shipped = self.make_order(items=items, custom_is_store_pickup=0, custom_store=None)
			with self.set_user(MERCHANT):
				notes = sources.get_order_line_notes([collected.items[0].name, shipped.items[0].name])
		self.assertEqual(list(notes), [shipped.items[0].name])

	def test_a_supplier_line_gathers_what_was_brought_in_part(self):
		"""« No longer ready » leaves two units at the place and one in the store: the three are there, none is waited for."""
		supplier_stock = self.create_warehouse("ZZ Pickup Supplier")
		engine = FakeEngine(self.reserve, supplier_stock)
		patcher = patch.object(sources, "get_engine", lambda: engine)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.use_shop_warehouse(self.place)
		order = self.make_order(
			items=[{"item_code": self.item, "qty": 3, "rate": RATE, "warehouse": supplier_stock}]
		)
		self.assertEqual(self.read(order)["unfulfilled_lines"][0]["waiting"], 3)
		self.stock(self.reserve, 3)
		self.reserve_goods(order, self.reserve, 3)
		note = self.make_ready(order, self.part(order, 2))
		with self.set_user(MERCHANT):
			neo_pickup.undo_pickup_ready(order.name, note)

		self.assertEqual(self.read(order)["unfulfilled_lines"][0]["waiting"], 0)
		frappe.db.set_value("Warehouse", self.place, "disabled", 1)
		self.assertEqual(self.read(order)["unfulfilled_lines"][0]["waiting"], 1, "nothing gathers them there")
		frappe.db.set_value("Warehouse", self.place, "disabled", 0)
		# One more unit comes to the place, and another order waits for it: it is not this line's.
		self.stock(self.place, 1)
		self.make_order(1)
		self.make_ready(order)

		self.assertEqual((self.held(self.place), self.held(self.reserve)), (4, 0))

	def test_a_unit_set_aside_for_one_line_is_not_there_for_the_other(self):
		self.switch_reservations(0)
		self.stock(self.place, 1)
		lines = [
			{"item_code": self.item, "qty": 1, "rate": RATE, "warehouse": self.reserve} for _line in range(2)
		]
		order = self.make_order(items=lines)
		self.make_ready(order, self.part(order, 1))

		with self.assertRaisesRegex(frappe.ValidationError, "1 to set aside, 0 available"):
			self.make_ready(order)

	def part(self, order, qty: float) -> list[dict]:
		return [{"so_detail": order.items[0].name, "qty": qty}]

	def test_a_part_ready_leaves_the_rest_to_prepare(self):
		self.stock(self.place, 5)
		order = self.make_order(3)

		self.make_ready(order, self.part(order, 1))

		self.assertEqual(self.read(order)["state"]["key"], "to_fulfil")
		self.make_ready(order)
		self.assertEqual(self.read(order)["state"]["key"], "delivery_note_drafted")

	def test_no_longer_ready_the_order_is_to_prepare_again(self):
		self.stock(self.place, 5)
		order = self.make_order(2)
		note = self.make_ready(order)

		with self.set_user(MERCHANT):
			neo_pickup.undo_pickup_ready(order.name, note)

		self.assertFalse(frappe.db.exists("Delivery Note", note))
		self.assertEqual(self.read(order)["state"]["key"], "to_fulfil")

	def test_an_order_collected_in_store_is_never_shipped(self):
		self.stock(self.place, 5)
		order = self.make_order(2)

		with self.set_user(MERCHANT):
			for ship in (fulfilment.fulfil_items, fulfilment.mark_processing, orders.fulfil_order):
				with (
					self.subTest(ship=ship.__name__),
					self.assertRaisesRegex(frappe.ValidationError, "collected in store"),
				):
					ship(order.name)

	def test_an_order_that_is_delivered_is_never_handed_over(self):
		self.stock(self.reserve, 5)
		order = self.make_order(2, custom_is_store_pickup=0, custom_store=None)

		with self.assertRaisesRegex(frappe.ValidationError, "delivered, not collected"):
			self.make_ready(order)

	def test_an_order_its_buyer_cancelled_meanwhile_is_said_to_be_cancelled(self):
		self.stock(self.place, 5)
		order = self.make_order(2)
		order.cancel()

		for act in (neo_pickup.get_pickup_preview, neo_pickup.mark_pickup_ready):
			with (
				self.subTest(act=act.__name__),
				self.set_user(MERCHANT),
				self.assertRaisesRegex(frappe.ValidationError, "This order was cancelled"),
			):
				act(order.name)

	def test_the_mail_of_a_cancelled_order_speaks_of_no_parcel(self):  # role-check: ok a queued job sends it
		order = self.make_order(2)

		def write(**paid) -> str:
			context = notifications.get_order_context(order)
			context["order"].update(paid)
			return notifications.render_customer_email("order_cancelled", {**context, "language": "en"})[
				"html"
			]

		unpaid, paid = write(paid_amount=0), write(paid_amount=62)
		self.assertIn("There is nothing to pick up", unpaid)
		self.assertNotIn("shipped", unpaid)
		self.assertNotIn("refund", unpaid)
		self.assertIn("Questions about your refund", paid)

	def test_the_list_counts_what_is_to_prepare_and_what_is_ready(self):
		self.stock(self.place, 5)
		before = self.tabs()
		first, _second = self.make_order(1), self.make_order(1)
		self.make_ready(first)

		after = self.tabs()

		def grown(key, stage=None):
			return after[key][stage] - before[key][stage]

		self.assertEqual(grown("tab_counts", "to_collect"), 2)
		self.assertEqual(grown("tab_counts", "to_ship"), 0)
		self.assertEqual((grown("stage_counts", "prepare"), grown("stage_counts", "ready")), (1, 1))

	def test_the_erp_s_deliveries_see_a_pickup_and_then_its_handover(self):
		"""« Own delivery » is what the ERP reads of an order that says nothing: its note waited for a driver for ever."""
		if not frappe.get_meta("Delivery Note").has_field(erp_delivery.STATUS):
			self.skipTest("the theme is not installed here")
		self.stock(self.place, 5)
		fields = [erp_delivery.MODE, erp_delivery.STATUS, "neo_delivered_to"]
		sent = self.make_order(1, custom_is_store_pickup=0)
		self.assertFalse(sent.get(erp_delivery.MODE))
		order = self.make_order(1)
		self.assertEqual(order.get(erp_delivery.MODE), erp_delivery.PICKUP)
		# One placed before it was said.
		earlier = self.make_order(1)
		earlier.db_set(erp_delivery.MODE, None)

		for collected_order in (earlier, order):
			with self.subTest(order=collected_order.name):
				note = self.make_ready(collected_order)
				self.hand_over(collected_order, note)
				read = frappe.db.get_value("Delivery Note", note, fields)
				self.assertEqual(read, (erp_delivery.PICKUP, "Delivered", "Lou Berger"))
		with self.set_user(MERCHANT):
			neo_pickup.undo_pickup_handover(order.name, note)
		self.assertFalse(frappe.db.get_value("Delivery Note", note, erp_delivery.STATUS))

	def test_the_buyer_is_told_it_is_ready_and_never_that_it_was_shipped(self):
		self.stock(self.place, 5)
		order = self.make_order(2)
		sent = []

		with (
			patch.object(
				notifications,
				"send_order_email",
				side_effect=lambda email, *args, **kwargs: sent.append(email),
			),
			patch.object(notifications, "is_customer_email_enabled", return_value=True),
		):
			note = self.make_ready(order)
			self.hand_over(order, note)

		self.assertEqual(sent, ["order_ready_for_pickup"])

	def test_a_parcels_event_is_silent_for_a_pickup(self):  # role-check: ok a queued job sends it
		order, sent = self.make_order(1), []
		self.assertTrue(notifications.get_order_recipient(order), "somebody would be written to")
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True

		with patch.object(
			notifications, "send_order_email", side_effect=lambda email, *args: sent.append(email)
		):
			for name in ("order_shipment_dispatched", "order_delivered", "order_placed"):
				event = {"name": name, "reference_name": order.name, "created_at": now_datetime(), "data": {}}
				notifications.send(frappe._dict(event))

		self.assertEqual(sent, ["order_confirmation"])

	def test_the_mail_of_a_part_says_its_share_and_the_last_one_the_rest(self):
		self.stock(self.place, 5)
		order = self.make_order(3)
		said = []

		def keep(email, order, recipients, visit):
			said.append((visit["partial"], flt(visit["due"])))

		with (
			patch.object(notifications, "send_order_email", side_effect=keep),
			patch.object(notifications, "is_customer_email_enabled", return_value=True),
		):
			with self.set_user(MERCHANT):
				planned = neo_pickup.get_pickup_preview(order.name, self.part(order, 1))["email"]
			first = self.make_ready(order, self.part(order, 1))
			self.assertEqual(said, [(True, 31)])
			self.assertIn("31.00", planned["due"])
			self.make_ready(order)
			self.assertEqual(said[1:], [(False, 93)])
			self.hand_over(order, first, method="cash", amount=31, expected_due=93)
			with self.set_user(MERCHANT):
				last = self.read(order)["packages"][-1]["id"]
				neo_pickup.resend_pickup_email(order.name, last)

		self.assertEqual(said[2:], [(False, 62)])

	def test_goods_bought_on_account_are_not_to_pay_in_store(self):
		self.stock(self.place, 5)

		self.assertTrue(self.read(self.make_order(1))["pickup"]["pays_there"])
		self.assertFalse(self.read(self.make_order(1, payment_mode="Cash"))["pickup"]["pays_there"])

	def test_the_mail_says_where_what_and_how_much(self):  # role-check: ok the checkout places the order
		self.stock(self.place, 5)
		order = self.make_order(2)

		context = notifications.get_order_context(order)
		notifications.add_ready_for_pickup_context(context, order, {"note": "Ring the bell"})
		message = notifications.render_customer_email(
			"order_ready_for_pickup", {**context, "language": "en"}
		)["html"]

		for said in (order.name, "ZZ Pickup Shampoo", "62.00", "Ring the bell"):
			self.assertIn(said, message)


class HandoverCase(PickupCase):
	def setUp(self):
		super().setUp()
		self.stock(self.place, 5)
		self.order = self.make_order(2)
		self.note = self.make_ready(self.order)

	def counter(self) -> dict:
		with self.set_user(MERCHANT):
			return neo_pickup.get_counter(self.order.name, self.note)

	def pay(self, **changes) -> dict:
		asked = {"method": "cash", "amount": 62, "expected_due": 62, **changes}
		return self.hand_over(self.order, self.note, **asked)

	def payments(self) -> list:
		return get_order_payments(self.order.name)


class TestHandedOver(HandoverCase):
	def test_the_goods_leave_and_the_money_is_one_payment_on_the_order(self):
		self.assertEqual(self.counter()["to_collect"], 62)

		self.pay()

		self.assertEqual(frappe.db.get_value("Delivery Note", self.note, "docstatus"), 1)
		self.assertEqual(self.held(self.place), 3)
		self.assertEqual(len(self.payments()), 1)
		self.assertEqual(flt(get_order_due(frappe.get_doc("Sales Order", self.order.name))), 0)
		detail = self.read(self.order)
		self.assertEqual((detail["state"]["key"], detail["payment_state"]["key"]), ("delivered", "paid"))

	def test_a_buyer_who_does_not_pay_leaves_with_the_goods_and_owes_the_money(self):
		self.hand_over(self.order, self.note)

		self.assertEqual(self.payments(), [])
		self.assertEqual(flt(get_order_due(frappe.get_doc("Sales Order", self.order.name))), 62)
		self.assertEqual(self.read(self.order)["state"]["key"], "delivered")

	def test_a_payment_refused_keeps_the_goods_at_the_place(self):
		with self.assertRaises(frappe.ValidationError):
			self.pay(expected_due=50)

		self.assertEqual(frappe.db.get_value("Delivery Note", self.note, "docstatus"), 0)
		self.assertEqual(self.payments(), [])

	def test_the_same_click_twice_takes_the_money_once(self):
		self.pay(request_key="pickup-key-1")
		self.pay(request_key="pickup-key-1")

		self.assertEqual(len(self.payments()), 1)

	def test_goods_handed_over_twice_are_refused(self):
		self.pay()

		with self.assertRaisesRegex(frappe.ValidationError, "already handed over"):
			self.hand_over(self.order, self.note)

	def test_a_handover_undone_puts_the_goods_back_and_keeps_the_money(self):
		self.pay()

		with self.set_user(MERCHANT):
			neo_pickup.undo_pickup_handover(self.order.name, self.note)

		self.assertEqual(self.held(self.place), 5)
		self.assertEqual(self.read(self.order)["state"]["key"], "to_fulfil")
		self.assertEqual(len(self.payments()), 1)

	def test_paid_in_store_is_said_only_of_money_taken_there(self):
		by_transfer = self.make_order(1)
		with self.set_user(MERCHANT):
			fulfilment.record_payment(by_transfer.name, 31, "Bank transfer", expected_due=31)
		self.pay()

		for order, in_store in ((by_transfer, False), (self.order, True)):
			said = build_order_detail_view(order.name)["payment_summary"]
			self.assertEqual(
				(said["state_key"], said["paid_in_store"], said["method"]), ("paid", in_store, None)
			)

	def test_the_buyer_who_left_without_paying_is_asked_by_the_invoice_alone(self):
		order = frappe._dict(name=self.order.name, advance_paid=0, custom_ecommerce_payment_mode=PICKUP)

		self.assertFalse(is_payable(order, "pending", 0))
		self.assertTrue(
			is_payable(order.copy().update(custom_ecommerce_payment_mode="Payrexx"), "pending", 0)
		)

	def test_money_booked_by_the_office_on_the_invoice_makes_the_order_paid(self):  # role-check: ok a decor
		self.hand_over(self.order, self.note)
		paid = {"event": "order_paid", "reference_doctype": "Sales Order", "reference_name": self.order.name}
		# A delivery is invoiced as it leaves.
		invoice = frappe.db.get_value("Sales Invoice Item", {"sales_order": self.order.name}, "parent")
		self.assertFalse(frappe.db.exists("Commera Event", paid))

		pay(frappe.get_doc("Sales Invoice", invoice))

		self.assertTrue(frappe.db.exists("Commera Event", paid))

	def test_the_buyer_reads_ready_then_collected(self):
		ready = build_order_detail_view(self.order.name)
		self.assertEqual(ready["payment_summary"]["due_in_store"], 62)
		self.assertEqual(ready["visit"]["place"]["id"], self.place)

		self.pay()

		collected = build_order_detail_view(self.order.name)
		self.assertEqual(collected["payment_summary"]["due_in_store"], 0)
		self.assertEqual([step["state"] for step in collected["stepper"]], ["done"] * 3)

	def test_a_buyer_and_a_visitor_reach_none_of_it(self):
		if not frappe.db.exists("User", SHOPPER):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": SHOPPER,
					"first_name": "Lou",
					"user_type": "Website User",
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)
		acts = {
			"preview": lambda: neo_pickup.get_pickup_preview(self.order.name),
			"ready": lambda: neo_pickup.mark_pickup_ready(self.order.name),
			"undo": lambda: neo_pickup.undo_pickup_ready(self.order.name, self.note),
			"mail": lambda: neo_pickup.resend_pickup_email(self.order.name, self.note),
			"counter": lambda: neo_pickup.get_counter(self.order.name, self.note),
			"hand over": lambda: self.fulfil_as_is(),
			"back": lambda: neo_pickup.undo_pickup_handover(self.order.name, self.note),
		}
		for user in (SHOPPER, "Guest"):
			for name, act in acts.items():
				with (
					self.subTest(user=user, act=name),
					self.set_user(user),
					self.assertRaises(frappe.PermissionError),
				):
					act()

	def fulfil_as_is(self):
		return neo_pickup.hand_over_pickup(self.order.name, self.note, "cash", 62)


class TestTheCountersTill(HandoverCase):
	"""The handover with a till open: which till counts the money, and which one gives it back."""

	def remarks(self) -> list[str]:
		return [
			frappe.db.get_value("Payment Entry", payment["name"], "remarks") for payment in self.payments()
		]

	def test_the_till_the_merchant_sees_counts_the_payment(self):
		with self.tills(describe_session()) as tills:
			offered = self.counter()["tills"]["sessions"]
			self.pay(till_session=SESSION, mode_of_payment="Cash", tills_shown=[SESSION])

		self.assertEqual([session["name"] for session in offered], [SESSION])
		self.assertEqual(offered[0]["modes"], {"cash": ["Cash"], "card": [], "twint": []})
		self.assertEqual(tills.taken, [(SESSION, MERCHANT, "Cash")])
		self.assertEqual(self.remarks(), [f"counted in {SESSION}"])

	def test_no_till_open_the_handover_is_done_all_the_same(self):
		with self.tills(others=1) as tills:
			self.assertEqual(self.counter()["tills"]["others"], 1)
			self.pay(mode_of_payment="Cash", tills_shown=[])

		self.assertEqual((tills.taken, len(self.payments())), ([], 1))

	def test_a_till_opened_after_the_window_asks_the_merchant_again(self):
		with (
			self.tills(describe_session()),
			self.assertRaisesRegex(frappe.ValidationError, "choose whether this money goes in it"),
		):
			self.pay(mode_of_payment="Cash", tills_shown=[])

		self.assertEqual(self.payments(), [])

	def test_the_merchant_may_leave_the_money_out_of_a_till_he_saw(self):
		with self.tills(describe_session()) as tills:
			self.pay(mode_of_payment="Cash", tills_shown=[SESSION])

		self.assertEqual((tills.taken, len(self.payments())), ([], 1))

	def test_money_collected_from_the_page_of_the_order_follows_the_same_rule(self):
		with self.tills(describe_session()) as tills, self.set_user(MERCHANT):
			fulfilment.record_payment(
				self.order.name,
				62,
				"cash",
				expected_due=62,
				mode_of_payment="Cash",
				till_session=SESSION,
				tills_shown=[SESSION],
			)

		self.assertEqual(tills.taken, [(SESSION, MERCHANT, "Cash")])

	def test_a_transfer_never_goes_through_a_till(self):
		with self.tills(describe_session()) as tills, self.set_user(MERCHANT):
			fulfilment.record_payment(self.order.name, 62, "Bank transfer", expected_due=62)

		self.assertEqual(tills.taken, [])

	def refund(self, **asked) -> str:
		from commera.tests.test_order_refunds import credit_part_of

		credit_part_of(frappe.get_doc("Sales Order", self.order.name), 62)
		with self.set_user(MERCHANT):
			return create_refund_payment_entry(self.order.name, 62, **asked)

	def test_money_given_back_at_the_counter_leaves_the_open_till(self):
		self.pay(mode_of_payment="Cash")
		with self.tills(describe_session()) as tills:
			with self.set_user(MERCHANT):
				offered = get_sales_order_refund_status(self.order.name)["tills"]
			entry = self.refund(till_session=SESSION, tills_shown=[SESSION])

		self.assertEqual((offered["session"], len(offered["sessions"])), (SESSION, 1))
		self.assertEqual((offered["others"], offered["lacking"]), (0, None))
		self.assertEqual(tills.taken, [(SESSION, MERCHANT, "Cash")])
		self.assertEqual(frappe.db.get_value("Payment Entry", entry, "remarks"), f"counted in {SESSION}")

	def test_a_refund_is_told_at_the_hour_it_was_given(self):
		self.pay(mode_of_payment="Cash")
		entry = self.refund(tills_shown=[])

		told = self.read(self.order)["refunds"]
		given_at = frappe.db.get_value("Payment Entry", entry, "creation")
		self.assertEqual([(refund["name"], refund["at"]) for refund in told], [(entry, str(given_at))])

	def test_the_refund_says_why_no_till_gives_the_money_back(self):
		self.pay(mode_of_payment="Cash")
		card_only = describe_session(modes=(("Credit Card", "Bank"),))

		for sessions, others, said in (([], 1, (1, None)), ([card_only], 0, (0, f"Till {SESSION}"))):
			with self.tills(*sessions, others=others), self.set_user(MERCHANT):
				offered = get_sales_order_refund_status(self.order.name)["tills"]
			self.assertEqual((offered["sessions"], offered["session"]), ([], None))
			self.assertEqual((offered["others"], offered["lacking"]), said)

	def give_back_without_a_window(self, *sessions, came_into: str | None = None, **paid) -> dict:
		"""As the return made at the desk does (orders/desk_returns.py)."""
		capture = frappe.get_doc("Payment Entry", self.payments()[0]["name"]).as_dict()
		capture.update({till.SESSION_FIELD: came_into, **paid})
		order = frappe.get_doc("Sales Order", self.order.name)
		with self.tills(*sessions), self.set_user(MERCHANT):
			return till.give_back(order, capture, "Cash")

	def test_a_refund_with_no_window_never_guesses_a_drawer(self):
		self.pay(mode_of_payment="Cash")
		mine, hers = describe_session(), describe_session("POSA-OS-HERS", is_mine=False)
		another = describe_session("POSA-OS-ANOTHER", is_mine=False)

		for sessions, came_into, expected in (
			([hers], None, hers),
			([hers, mine], None, mine),
			([hers, another], another["name"], another),
		):
			with self.subTest(open=[session["name"] for session in sessions]):
				given = self.give_back_without_a_window(*sessions, came_into=came_into)
				self.assertEqual(given["remarks"], f"counted in {expected['name']}")
		self.assertEqual(self.give_back_without_a_window(), {})
		with self.assertRaisesRegex(frappe.ValidationError, "2 tills are open"):
			self.give_back_without_a_window(hers, another)

	def test_a_card_given_back_in_notes_leaves_the_drawer(self):
		self.pay(mode_of_payment="Cash")
		card = frappe.db.get_value("Mode of Payment", {"type": "Bank", "enabled": 1}, "name")

		given = self.give_back_without_a_window(describe_session(), mode_of_payment=card)

		self.assertEqual(given["remarks"], f"counted in {SESSION}")
		# The order's page would give a card back to the card: it has no till to choose, so nothing is refused for its sake.
		hers = [describe_session(name, is_mine=False) for name in ("POSA-OS-HERS", "POSA-OS-ANOTHER")]
		self.assertEqual(self.give_back_without_a_window(*hers, mode_of_payment=card), {})
		closed = {"came_into": "POSA-OS-CLOSED", "mode_of_payment": card}
		self.assertEqual(self.give_back_without_a_window(*hers, **closed), {})
		self.assertIn("not be in their day", frappe.message_log[-1]["message"])

	def test_a_transfer_given_back_never_leaves_a_drawer(self):
		order = frappe._dict(custom_is_store_pickup=1)
		card = frappe.db.get_value("Mode of Payment", {"type": "Bank", "enabled": 1}, "name")
		self.assertFalse(till.is_counter_money(order, frappe._dict(mode_of_payment=card), card))
		self.assertFalse(till.is_counter_money(frappe._dict(), frappe._dict(mode_of_payment=card), "Cash"))

		self.assertFalse(till.is_counter_money(order, frappe._dict(mode_of_payment=None)))
		self.assertFalse(till.is_counter_money(order, frappe._dict(mode_of_payment=card)))
		self.assertTrue(till.is_counter_money(order, frappe._dict(mode_of_payment="Cash")))
		counted = frappe._dict({"mode_of_payment": card, till.SESSION_FIELD: SESSION})
		self.assertTrue(till.is_counter_money(order, counted))


class TestModesOfTheCounter(IntegrationTestCase):
	def test_a_mode_is_cash_a_card_or_twint_by_its_type_and_its_name(self):
		modes = [
			{"name": "Espèces", "type": "Cash", "is_cash": True},
			{"name": "Carte de crédit", "type": "Bank", "is_cash": False},
			{"name": "Twint QR", "type": "Bank", "is_cash": False},
			{"name": "Bon", "type": "General", "is_cash": False},
		]

		self.assertEqual(
			till.by_method(modes),
			{"cash": ["Espèces"], "card": ["Carte de crédit"], "twint": ["Twint QR"]},
		)

	def test_the_modes_of_the_checkouts_gateways_are_not_offered_at_a_counter_without_a_till(self):
		names = [mode["name"].lower() for mode in till.get_company_modes(COMPANY)]
		gateways = [name.lower() for name in frappe.get_all("Payment Gateway Profile", pluck="name")]

		self.assertFalse(set(names) & {*gateways, "cod"})

	def test_two_cards_must_be_told_apart(self):
		cards = [{"name": name, "type": "Bank", "is_cash": False} for name in ("Bank Draft", "Credit Card")]
		with patch.object(till, "get_company_modes", return_value=cards):
			with self.assertRaisesRegex(frappe.ValidationError, "Choose which mode"):
				till.get_mode("card", None, COMPANY)
			self.assertIsNone(till.guess_mode("card", COMPANY))
		with patch.object(till, "get_company_modes", return_value=cards[1:]):
			self.assertEqual(till.guess_mode("card", COMPANY), "Credit Card")
