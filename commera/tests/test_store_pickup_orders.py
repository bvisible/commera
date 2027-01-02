# Copyright (c) 2026, company@bwhstudios.com and Contributors

from unittest.mock import patch

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from frappe.utils.data import cstr, flt

from commera.api.admin import neo_pickup  # //// Neoffice — see mark_ready below
from commera.api.admin.customers import get_customer
from commera.api.admin.orders import MAX_PAGE_LENGTH, ORDER_TABS, confirm_order, get_order, get_orders
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.placement import place_cod_order
from commera.emails.notifications import get_order_context, render_customer_email
from commera.gift_cards.products import create_gift_card_product
from commera.orders.fulfilment_actions import (  # //// Neoffice — a pickup is made ready, then handed over (neo_pickup)
	deliver_package,
	fulfil_order_items,
)
from commera.orders.print_views import get_order_confirmation_view, get_packing_slip_view
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.orders.shopper_view.order_list import build_order_list_view
from commera.sdk import account as account_sdk
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout as checkout_sdk
from commera.tests import test_cart_checkout
from commera.tests import test_gift_cards_checkout_refunds as checkout_tests
from commera.tests.test_sdk_checkout import BILLING_ADDRESS

try:  # //// Neoffice — see test_a_returned_pickup_order_reads_as_returned
	from erpnext.stock.doctype.delivery_note.mapper import make_sales_return
except ImportError:
	from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return

DELIVERY_WORDS = ("ship", "deliver", "courier", "track", "parcel", "on its way")


class TestStorePickupOrders(checkout_tests.GiftCardCheckoutBase):
	place_mixed_order = checkout_tests.TestGiftCardEmailsAndInvoicePrint.place_mixed_order
	create_pickup_warehouse = test_cart_checkout.TestCartCheckout.create_pickup_warehouse
	create_shop_address = test_cart_checkout.TestCartCheckout.create_shop_address
	set_store_pickup = test_cart_checkout.TestCartCheckout.set_store_pickup

	def setUp(self):
		super().setUp()
		self.set_store_pickup(1)
		frappe.db.set_single_value("Commera Settings", "working_hours", "Sun to Thu, 9 to 5")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.store = self.create_pickup_warehouse()
		for warehouse in (self.warehouse, self.store):
			make_stock_entry(
				item_code=self.item, to_warehouse=warehouse, qty=5, rate=50, company=self.company
			)

	def place_paid(self, lines: list[dict] | None = None, pickup: bool = True):
		lines = lines or [{"item_code": self.item, "qty": 2}]
		if not pickup:
			return self.place_mixed_order(lines, shopper=self.shopper)[0]
		with patch.object(
			checkout_sdk, "set_addresses", lambda _address: checkout_sdk.set_store_pickup(self.store)
		):
			return self.place_mixed_order(lines, shopper=self.shopper)[0]

	def place_cod(self, pickup: bool = True):
		frappe.set_user(self.shopper)
		cart_sdk.add_lines([{"item_code": self.item, "qty": 2}])
		if pickup:
			checkout_sdk.set_store_pickup(self.store)
		else:
			checkout_sdk.set_addresses(BILLING_ADDRESS)
		state = checkout_sdk.get()
		with patch.object(frappe.db, "commit"):
			session = checkout_sdk.start_payment(COD_PAYMENT_MODE, expected_version=state["version"])
		frappe.set_user("Administrator")
		with patch.object(frappe.db, "commit"):
			return place_cod_order(session["reference_id"])

	def confirm(self, order):
		if order.docstatus == 0:
			confirm_order(order.name)
			order.reload()
		return order

	def mark_ready(self, order, qty: float | None = None) -> str:
		items = [{"so_detail": order.items[0].name, "qty": qty}] if qty else None
		items = frappe.as_json(items) if items else None
		# //// Neoffice — upstream ships a pickup, then says it is delivered. Here « ready » sets the goods aside on a draft,
		# //// and the stock leaves when they are handed over (orders/neo_pickup.py).
		if order.custom_is_store_pickup:
			return neo_pickup.mark_pickup_ready(order.name, items)["delivery_note"]
		return fulfil_order_items(order.name, items)["delivery_note"]

	def hand_over(self, order, delivery_note: str, **payment):  # //// Neoffice
		return neo_pickup.hand_over_pickup(order.name, delivery_note, **payment)

	def read_owner(self, order) -> dict:
		detail = get_order(order.name)
		found = [
			row
			for tab in ORDER_TABS
			for row in get_orders(status=tab, search=order.name, page_length=MAX_PAGE_LENGTH)["orders"]
		]
		row = found[0]
		customer_rows = {each["name"]: each for each in get_customer(order.customer)["recent_orders"]}
		self.assertEqual(row["state"], detail["state"])
		self.assertEqual(customer_rows[order.name]["state"], detail["state"])
		self.assertEqual(row.get("is_store_pickup"), detail.get("is_store_pickup"))
		return detail

	def read_shopper(self, order) -> tuple[dict, dict]:
		frappe.set_user(self.shopper)
		try:
			view = build_order_detail_view(order.name)
			rows = {cstr(row["name"]): row for row in build_order_list_view()["orders"]}
		finally:
			frappe.set_user("Administrator")
		return view, rows[order.name]

	def read_labels(self, order) -> tuple[str, str, str, str]:
		view, row = self.read_shopper(order)
		self.assertEqual(view["badge"]["label"], row["badge"]["label"])
		words = [view["badge"]["label"], view["hero_headline"], view["hero_subline"], row["next_step"]]
		words += [step["label"] for step in view["stepper"]]
		words += [
			text for package in view["packages"] for text in (package["badge"]["label"], package["subtitle"])
		]
		self.assert_no_delivery_words(" | ".join(map(cstr, words)))
		return view["badge"]["label"], view["hero_headline"], view["hero_subline"], row["next_step"]

	def read_place(
		self, order
	) -> str | None:  # //// Neoffice — the page names the place in a block of its own
		place = self.read_shopper(order)[0]["pickup_store"]
		return place and place["title"]

	def assert_no_delivery_words(self, text: str):
		for word in DELIVERY_WORDS:
			self.assertNotIn(word, text.lower())

	def test_a_paid_pickup_order_goes_from_prepare_to_ready_to_picked_up(self):
		order = self.place_paid()
		detail = self.read_owner(order)
		self.assertTrue(detail["is_store_pickup"])
		self.assertEqual(detail["state"]["label"], "To prepare")
		self.assertEqual(detail["pickup_store"]["title"], "ZZ Pickup Counter")
		self.assertIn("1 Pickup Street", detail["pickup_store"]["lines"])
		# //// Neoffice — the buyer reads our words for each step of a pickup (shop_themes/pickup_view.py), here and below.
		self.assertEqual(self.read_labels(order)[3], "We will email you as soon as it is ready")

		delivery_note = self.mark_ready(order)
		detail = self.read_owner(order)
		self.assertEqual(
			detail["state"]["label"], "Ready for pickup"
		)  # //// Neoffice — our key: still a draft
		self.assertIn("Order ready", detail["fulfilment_events"][0]["text"])  # //// Neoffice — our words
		badge, headline, subline, next_step = self.read_labels(order)
		self.assertEqual(
			(badge, headline, next_step), ("Ready for pickup", "Ready for pickup", "Waiting for you")
		)
		self.assertTrue(subline.startswith("Since "), subline)
		# //// Neoffice — upstream: the hours of the whole shop. Each place has its own here (shipping/pickup_places.py).
		self.assertEqual(self.read_place(order), "ZZ Pickup Counter")  # //// Neoffice — see read_place

		self.hand_over(order, delivery_note)  # //// Neoffice
		detail = self.read_owner(order)
		self.assertEqual(detail["state"]["label"], "Collected")  # //// Neoffice — upstream: « Picked up »
		self.assert_no_delivery_words(" | ".join(step["label"] for step in detail["progress"]))
		badge, headline, _subline, _next_step = self.read_labels(order)
		self.assertEqual(badge, "Collected")
		self.assertTrue(headline.startswith("Collected"))

	def test_undoing_a_pickup_says_so_in_the_log(self):
		order = self.place_paid()
		delivery_note = self.mark_ready(order)
		# //// Neoffice — one gesture takes the handover back: the goods are to prepare again.
		self.hand_over(order, delivery_note)
		neo_pickup.undo_pickup_handover(order.name, delivery_note)
		detail = self.read_owner(order)
		self.assertEqual(detail["state"]["label"], "To prepare")
		for event in detail["fulfilment_events"]:
			self.assert_no_delivery_words(event["text"])

	def test_an_unpaid_pickup_order_is_paid_at_the_store(self):
		order = self.confirm(self.place_cod())
		self.assertEqual(self.read_owner(order)["payment_state"]["label"], "Pay at pickup")
		delivery_note = self.mark_ready(order)
		# //// Neoffice — what is left to pay in store is said of our own method (pay at pickup), never of cash on delivery.
		self.assertEqual(self.read_labels(order)[3], "Waiting for you")

		total = flt(order.rounded_total or order.grand_total)
		self.hand_over(order, delivery_note, method="cash", amount=total, expected_due=total)  # //// Neoffice
		self.assertEqual(self.read_owner(order)["state"]["label"], "Collected")
		paid = frappe.get_all(
			"Payment Entry Reference",
			filters={"parenttype": "Payment Entry", "docstatus": 1},
			or_filters=[
				["reference_name", "=", order.name],
				[
					"reference_name",
					"in",
					frappe.get_all(
						"Sales Invoice Item",
						filters={"sales_order": order.name},
						pluck="parent",
					),
				],
			],
			pluck="allocated_amount",
		)
		self.assertEqual(sum(map(flt, paid)), flt(order.rounded_total or order.grand_total))

	def test_a_partly_ready_order_says_what_is_left(self):
		order = self.place_paid()
		delivery_note = self.mark_ready(order, qty=1)
		# //// Neoffice — upstream: « Partly ready ». Ours is ready once all that is left of it is set aside.
		self.assertEqual(self.read_owner(order)["state"]["label"], "To prepare")
		self.assertEqual(self.read_labels(order)[1], "Your order is being prepared")

		self.hand_over(order, delivery_note)  # //// Neoffice
		self.assertEqual(self.read_labels(order)[1], "Part of your order is collected")
		self.mark_ready(order)
		self.assertEqual(self.read_labels(order)[1], "Ready for pickup")

	def test_a_returned_pickup_order_reads_as_returned(self):
		order = self.place_paid()
		# //// Neoffice — what its buyer collected comes back: upstream ships it first (return_against_order).
		delivery_note = self.mark_ready(order)
		self.hand_over(order, delivery_note)
		sales_return = make_sales_return(delivery_note)
		sales_return.flags.ignore_permissions = True
		sales_return.insert()
		sales_return.submit()
		self.assertEqual(self.read_owner(order)["state"]["label"], "Returned")
		view, _row = self.read_shopper(order)
		self.assertEqual(view["badge"]["label"], "Returned")
		self.assertNotIn("delivered", cstr(view["packages"]).lower().replace("'delivered", ""))

	def test_a_cancelled_pickup_order_says_nothing_about_a_shipment(self):
		order = self.confirm(self.place_cod())
		order.cancel()
		self.assertEqual(self.read_owner(order)["state"]["label"], "Cancelled")
		self.assertEqual(self.read_labels(order)[2], "This order was cancelled before pickup")
		html = render_customer_email("order_cancelled", get_order_context(order))["html"]
		self.assertIn("There is nothing to pick up", html)
		self.assertNotIn("shipped", html)

	def test_a_pickup_order_with_a_gift_card_follows_the_shirt(self):
		frappe.set_user(self.admin_user)
		product = create_gift_card_product(
			title=f"ZZ Pickup GC {frappe.generate_hash(length=6)}", denominations=[100], publish=1
		)
		frappe.set_user("Administrator")
		gift_card = product["variants"][0]["item_code"]
		order = self.place_paid([{"item_code": self.item, "qty": 1}, {"item_code": gift_card, "qty": 1}])
		detail = self.read_owner(order)
		self.assertEqual(detail["state"]["label"], "To prepare")
		self.assertEqual([line["item_code"] for line in detail["unfulfilled_lines"]], [self.item])
		self.hand_over(order, self.mark_ready(order))  # //// Neoffice
		self.assertEqual(self.read_owner(order)["state"]["label"], "Collected")

		digital = self.place_paid([{"item_code": gift_card, "qty": 1}])
		self.assertFalse(get_order(digital.name)["is_store_pickup"])
		self.assertIsNone(get_order(digital.name)["pickup_store"])

	def test_a_removed_or_renamed_pickup_location_still_has_a_name(self):
		order = self.place_paid()
		self.mark_ready(order)
		address = frappe.db.get_value(
			"Dynamic Link", {"link_doctype": "Warehouse", "link_name": self.store}, "parent"
		)
		frappe.db.set_value("Address", address, "address_title", "ZZ Renamed Counter")
		self.assertEqual(self.read_place(order), "ZZ Renamed Counter")  # //// Neoffice — see read_place

		frappe.delete_doc("Address", address, force=True)
		name = frappe.db.get_value("Warehouse", self.store, "warehouse_name")
		self.assertEqual(self.read_place(order), name)  # //// Neoffice — see read_place
		self.assertEqual(self.read_owner(order)["pickup_store"]["lines"], [])

		frappe.db.set_value("Sales Order", order.name, "custom_store", "ZZ Gone - ZZ")
		frappe.clear_document_cache("Sales Order", order.name)
		self.assertEqual(self.read_owner(order)["pickup_store"]["title"], "ZZ Gone - ZZ")
		frappe.db.set_value("Sales Order", order.name, "custom_store", "")
		frappe.clear_document_cache("Sales Order", order.name)
		self.assertIsNone(self.read_owner(order)["pickup_store"])
		self.assertIsNone(self.read_place(order))  # //// Neoffice — see read_place

	def test_emails_and_prints_name_the_store_and_never_a_shipping_address(self):
		order = self.place_paid()
		context = get_order_context(order)
		confirmation = render_customer_email("order_confirmation", context)["html"]
		# //// Neoffice — upstream draws a block "Pick up from" with the hours of the whole shop: our e-mail names the place
		# //// once, among its facts, and each place has its own hours (commera/pickup_places.py)
		for text in ("Store pickup", "ZZ Pickup Counter", "1 Pickup Street"):
			self.assertIn(text, confirmation)
		for text in ("Pick up from", "Sun to Thu, 9 to 5", "Shipping to"):
			self.assertNotIn(text, confirmation)
		picked_up = render_customer_email("order_delivered", context)
		self.assertEqual(picked_up["subject"], f"Your order {order.name} was picked up")
		self.assertNotIn("Delivered", picked_up["html"])
		# //// Neoffice — upstream's block is left out: the paper names the place among its facts (get_pickup_place).
		self.assertIsNone(get_order_confirmation_view(order)["doc"]["pickup_store"])
		self.assertIn(
			"ZZ Pickup Counter", frappe.get_print("Sales Order", order.name, "Commera Order Confirmation")
		)
		delivery_note = frappe.get_doc("Delivery Note", self.mark_ready(order))
		self.assertTrue(get_packing_slip_view(delivery_note)["doc"]["is_store_pickup"])
		slip = frappe.get_print("Delivery Note", delivery_note.name, "Commera Packing Slip")
		self.assertIn("Pick up by", slip)
		self.assertNotIn("Ship to", slip)

	def test_the_thank_you_page_gets_the_pickup_store(self):
		order = self.place_paid()
		frappe.set_user(self.shopper)
		details = account_sdk.get_order(order.name)
		self.assertTrue(details["is_store_pickup"])
		self.assertEqual(details["pickup_store"]["title"], "ZZ Pickup Counter")

	def test_a_pickup_order_reads_in_arabic(self):
		order = self.place_paid()
		self.mark_ready(order)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "ar"
		view, row = self.read_shopper(order)
		self.assertEqual(view["badge"]["label"], "جاهز للاستلام")
		self.assertEqual(view["hero_headline"], "جاهز للاستلام")  # //// Neoffice — our words, as above
		self.assert_no_delivery_words(row["next_step"])
		self.assertEqual(get_order(order.name)["state"]["label"], "جاهز للاستلام")

	def test_a_delivered_order_reads_as_it_did_before(self):
		order = self.place_paid(pickup=False)
		detail = self.read_owner(order)
		self.assertEqual(detail["state"]["label"], "To ship")
		self.assertFalse(detail.get("is_store_pickup"))
		self.assertIsNone(detail.get("pickup_store"))

		delivery_note = self.mark_ready(order)
		detail = self.read_owner(order)
		self.assertEqual(detail["state"]["label"], "Shipped")
		self.assertIn("marked as shipped", detail["fulfilment_events"][0]["text"])
		view, row = self.read_shopper(order)
		self.assertEqual(view["badge"]["label"], "In transit")
		self.assertIsNone(view["pickup_store"])
		self.assertNotIn("pick", f"{view['hero_headline']} {view['hero_subline']} {row['next_step']}".lower())

		deliver_package(order.name, delivery_note)
		self.assertEqual(
			[step["label"] for step in self.read_owner(order)["progress"]][-2:], ["Shipped", "Delivered"]
		)
		view, row = self.read_shopper(order)
		self.assertEqual(view["badge"]["label"], "Delivered")
		self.assertTrue(row["next_step"].startswith("Delivered"))
		context = get_order_context(order)
		self.assertIn("Shipping to", render_customer_email("order_confirmation", context)["html"])
		self.assertIn("What arrived", render_customer_email("order_delivered", context)["html"])
		slip = frappe.get_print("Delivery Note", delivery_note, "Commera Packing Slip")
		self.assertIn("Ship to", slip)

	def test_a_delivered_cod_order_still_says_cash_on_delivery(self):
		order = self.confirm(self.place_cod(pickup=False))
		self.assertEqual(self.read_owner(order)["payment_state"]["label"], "Cash on delivery")
		self.assertIn(
			"Pay on delivery", render_customer_email("order_confirmation", get_order_context(order))["html"]
		)
