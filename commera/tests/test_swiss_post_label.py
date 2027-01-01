# //// Neoffice — added file (no upstream equivalent)
"""The Swiss Post label of a parcel being packed (orders/labels.py) and the card of the accounts (shipping/swiss_post_card.py).

Swiss Post is a fake here: a real account would be invoiced for what a test orders."""

from contextlib import contextmanager
from io import BytesIO
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from pypdf import PdfWriter

from commera import refunds
from commera.api.admin import swiss_post as api
from commera.api.admin.fulfilment import (
	add_to_package,
	cancel_package_fulfilment,
	hold_package,
	mark_package_delivered,
	mark_package_fulfilled,
	mark_package_not_delivered,
	mark_processing,
	release_held_package,
	remove_from_package,
	split_package,
	unpack_package,
)
from commera.api.admin.orders import fulfil_order, get_order
from commera.api.admin.shipping import get_shipping_registry
from commera.customers.addresses import get_checkout_address_title
from commera.orders import labels, picking
from commera.orders.lifecycle import read_order_lifecycles
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.orders.status import update_sales_order_ecommerce_status
from commera.platform.roles import COMMERA_ADMIN
from commera.platform.session import system_user_session
from commera.shipping import shipment as shipments
from commera.shipping import swiss_post
from commera.shipping.fulfilment import new_shipment
from commera.shipping.tracking import read_order_tracking
from commera.shop_themes.papers_view import build_delivery_list_view
from commera.tests.test_admin_fulfilment import make_multi_item_order
from commera.tests.test_cart_checkout import deadlock_once_after, roll_back_retries_to_a_savepoint
from commera.tests.test_order_access import make_website_user

MERCHANT = "swiss-post-merchant@example.com"
SHOPPER = "swiss-post-shopper@example.com"
IDENT_CODE = "990012345612345678"
PRINTED_CODE = "99.00.123456.12345678"
A_PLUS, B_MAIL, BULK, ABROAD = 7001, 7002, 7003, 7004


class FakeSwissPost:
	"""Answers as the ERP's app does, and keeps what it was asked for."""

	def __init__(self):
		self.accounts = {
			swiss_post.PARCEL: [
				{
					"name": "Shop",
					"licence": "60001242",
					"client_identifier": "abc",
					"interface": "DCAPI",
				}
			],
			swiss_post.STAMP: [{"name": "Stamps", "user": "12345678", "environment": "Production"}],
		}
		self.labels, self.orders, self.previews, self.saved = [], [], [], []
		self.refusal = None
		self.dies = False
		self.while_asked = lambda: None
		self.catalogue_readings = []
		self.accepts_accounts = True

	def get_accounts(self, kind):
		return self.accounts[kind]

	def save_account(self, kind, name, values):
		self.saved.append((kind, name, values))
		self.accounts[kind] = self.accounts[kind] or [{"name": "New", **values}]
		return self.accounts[kind][0]["name"]

	def check_account(self, kind, name):
		return {"success": self.accepts_accounts, "message": "Unknown client"}

	def get_public_prices(self, service):
		prices = {
			swiss_post.ECONOMY: [(2, 9.0), (10, 12.0), (30, 21.0)],
			swiss_post.PRIORITY: [(2, 10.5), (10, 13.5), (30, 22.5)],
		}
		return prices.get(service, [(30, 31.0)])

	def get_supplements(self):
		return {"si": 1.5, "fra": 7.5, "man": 4.0}

	def get_rules(self, service):
		bulky = service == swiss_post.BULKY_ECONOMY
		return {
			"sizes": ["A6", "A7"] if bulky else ["A5", "A6", "A7"],
			"options": ["si", "fra"] if bulky else ["si", "fra", "man"],
			"instructions": {"zaw3211": "Direct delivery to an upper floor"},
		}

	def make_parcel_label(self, account, shipment, details, recipient):
		if self.refusal:
			return self.refusal
		self.labels.append({"account": account, "shipment": shipment, "recipient": recipient, **details})
		# The ERP's app saves the Shipment while it makes the label: whoever holds an older copy is refused.
		doc = frappe.get_doc("Shipment", shipment)
		doc.tracking_url = f"http://www.post.ch/swisspost-tracking?formattedParcelCodes={IDENT_CODE}"
		doc.save()
		return {"success": True, "tracking_number": IDENT_CODE, "pdf_url": self.keep_file(shipment)}

	def keep_file(self, shipment):
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"label-{shipment}.pdf",
				"content": make_pdf(shipment),
				"is_private": 1,
				"attached_to_doctype": "Shipment",
				"attached_to_name": shipment,
			}
		)
		return file.insert().file_url

	def get_stamps(self, account, *, fresh=False):
		self.catalogue_readings.append(fresh)
		row = {"max_weight": 500, "tracked": 0, "size_din": "B5", "domestic": 1, "bulk": 0}
		return [
			{**row, "product_number": B_MAIL, "product_name": "B Mail", "price": 1.1, "delivery": "B"},
			{
				**row,
				"product_number": A_PLUS,
				"product_name": "A Plus",
				"price": 3.1,
				"delivery": "A+",
				"tracked": 1,
			},
			{
				**row,
				"product_number": BULK,
				"product_name": "B Bulk",
				"price": 0.9,
				"delivery": "B",
				"bulk": 1,
			},
			{
				**row,
				"product_number": ABROAD,
				"product_name": "Abroad",
				"price": 0.5,
				"delivery": "I",
				"domestic": 0,
			},
		]

	def preview_stamp(self, account, stamp, recipient):
		self.previews.append(recipient)
		return {"success": True, "price": stamp["price"], "image_data": "data:image/png;base64,AAAA"}

	def get_label_format(self):
		return None

	def order_stamp(self, account, stamp, recipient, reference, shipment, label_format=None):
		self.while_asked()
		if self.refusal:
			return self.refusal
		self.orders.append({"stamp": stamp["name"], "reference": reference, **recipient})
		if self.dies:
			raise WorkerKilled
		return {
			"success": True,
			"order_name": f"WS-{len(self.orders)}",
			"order_id": "4711",
			"price": stamp["price"],
			"stamp_url": self.keep_file(shipment),
			"tracking_number": IDENT_CODE if stamp["number"] == A_PLUS else "",
		}


def make_pdf(title: str) -> bytes:
	"""A real one, for Frappe reads a PDF it is given; and one of its own, for two files of one content are one file."""
	writer = PdfWriter()
	writer.add_blank_page(width=100, height=150)
	writer.add_metadata({"/Title": title})
	content = BytesIO()
	writer.write(content)
	return content.getvalue()


class WorkerKilled(BaseException):
	"""What gunicorn does to a request that lasts too long: no `except Exception` sees it."""


class TestSwissPostLabel(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		# A stamp is kept by a commit before and after it is ordered. Here it is a savepoint: rolling back to it is what the
		# framework does of a request that fails, and nothing of the test stays on the site.
		self.enterContext(
			patch.object(frappe.db, "commit", side_effect=lambda: frappe.db.savepoint("committed"))
		)
		self.post = FakeSwissPost()
		self.enterContext(swiss_post.use_swiss_post(self.post))
		self.order = self.make_order()
		create_user(MERCHANT, COMMERA_ADMIN)
		frappe.set_user(MERCHANT)
		self.package = mark_processing(self.order.name)["delivery_note"]

	def make_address(self, title: str, country: str = "Switzerland", **links) -> str:
		address = {
			"doctype": "Address",
			"address_title": title,
			"address_type": "Shipping",
			"address_line1": "Rue du Modèle 12",
			"city": "Exempleville",
			"pincode": "1000",
			"country": country,
			"links": [{"link_doctype": doctype, "link_name": name} for doctype, name in links.items()],
		}
		return frappe.get_doc(address).insert(ignore_permissions=True).name

	def make_order(self, country: str = "Switzerland", **fields):
		order = make_multi_item_order()
		order.db_set(
			{
				"shipping_address_name": self.make_address("Lou Berger", country, Customer=order.customer),
				"company_address": self.make_address("Atelier Exemple", Company=order.company),
				"contact_email": SHOPPER,
				**fields,
			}
		)
		return order

	def make_label(self, service=swiss_post.ECONOMY, weight=1.4, price=9.0, **choices):
		return api.make_label(self.order.name, self.package, service, weight, price, **choices)

	def make_stamp(self, number=A_PLUS, price=3.1, weight=0.2):
		return self.make_label(f"{swiss_post.STAMP_SERVICE}{number}", weight, price)

	def fail_to_stamp(self, error, text=None, **stamp):
		"""A request that fails: whatever it had not committed is undone."""
		frappe.db.commit()
		with self.assertRaisesRegex(error, text or ""):
			self.make_stamp(**stamp)
		frappe.db.rollback(save_point="committed")

	def cancel_label(self):
		"""From the page as it is now."""
		package = self.read_package()
		return api.cancel_label(
			self.order.name, self.package, package["shipment"], unanswered=package["label"]["unanswered"]
		)

	def look_at_webstamp(self, minutes=3):
		"""The merchant comes back later and says that he has looked."""
		with patch.object(
			swiss_post, "now_datetime", return_value=frappe.utils.add_to_date(None, minutes=minutes)
		):
			return self.cancel_label()

	def read_package(self) -> dict:
		packages = get_order(self.order.name)["packages"]
		return next(package for package in packages if package["id"] == self.package)

	def read_status(self) -> str:
		"""A job recounts it once the change is committed: here the test does."""
		update_sales_order_ecommerce_status(self.order.name)
		return frappe.db.get_value("Sales Order", self.order.name, "custom_ecommerce_status")

	def test_a_label_is_made_and_the_parcel_has_not_left(self):
		made = self.make_label(options=["si"], price=10.5, size="A7")

		package = self.read_package()
		self.assertEqual(made["tracking_number"], PRINTED_CODE)
		self.assertEqual(package["status"], "in_progress")
		self.assertEqual(
			{key: package["label"][key] for key in ("title", "size", "cost", "currency")},
			{"title": swiss_post.ECONOMY, "size": "A7", "cost": 10.5, "currency": "CHF"},
		)
		self.assertEqual(package["tracking"]["number"], PRINTED_CODE)
		self.assertTrue(package["tracking"]["url"].startswith("https://www.post.ch/"))
		[asked] = self.post.labels
		self.assertEqual((asked["account"], asked["options"], asked["weight"]), ("Shop", ["si"], 1.4))
		self.assertEqual(self.read_status(), "Preparing for Shipment")

	def read_as_buyer(self) -> tuple:
		"""The number the buyer reads: on the order, in the list of the deliveries, and what « Track » opens."""
		with self.set_user(self.buyer):
			[package] = build_order_detail_view(self.order.name)["packages"]
			parcels = build_delivery_list_view()["deliveries"]
		[parcel] = [parcel for parcel in parcels if parcel["name"] == self.package]
		number = (package["tracking"] or {}).get("number")
		return number, PRINTED_CODE in " ".join(parcel["details"]), package["show_track_cta"]

	def test_the_buyer_reads_the_number_once_the_parcel_has_left(self):
		self.buyer = make_website_user()
		self.order.db_set("owner", self.buyer)
		self.make_label()
		self.assertEqual(self.read_as_buyer(), (None, False, False))
		self.assertFalse(read_order_tracking(self.order.name)["has_tracking"])

		mark_package_fulfilled(self.order.name, self.package)
		self.assertEqual(self.read_as_buyer(), (PRINTED_CODE, True, True))

	def test_the_order_says_what_was_made_for_which_package(self):
		self.make_label()

		texts = [event["text"] for event in get_order(self.order.name)["fulfilment_events"]]
		self.assertTrue([text for text in texts if "Package 1" in text and "CHF 9.00" in text], texts)

	def test_shipping_the_parcel_sends_its_number(self):
		self.make_label()
		sent = []
		with patch.object(
			shipments, "fire_event", side_effect=lambda *args, **kwargs: sent.append((args, kwargs))
		):
			mark_package_fulfilled(self.order.name, self.package)

		[(args, kwargs)] = sent
		self.assertEqual(args, ("order_shipment_dispatched", "Sales Order", self.order.name))
		self.assertEqual(kwargs["data"]["awb"], PRINTED_CODE)
		self.assertEqual(self.read_status(), "Shipped")
		self.assertTrue(read_order_tracking(self.order.name)["has_tracking"])

	def test_a_parcel_sent_from_the_erp_leaves_with_its_label_too(self):
		self.make_label()
		frappe.get_doc("Delivery Note", self.package).submit()

		self.assertEqual(self.read_status(), "Shipped")
		self.assertEqual(read_order_tracking(self.order.name)["awb"], PRINTED_CODE)

	def test_a_parcel_left_the_day_it_was_shipped_and_not_the_day_of_its_label(self):
		self.make_label()
		frappe.db.set_value(
			"Shipment", self.read_package()["shipment"], "pickup_date", frappe.utils.add_days(None, -2)
		)
		mark_package_fulfilled(self.order.name, self.package)

		shipped_on = read_order_lifecycles([self.order.name])[self.order.name]["shipped_on"]
		self.assertEqual(frappe.utils.getdate(shipped_on), frappe.utils.getdate())

	def test_the_label_of_a_second_parcel_does_not_hide_the_first_one_that_left(self):
		line = self.order.items[0]
		second = split_package(self.order.name, self.package, [{"so_detail": line.name, "qty": 1}])[
			"delivery_note"
		]
		self.make_label()
		mark_package_fulfilled(self.order.name, self.package)
		self.assertEqual(self.read_status(), "Partially Shipped")

		api.make_label(self.order.name, second, swiss_post.ECONOMY, 1, 9.0)
		self.order.reload().notify_update()

		self.assertEqual(self.read_status(), "Partially Shipped")
		self.assertEqual(read_order_tracking(self.order.name)["awb"], PRINTED_CODE)

	def test_a_second_click_makes_no_second_label(self):
		self.make_label(request_key=self.order.name)
		self.make_label(request_key=self.order.name)
		with self.assertRaisesRegex(frappe.ValidationError, "already has its label"):
			self.make_label(request_key="another window")

		self.assertEqual(len(self.post.labels), 1)

	def test_a_refusal_leaves_the_parcel_as_it_was_and_says_why(self):
		self.post.refusal = {
			"success": False,
			"message": "API Error: 400 {…}",
			"reason": "The postcode does not exist",
		}
		frappe.db.savepoint("before_the_request")
		with self.assertRaisesRegex(swiss_post.LabelRefusedError, "The postcode does not exist"):
			self.make_label()
		frappe.db.rollback(save_point="before_the_request")

		package = self.read_package()
		self.assertEqual(
			(package["status"], package["label"], package["tracking"]), ("in_progress", None, None)
		)

	def test_a_stamp_is_ordered_with_the_address_and_the_number_of_the_order(self):
		self.make_stamp()

		[ordered] = self.post.orders
		self.assertEqual((ordered["stamp"], ordered["reference"]), ("A Plus", self.order.name))
		self.assertEqual(
			(ordered["recipient_street"], ordered["recipient_zip"]), ("Rue du Modèle 12", "1000")
		)
		package = self.read_package()
		self.assertEqual((package["label"]["kind"], package["label"]["cost"]), ("stamp", 3.1))
		self.assertEqual(package["tracking"]["number"], PRINTED_CODE)

	def test_a_stamp_without_a_number_leaves_too(self):
		self.make_stamp(B_MAIL, 1.1)
		mark_package_fulfilled(self.order.name, self.package)
		mark_package_delivered(self.order.name, self.package, collected="no")
		mark_package_not_delivered(self.order.name, self.package)

		package = self.read_package()
		self.assertEqual((package["status"], package["tracking"]), ("fulfilled", None))
		self.assertEqual(self.read_status(), "Shipped")

	def test_an_order_with_a_labelled_package_is_not_shipped_from_the_list(self):
		"""The list ships the whole order on a delivery note of its own: the label paid for would stay on the package."""
		self.make_label()
		with self.assertRaisesRegex(frappe.ValidationError, "Package 1 already has its Swiss Post label"):
			fulfil_order(self.order.name)
		self.assertEqual(len(get_order(self.order.name)["packages"]), 1)

		self.cancel_label()
		self.post.dies = True
		self.fail_to_stamp(WorkerKilled)
		with self.assertRaisesRegex(frappe.ValidationError, "Package 1 already has its Swiss Post label"):
			fulfil_order(self.order.name)

	def test_a_parcel_sent_from_the_erp_while_on_hold_stays_sent(self):
		self.make_label()
		hold_package(self.order.name, self.package, "Other")
		frappe.get_doc("Delivery Note", self.package).submit()
		release_held_package(self.order.name, self.package)
		hold_package(self.order.name, self.package, "Other")
		release_held_package(self.order.name, self.package)

		self.assertEqual(self.read_status(), "Shipped")
		self.assertTrue(read_order_tracking(self.order.name)["has_tracking"])

	def test_only_a_label_is_made_before_the_parcel_has_left(self):
		"""The ERP refuses the Shipment of a package that is not shipped yet, and still does for every other carrier."""
		dn = frappe.get_doc("Delivery Note", self.package)

		def make_shipment(**fields):
			shipment = new_shipment(dn, dn.company_address, dn.shipping_address_name)
			shipment.update(fields)
			shipment.append("shipment_delivery_note", {"delivery_note": dn.name})
			return shipment.insert()

		with system_user_session():
			with self.assertRaises(frappe.ValidationError):
				make_shipment()
			self.assertEqual(make_shipment(custom_label_details="{}").docstatus, 0)

	def test_a_shipment_made_in_the_erp_is_named_and_not_taken_for_a_label(self):
		self.make_label()
		shipment = self.read_package()["shipment"]
		frappe.db.set_value("Shipment", shipment, "custom_label_details", None)

		with self.assertRaisesRegex(frappe.ValidationError, f"already has the shipment {shipment}"):
			self.make_label()

	def test_two_labels_that_lock_each_other_out_are_both_made(self):
		roll_back_retries_to_a_savepoint(self, "committed")
		once = deadlock_once_after(labels.make_package_label)
		with patch.object(labels, "make_package_label", once):
			made = self.make_label(request_key=self.order.name)

		self.assertEqual((once.call_count, made["tracking_number"]), (2, PRINTED_CODE))
		self.assertEqual(self.read_package()["label"]["cost"], 9.0)

	def test_a_stamp_already_asked_is_not_asked_again_after_a_deadlock(self):
		roll_back_retries_to_a_savepoint(self, "committed")
		once = deadlock_once_after(labels.make_package_label)
		with (
			patch.object(labels, "make_package_label", once),
			self.assertRaisesRegex(frappe.ValidationError, "already has its label"),
		):
			self.make_stamp()

		self.assertEqual((once.call_count, len(self.post.orders)), (2, 1))

	def test_the_order_is_held_while_swiss_post_answers(self):
		"""The trace of the stamp is committed midway, and a commit gives back what the transaction held."""
		refunds.release_order(self.order.name)
		self.addCleanup(refunds.release_order, self.order.name)
		to_the_commit, held = [], []

		def commit():
			while to_the_commit:
				refunds.release_order(to_the_commit.pop())

		self.post.while_asked = lambda: held.append(refunds.is_held(self.order.name))
		with (
			patch.object(refunds, "release_after_transaction", side_effect=to_the_commit.append),
			patch.object(frappe.db, "commit", side_effect=commit),
		):
			self.make_stamp()

		self.assertEqual(held, [True])

	def test_a_page_read_before_the_answer_does_not_throw_a_good_stamp_away(self):
		self.post.dies = True
		self.fail_to_stamp(WorkerKilled)
		read = self.read_package()
		self.assertTrue(read["label"]["unanswered"])
		answer = {"order_ref": "4711", "shipment_ref": "WS-1", "awb": PRINTED_CODE, "tracking_url": None}
		answer.update(
			carrier="La Poste", label_url="/private/files/a.png", cost_amount=3.1, cost_currency="CHF"
		)
		swiss_post.keep_charged_stamp(read["shipment"], answer)

		with self.assertRaisesRegex(frappe.ValidationError, "changed in the meantime"):
			api.cancel_label(self.order.name, self.package, read["shipment"], unanswered=True)

		self.assertEqual(self.read_package()["tracking"]["number"], PRINTED_CODE)

	def test_the_erp_s_own_form_does_not_cancel_a_stamp_nobody_has(self):
		self.post.dies = True
		self.fail_to_stamp(WorkerKilled)
		shipment = self.read_package()["shipment"]
		frappe.set_user("Administrator")

		with self.assertRaisesRegex(frappe.ValidationError, "Look at your WebStamp"):
			frappe.get_doc("Shipment", shipment).cancel()

	def test_nothing_that_can_fail_comes_between_the_trace_of_a_stamp_and_its_order(self):
		with patch.object(FakeSwissPost, "get_label_format", side_effect=RuntimeError("no format")):
			self.fail_to_stamp(RuntimeError, "no format")

		self.assertIsNone(self.read_package()["label"])

	def test_an_address_without_its_postal_code_is_refused_before_anything_is_charged(self):
		"""The ERP's app refuses it as well, but once Swiss Post has charged the stamp."""
		frappe.db.set_value("Address", self.order.shipping_address_name, "pincode", "")
		for make in (self.make_label, self.make_stamp):
			with (
				self.subTest(make.__name__),
				self.assertRaisesRegex(frappe.ValidationError, "Complete the delivery address"),
			):
				make()
		self.assertEqual((self.post.labels, self.post.orders), ([], []))

	def test_a_stamp_without_an_answer_stays_on_its_package_until_the_merchant_has_looked(self):
		self.post.refusal = {"success": False, "message": "timeout", "uncertain": True}
		self.fail_to_stamp(swiss_post.StampUncertainError)

		package = self.read_package()
		self.assertTrue(package["label"]["unanswered"])
		self.assertEqual((package["status"], package["tracking"]), ("in_progress", None))
		texts = [event["text"] for event in get_order(self.order.name)["fulfilment_events"]]
		self.assertTrue([text for text in texts if "did not answer" in text], texts)

		self.post.refusal = None
		self.fail_to_stamp(frappe.ValidationError, "Look at your WebStamp")
		for ship in (
			lambda: mark_package_fulfilled(self.order.name, self.package),
			lambda: frappe.get_doc("Delivery Note", self.package).submit(),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "Look at your WebStamp"):
				ship()
			frappe.db.rollback(save_point="committed")
		with self.assertRaisesRegex(frappe.ValidationError, "nothing to print"):
			api.print_label(self.order.name, self.package)
		self.assertEqual(self.post.orders, [])

		self.look_at_webstamp()
		self.assertIsNone(self.read_package()["label"])
		self.make_stamp()
		self.assertEqual(len(self.post.orders), 1)
		self.assertFalse(self.read_package()["label"]["unanswered"])

	def test_a_request_killed_while_it_waits_orders_no_second_stamp(self):
		self.post.dies = True
		self.fail_to_stamp(WorkerKilled)

		self.post.dies = False
		self.assertTrue(self.read_package()["label"]["unanswered"])
		self.fail_to_stamp(frappe.ValidationError, "Look at your WebStamp")
		shipment = frappe.db.get_value("Shipment", {"custom_sales_order": self.order.name})
		frappe.set_user("Administrator")
		with self.assertRaisesRegex(frappe.ValidationError, "already asked for"):
			shipments.book(shipment)
		self.assertEqual(len(self.post.orders), 1)

	def test_a_stamp_still_waited_for_is_not_given_up(self):
		self.post.dies = True
		self.fail_to_stamp(WorkerKilled)

		with self.assertRaisesRegex(frappe.ValidationError, "may still answer"):
			self.look_at_webstamp(minutes=1)
		self.assertTrue(self.read_package()["label"]["unanswered"])

	def test_who_waits_the_two_minutes_of_the_message_can_give_the_stamp_up(self):
		self.post.dies = True
		self.fail_to_stamp(WorkerKilled)

		with self.assertRaisesRegex(frappe.ValidationError, "Wait two minutes"):
			self.look_at_webstamp(minutes=1)
		self.look_at_webstamp(minutes=2)
		self.assertIsNone(self.read_package()["label"])

	def test_a_refused_stamp_charged_nothing_and_leaves_the_package_free(self):
		self.post.refusal = {"success": False, "message": "Not enough credit"}
		self.fail_to_stamp(swiss_post.LabelRefusedError, "Not enough credit")

		self.assertIsNone(self.read_package()["label"])
		self.post.refusal = None
		self.make_stamp()
		self.assertEqual(self.read_package()["label"]["cost"], 3.1)

	def test_a_charged_stamp_outlives_a_failure_of_the_rest(self):
		with patch.object(shipments, "apply_booking_result", side_effect=RuntimeError("no disk")):
			self.fail_to_stamp(RuntimeError)

		package = self.read_package()
		self.assertEqual((package["label"]["cost"], package["tracking"]["number"]), (3.1, PRINTED_CODE))
		with self.assertRaisesRegex(frappe.ValidationError, "already has its label"):
			self.make_stamp()
		self.assertEqual(len(self.post.orders), 1)

	def test_the_price_the_merchant_read_is_the_one_he_pays(self):
		with self.assertRaisesRegex(frappe.ValidationError, "CHF 9.00"):
			self.make_label(price=7.0)
		with self.assertRaisesRegex(frappe.ValidationError, "CHF 3.10"):
			self.make_stamp(price=2.9)

		self.assertEqual((self.post.labels, self.post.orders), ([], []))

	def test_a_price_that_moved_by_one_centime_is_shown_first(self):
		with self.assertRaisesRegex(frappe.ValidationError, "CHF 3.10"):
			self.make_stamp(price=3.09)
		self.assertTrue(self.post.catalogue_readings[-1], "the price of an hour ago is compared")

	def test_a_label_names_the_buyer_and_not_the_title_of_the_checkout_s_address(self):
		"""The checkout titles an address « Shop Shipping Address - … », which was printed on the label."""
		customer = self.order.customer
		name = frappe.db.get_value("Customer", customer, "customer_name")
		frappe.db.set_value(
			"Address",
			self.order.shipping_address_name,
			"address_title",
			get_checkout_address_title("Shipping", customer),
		)

		self.assertEqual(api.get_label_choices(self.order.name, self.package)["recipient"][0], name)
		self.make_label()
		self.assertEqual(self.post.labels[0]["recipient"], name)
		self.cancel_label()
		self.make_stamp()
		[ordered] = self.post.orders
		self.assertEqual((ordered["recipient_company"], ordered["recipient_name"]), ("", name))

	def test_a_parcel_on_hold_that_left_is_still_followed(self):
		self.make_label()
		mark_package_fulfilled(self.order.name, self.package)
		hold_package(self.order.name, self.package, "Other")

		self.assertTrue(read_order_tracking(self.order.name)["has_tracking"])
		self.assertEqual(self.read_status(), "Shipped")

	def test_a_stamp_without_a_number_does_not_hide_the_parcel_sent_before(self):
		line = self.order.items[0]
		second = split_package(self.order.name, self.package, [{"so_detail": line.name, "qty": 1}])[
			"delivery_note"
		]
		self.make_label()
		mark_package_fulfilled(self.order.name, self.package)
		self.package = second
		self.make_stamp(B_MAIL, 1.1)
		mark_package_fulfilled(self.order.name, self.package)

		self.assertEqual(read_order_tracking(self.order.name)["awb"], PRINTED_CODE)

	def test_what_swiss_post_does_not_carry_is_refused_before_it_is_asked(self):
		cases = (
			{"weight": 31, "price": 21},
			{"weight": 0},
			{"service": "Drone"},
			{"service": swiss_post.BULKY_ECONOMY, "price": 31, "size": "A5"},
			{"service": swiss_post.BULKY_ECONOMY, "price": 35, "options": ["man"]},
			{"instructions": ["zaw9999"]},
			{"service": f"{swiss_post.STAMP_SERVICE}{A_PLUS}", "weight": 0.6, "price": 3.1},
			{"service": f"{swiss_post.STAMP_SERVICE}{ABROAD}", "weight": 0.1, "price": 0.5},
		)
		for case in cases:
			with self.subTest(**case), self.assertRaises(frappe.ValidationError):
				self.make_label(**case)

		self.assertEqual((self.post.labels, self.post.orders), ([], []))

	def test_an_address_abroad_or_an_erp_without_an_account_is_not_offered_a_label(self):
		self.assertTrue(get_order(self.order.name)["swiss_post"])

		frappe.set_user("Administrator")
		abroad = self.make_order("France")
		frappe.set_user(MERCHANT)
		package = mark_processing(abroad.name)["delivery_note"]
		self.assertFalse(get_order(abroad.name)["swiss_post"])
		with self.assertRaises(frappe.ValidationError):
			api.make_label(abroad.name, package, swiss_post.ECONOMY, 1, 9.0)

		self.post.accounts = {swiss_post.PARCEL: [], swiss_post.STAMP: []}
		self.assertFalse(get_order(self.order.name)["swiss_post"])

	def test_a_labelled_package_is_not_changed_and_the_label_is_cancelled_first(self):
		self.make_label()
		line = {"so_detail": self.order.items[0].name, "qty": 1}
		for change in (
			lambda: add_to_package(self.order.name, self.package, [line]),
			lambda: split_package(self.order.name, self.package, [line]),
			lambda: remove_from_package(self.order.name, self.package, [line]),
			lambda: unpack_package(self.order.name, self.package),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "Cancel the label"):
				change()

		frappe.db.set_value("Delivery Note", self.package, "custom_label_printed_at", frappe.utils.now())
		self.cancel_label()
		package = self.read_package()
		self.assertIsNone(package["label"])
		self.assertIsNone(package["label_printed_at"], "the next label would be said printed already")
		self.make_label()
		self.cancel_label()
		unpack_package(self.order.name, self.package)

		self.assertEqual(get_order(self.order.name)["packages"], [])

	def test_a_parcel_that_left_with_its_label_can_be_taken_back(self):
		self.make_label()
		mark_package_fulfilled(self.order.name, self.package)
		with self.assertRaisesRegex(frappe.ValidationError, "already been shipped"):
			self.cancel_label()

		cancel_package_fulfilment(self.order.name, self.package)

		self.assertEqual(get_order(self.order.name)["packages"], [])

	def test_the_window_shows_the_services_at_the_price_of_the_weight(self):
		self.order.db_set("custom_delivery_option", "PostPac Priority, 1 day")

		choices = api.get_label_choices(self.order.name, self.package)

		self.assertEqual(choices["kinds"], ["parcel", "stamp"])
		chosen = [service["code"] for service in choices["services"] if service["chosen_by_buyer"]]
		self.assertEqual(chosen, [swiss_post.PRIORITY])
		self.assertEqual(choices["recipient"], ["Lou Berger", "Rue du Modèle 12", "1000 Exempleville"])
		self.assertEqual(choices["sender"][0], "Atelier Exemple")
		self.assertEqual((choices["weight"], choices["weight_is_known"]), (2.5, False))

	def test_the_weight_is_said_to_come_from_the_products_only_when_each_has_one(self):
		first, *others = {row.item_code for row in self.order.items}
		frappe.db.set_value("Item", first, {"weight_per_unit": 0.2, "weight_uom": "Kg"})
		if others:
			self.assertFalse(api.get_label_choices(self.order.name, self.package)["weight_is_known"])
		for item in others:
			frappe.db.set_value("Item", item, {"weight_per_unit": 0.2, "weight_uom": "Kg"})

		choices = api.get_label_choices(self.order.name, self.package)

		units = sum(row.qty for row in self.order.items)
		self.assertTrue(choices["weight_is_known"])
		self.assertAlmostEqual(choices["weight"], 0.2 * units)

	def test_a_delivery_weighed_in_grams_is_a_parcel_in_kilos(self):
		if not frappe.db.exists("UOM", "Gramme"):
			frappe.get_doc({"doctype": "UOM", "uom_name": "Gramme"}).insert(ignore_permissions=True)
		units = sum(row.qty for row in self.order.items)
		for line in frappe.get_all("Delivery Note Item", {"parent": self.package}, ["name", "qty"]):
			weights = {"weight_per_unit": 500, "total_weight": 500 * line.qty, "weight_uom": "Gramme"}
			frappe.db.set_value("Delivery Note Item", line.name, weights)

		choices = api.get_label_choices(self.order.name, self.package)

		self.assertEqual((choices["weight"], choices["weight_is_known"]), (0.5 * units, True))

	def test_the_stamps_shown_first_are_the_cheapest_that_carry_the_weight(self):
		choices = api.get_stamp_choices(self.order.name, self.package, 0.2)

		codes = [f"{swiss_post.STAMP_SERVICE}{number}" for number in (A_PLUS, B_MAIL)]
		self.assertEqual(choices["suggested"], codes)
		self.assertEqual(len(choices["stamps"]), 3, "a stamp for abroad is offered")
		self.assertEqual(api.get_stamp_choices(self.order.name, self.package, 0.6)["suggested"], [])

	def test_a_preview_orders_nothing(self):
		seen = api.preview_stamp(self.order.name, self.package, f"{swiss_post.STAMP_SERVICE}{A_PLUS}")

		self.assertEqual(seen["price"], 3.1)
		self.assertEqual(self.post.previews[0]["recipient_city"], "Exempleville")
		self.assertEqual(self.post.orders, [])

	def test_the_label_opens_to_be_printed(self):
		self.make_label()
		response = frappe._dict()
		with patch.object(frappe.local, "response", response):
			api.print_label(self.order.name, self.package)

		self.assertTrue(response.filecontent.startswith(b"%PDF"))
		self.assertEqual(response.display_content_as, "inline")

	def test_a_shopper_reaches_none_of_it(self):
		self.make_label()
		frappe.set_user(make_website_user())
		order, package = self.order.name, self.package
		for call in (
			lambda: api.get_label_choices(order, package),
			lambda: api.get_stamp_choices(order, package, 1),
			lambda: api.preview_stamp(order, package, "WebStamp:1"),
			lambda: api.make_label(order, package, swiss_post.ECONOMY, 1, 9.0),
			lambda: api.cancel_label(order, package, "SHIPMENT-1"),
			lambda: api.print_label(order, package),
			api.get_card,
			lambda: api.save_account("parcel", {}),
			lambda: api.check_account("parcel"),
			lambda: api.save_prices({}),
			lambda: api.save_label_size("A6"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_who_writes_delivery_notes_without_shipping_orders_no_label(self):
		"""Sales User writes the delivery note in ERPNext, and creates no Shipment."""
		seller = "swiss-post-seller@example.com"
		frappe.set_user("Administrator")
		create_user(seller, "Sales User")
		order, package = self.order.name, self.package
		frappe.set_user(seller)
		self.assertTrue(frappe.has_permission("Delivery Note", "write", doc=package))
		for call in (
			lambda: api.get_label_choices(order, package),
			lambda: api.make_label(order, package, swiss_post.ECONOMY, 1, 9.0),
			lambda: api.cancel_label(order, package, "SHIPMENT-1"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_who_ships_in_the_erp_makes_the_label_here_too(self):
		keeper = "swiss-post-keeper@example.com"
		frappe.set_user("Administrator")
		create_user(keeper, "Stock Manager", "Sales User")
		frappe.set_user(keeper)

		self.assertTrue(api.get_label_choices(self.order.name, self.package)["services"])


@contextmanager
def another_connection():
	"""The framework's own `secondary_connection` leaves the test on the second one after its first use."""
	first = frappe.local.db
	frappe.connect()
	try:
		yield
	finally:
		frappe.local.db.close()
		frappe.local.db = first


class TestALabelMadeMeanwhile(IntegrationTestCase):
	"""Two requests at once, on two connections. The second one waited for its turn: its transaction began before the label
	of the first was committed, and a plain read still shows it the package without one."""

	PACKAGE = "ZZ-PACKAGE-OF-TWO-WINDOWS"

	def setUp(self):
		self.forget()
		self.addCleanup(self.forget)

	def forget(self):
		frappe.db.rollback()
		names = frappe.get_all("Shipment Delivery Note", {"delivery_note": self.PACKAGE}, pluck="parent")
		frappe.db.delete("Shipment", {"name": ["in", names or [""]]})
		frappe.db.delete("Shipment Delivery Note", {"delivery_note": self.PACKAGE})
		frappe.db.commit()

	def make_label_meanwhile(self, **fields):
		"""The rows alone: the reading is what is tried here."""
		self.assertEqual(frappe.db.count("Shipment Delivery Note", {"delivery_note": self.PACKAGE}), 0)
		with another_connection():
			details = {"kind": "parcel", "title": swiss_post.ECONOMY, "size": "A6", "price": 9}
			shipment = frappe.new_doc("Shipment")
			shipment.update({"custom_label_details": frappe.as_json({**details, **fields}), "docstatus": 1})
			shipment.update({"name": self.PACKAGE, "custom_shipment_status": "Ready To Ship"})
			shipment.db_insert()
			link = {"parent": self.PACKAGE, "parenttype": "Shipment", "parentfield": "shipment_delivery_note"}
			frappe.get_doc(
				{"doctype": "Shipment Delivery Note", "delivery_note": self.PACKAGE, "docstatus": 1, **link}
			).db_insert()
			frappe.db.commit()
		self.assertEqual(frappe.db.count("Shipment Delivery Note", {"delivery_note": self.PACKAGE}), 0)

	def test_it_is_not_changed_nor_deleted_under_its_label(self):
		self.make_label_meanwhile()
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the label"):
			picking.refuse_labelled_package(self.PACKAGE)

	def test_it_does_not_leave_with_a_stamp_nobody_has(self):
		self.make_label_meanwhile(asked_at="2026-12-23 10:00:00")
		with self.assertRaisesRegex(frappe.ValidationError, "Look at your WebStamp"):
			picking.refuse_unanswered_stamp(self.PACKAGE)

	def test_it_leaves_with_its_label(self):
		self.make_label_meanwhile()
		with patch.object(picking, "apply_status") as apply_status:
			picking.leave_with_label(self.PACKAGE)

		self.assertEqual(apply_status.call_args.args[0].name, self.PACKAGE)

	def test_it_gets_no_second_label(self):
		self.make_label_meanwhile()
		with (
			patch.object(labels, "require_offered"),
			self.assertRaisesRegex(frappe.ValidationError, "already has its label"),
		):
			labels.validate_can_be_labelled(frappe._dict(), frappe._dict(name=self.PACKAGE, docstatus=0))


class TestSwissPostCard(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.post = FakeSwissPost()
		self.enterContext(swiss_post.use_swiss_post(self.post))
		create_user(MERCHANT, COMMERA_ADMIN)
		frappe.set_user(MERCHANT)

	def test_the_card_never_says_a_secret_nor_a_whole_number(self):
		card = api.get_card()

		self.assertEqual((card["parcel"]["number"], card["stamp"]["number"]), ("60••••42", "12••••78"))
		self.assertNotIn("abc", frappe.as_json(card))

	def test_an_account_swiss_post_refuses_is_not_kept(self):
		self.post.accepts_accounts = False
		with self.assertRaisesRegex(frappe.ValidationError, "Unknown client"):
			api.save_account("parcel", {"client_secret": "typo"})

	def test_a_new_account_needs_every_field_and_a_linked_one_only_what_changes(self):
		api.save_account("parcel", {"client_secret": "new secret", "licence": ""})
		self.assertEqual(self.post.saved, [("parcel", "Shop", {"client_secret": "new secret"})])

		self.post.accounts[swiss_post.STAMP] = []
		with self.assertRaisesRegex(frappe.ValidationError, "every field"):
			api.save_account("stamp", {"user": "12345678"})
		card = api.save_account("stamp", {"user": "12345678", "password": "secret"})

		self.assertTrue(card["stamp"]["checked_at"])

	def test_the_prices_of_a_contract_replace_the_public_ones(self):
		api.save_prices({swiss_post.ECONOMY: {"2": 7.2, "10": 0}})

		self.assertEqual(swiss_post.get_parcel_price(swiss_post.ECONOMY, 1.4), 7.2)
		self.assertEqual(swiss_post.get_parcel_price(swiss_post.ECONOMY, 5, ["si"]), 13.5)
		with self.assertRaises(frappe.ValidationError):
			api.save_prices({swiss_post.ECONOMY: {"2": -1}})

	def test_a_price_written_with_a_comma_is_read_as_written(self):
		api.save_prices({swiss_post.ECONOMY: {"2": "7,5"}})

		self.assertEqual(swiss_post.get_parcel_price(swiss_post.ECONOMY, 1.4), 7.5)
		for written in ("abc", "inf", "1,000.50"):
			with (
				self.subTest(written=written),
				self.assertRaisesRegex(frappe.ValidationError, "not a number"),
			):
				api.save_prices({swiss_post.ECONOMY: {"2": written}})

	def test_the_size_chosen_here_is_the_one_the_window_opens_with(self):
		self.assertEqual(api.save_label_size("A7")["label_size"], "A7")
		with self.assertRaises(frappe.ValidationError):
			api.save_label_size("A3")

	def test_an_erp_without_the_app_shows_no_card(self):
		with (
			swiss_post.use_swiss_post(None),
			patch.object(frappe, "get_installed_apps", return_value=["frappe", "erpnext", "commera"]),
		):
			self.assertIsNone(api.get_card())

	def test_swiss_post_is_not_among_the_other_carriers(self):
		listed = [entry["settings_doctype"] for entry in get_shipping_registry()]
		self.assertNotIn(swiss_post.SETTINGS_DOCTYPE, listed)
