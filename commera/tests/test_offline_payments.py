# //// Neoffice — added file (no upstream equivalent). Paying without a gateway, and the terms the buyer accepts.
"""Offline settlements (transfer before shipping, on account) and the terms of sale of the checkout."""

from unittest.mock import patch  # //// Neoffice

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note, make_sales_invoice
from frappe.custom.doctype.custom_field.custom_field import create_custom_field  # //// Neoffice
from frappe.model.base_document import get_controller
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate
from frappe.utils.data import cint, flt
from frappe.utils.nestedset import get_root_of

from commera import refunds  # //// Neoffice
from commera.api.admin.customers import get_customer
from commera.api.admin.fulfilment import record_payment
from commera.api.admin.orders import cancel_order, get_order, get_orders
from commera.api.admin.payments import save_payment_integration
from commera.api.admin.refunds import get_sales_order_refund_status
from commera.checkout.gateways import get_checkout_payment_methods  # //// Neoffice — moved by upstream
from commera.checkout.payments import open_checkout, resolve_checkout_payment
from commera.commera_b2b import offline, terms
from commera.commera_b2b.customizations import SALES_ORDER_FIELD  # //// Neoffice
from commera.commera_payment_gateways.connectors import get_connector_class, get_connector_doctypes
from commera.discounts.codes import add_code
from commera.discounts.usage import add_usage
from commera.emails.notifications import get_order_attachments
from commera.orders.lifecycle import pick_stage  # //// Neoffice
from commera.orders.refunds import cancel_shopper_order, get_refund_status, read_order_invoice_names
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import account
from commera.tests import ignore_erp_rule_options, shop_discounts
from commera.tests import test_payment_hooks as hooks
from commera.tests.hidden_gateways import register_hidden_gateways  # //// Neoffice
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_discount_codes import as_role  # //// Neoffice
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_order_refunds import refund_part  # //// Neoffice
from commera.tests.test_swiss_payments import ensure_bank_account

TRANSFER = "Transfer Before Shipping"
ACCOUNT = "On Account"
TERMS = "ZZ Checkout Terms"
PAYMENT_TERMS = "ZZ 30 Days"
METHODS = {"Transfer Before Shipping Payment Settings": TRANSFER, "On Account Payment Settings": ACCOUNT}

STAFF = "zz-shop-staff@example.com"


class TestOfflineMethodRegistry(IntegrationTestCase):
	def test_both_offline_methods_are_connectors_for_any_currency(self):
		for settings_doctype, label in METHODS.items():
			with self.subTest(label=label):
				self.assertIn(settings_doctype, get_connector_doctypes())
				self.assertEqual(get_connector_class(settings_doctype).label, label)
				self.assertIsNone(frappe.get_single(settings_doctype).supported_currencies())


def make_staff() -> str:
	"""Whoever records the money of the shop: its admin, with the accounts and sales rights."""
	if not frappe.db.exists("User", STAFF):
		user = frappe.get_doc(
			{"doctype": "User", "email": STAFF, "first_name": "ZZ Shop Staff", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		user.add_roles("Commera Admin", "Accounts User", "Sales User")
	return STAFF


class OfflineCase(IntegrationTestCase):
	"""A signed-in buyer with a cart, and both offline methods switched on."""

	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	def setUp(self):
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		self.addCleanup(
			hooks.set_sale_price_list, frappe.db.get_single_value("Commera Settings", "sale_price_list")
		)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		ensure_bank_account()
		# The mode a site chose for its QR bill holds the account of its own company, not of the one these tests sell for.
		frappe.db.set_single_value("Transfer Before Shipping Payment Settings", "mode_of_payment", None)
		# Nor are the terms of its shop asked for here: they have their own tests.
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		frappe.db.set_single_value("Commera Settings", "custom_checkout_terms", None)
		# Frappe 15 rolls back after the class, not after each test: nothing is inherited from the last one.
		for settings_doctype in METHODS:
			self.set_method(settings_doctype, only_customer_group="", payment_terms_template="")
		for slug in ("transfer_before_shipping", "on_account"):
			save_payment_integration(slug, 1, {})

		self.item_code = self.create_item()
		self.customer = self.create_customer()
		# //// Neoffice — several shops: paying on account is for approved business accounts (audience.py).
		if frappe.get_meta("Customer").has_field("commera_b2b_status"):
			frappe.db.set_value("Customer", self.customer, "commera_b2b_status", "Approved")
		self.contact_email = self.create_contact(self.customer)
		self.quotation = self.create_cart_quotation()
		ignore_erp_rule_options(self)
		self.give_the_cart_an_address()
		self.shopper = self.create_shopper_user(self.contact_email)

	def give_the_cart_an_address(self):
		"""Its buyer's own, in the shop's country: no delivery is ordered without one (checkout/addresses.py)."""
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": self.customer,
				"address_type": "Billing",
				"address_line1": "1 Test Street",
				"city": "Test",
				"country": frappe.get_cached_value("Company", self.quotation.company, "country"),
				"links": [{"link_doctype": "Customer", "link_name": self.customer}],
			}
		).insert(ignore_permissions=True)
		self.quotation.db_set({"customer_address": address.name, "shipping_address_name": address.name})

	def set_method(self, settings_doctype: str, **values):
		settings = frappe.get_single(settings_doctype)
		settings.update(values)
		settings.save(ignore_permissions=True)

	def offered(self, quotation=None) -> list[str]:
		return get_checkout_payment_methods(quotation or self.quotation, strict=True)

	def check_out(self, method: str = TRANSFER):
		"""The buyer's own two requests: start the checkout, then confirm it on the confirmation page."""
		frappe.set_user(self.shopper)
		open_checkout(frappe.get_doc("Quotation", self.quotation.name), method)
		result = resolve_checkout_payment(self.quotation.name, method)
		frappe.set_user("Administrator")
		orders = self.submitted_sales_orders(self.quotation.name)
		self.assertEqual(len(orders), 1)
		return result, frappe.get_doc("Sales Order", orders[0])


# //// Neoffice — the shop's admin turns on the two modes that hold no secret, and only those.
class TestOfflineSettingsRights(OfflineCase):
	def make_admin_only(self) -> str:
		email = "zz-shop-admin-only@example.com"
		if not frappe.db.exists("User", email):
			user = frappe.get_doc(
				{"doctype": "User", "email": email, "first_name": "ZZ Admin Only", "send_welcome_email": 0}
			).insert(ignore_permissions=True)
			user.add_roles("Commera Admin")
		return email

	def test_the_shop_admin_turns_the_two_offline_modes_on_and_off(self):
		frappe.set_user(self.make_admin_only())

		for slug, settings_doctype in (
			("transfer_before_shipping", "Transfer Before Shipping Payment Settings"),
			("on_account", "On Account Payment Settings"),
		):
			with self.subTest(slug=slug):
				save_payment_integration(slug, 0, {})
				self.assertFalse(frappe.db.get_single_value(settings_doctype, "enabled"))
				save_payment_integration(slug, 1, {})
				self.assertTrue(frappe.db.get_single_value(settings_doctype, "enabled"))

	def test_the_shop_admin_still_cannot_write_a_gateway_with_credentials(self):
		# //// Neoffice — upstream's test of a gateway the shop hides
		register_hidden_gateways(self.addCleanup)
		frappe.set_user(self.make_admin_only())

		with self.assertRaises(frappe.PermissionError):
			save_payment_integration("razorpay", 0, {})

	def test_a_sales_user_cannot_turn_an_offline_mode_off(self):
		frappe.set_user(make_staff_without_admin())

		with self.assertRaises(frappe.PermissionError):
			save_payment_integration("on_account", 0, {})
		frappe.set_user("Administrator")
		self.assertTrue(frappe.db.get_single_value("On Account Payment Settings", "enabled"))


def make_staff_without_admin() -> str:
	email = "zz-shop-sales-only@example.com"
	if not frappe.db.exists("User", email):
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "ZZ Sales Only", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		user.add_roles("Sales User")
	return email


class TestOfflineAudience(OfflineCase):
	def test_an_enabled_method_is_offered_to_a_signed_in_buyer(self):
		methods = self.offered()
		self.assertIn(TRANSFER, methods)
		self.assertIn(ACCOUNT, methods)

	def test_on_account_is_never_offered_to_a_guest(self):
		self.quotation.custom_guest_cart_key = "zz-guest"
		methods = self.offered()
		self.assertIn(TRANSFER, methods)
		self.assertNotIn(ACCOUNT, methods)

	def test_a_method_for_a_group_reaches_its_sub_groups_and_nobody_else(self):
		parent = make_customer_group("ZZ Resellers", is_group=1)
		child = make_customer_group("ZZ Gold Resellers", parent=parent)
		other = make_customer_group("ZZ Retail")
		self.set_method("On Account Payment Settings", only_customer_group=parent)

		frappe.db.set_value("Customer", self.customer, "customer_group", child)
		self.assertIn(ACCOUNT, self.offered())
		frappe.db.set_value("Customer", self.customer, "customer_group", other)
		self.assertNotIn(ACCOUNT, self.offered())
		self.assertIn(TRANSFER, self.offered())

	def test_a_group_method_is_hidden_from_a_guest_of_that_group(self):
		group = make_customer_group("ZZ Retail")
		frappe.db.set_value("Customer", self.customer, "customer_group", group)
		self.set_method("Transfer Before Shipping Payment Settings", only_customer_group=group)
		self.quotation.custom_guest_cart_key = "zz-guest"

		self.assertNotIn(TRANSFER, self.offered())


class TestOfflineOrders(OfflineCase):
	# What upstream asks of a cash order, asked of ours too: its confirmation can be posted without the checkout page.
	def confirm_after_the_checkout(self, message: str):
		frappe.set_user(self.shopper)
		# A refused code is taken off in a commit of its own; a test must not commit its fixtures.
		with patch.object(frappe.db, "commit"), self.assertRaisesRegex(frappe.ValidationError, message):
			resolve_checkout_payment(self.quotation.name, TRANSFER)
		frappe.set_user("Administrator")
		self.assertFalse(self.submitted_sales_orders(self.quotation.name))

	def open_the_checkout(self):
		with self.set_user(self.shopper):
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), TRANSFER)

	def test_no_order_is_placed_without_an_address_of_its_buyer(self):
		self.open_the_checkout()
		address = self.quotation.customer_address

		frappe.db.set_value("Address", address, "disabled", 1)
		self.confirm_after_the_checkout("Enter your address first")

		frappe.db.set_value("Address", address, "disabled", 0)
		self.quotation.db_set({"customer_address": None, "shipping_address_name": None})
		self.confirm_after_the_checkout("Enter your address first")

	def test_a_code_used_up_since_the_checkout_is_taken_off_and_said(self):
		shop_discounts.switch_off_automatic()
		discount = shop_discounts.create(
			{
				"title": f"ZZ Last Use {frappe.generate_hash(length=6)}",
				"discount_type": "Amount Off Order",
				"applies_to": "All Products",
				"value_type": "Fixed Amount",
				"value": 10,
				"currency": self.quotation.currency,
				"usage_limit": 1,
			}
		)
		code = add_code(discount, f"zz{frappe.generate_hash(length=8)}")
		self.quotation.reload()
		self.quotation.custom_discount_codes = code
		self.quotation.save(ignore_permissions=True)
		self.open_the_checkout()

		add_usage({discount: 10}, {code}, 0)

		self.confirm_after_the_checkout("We removed the code")

	def test_a_transfer_order_waits_on_hold_with_a_payment_request_and_no_invoice(self):
		result, order = self.check_out(TRANSFER)

		self.assertEqual(result["status"], "Paid")
		self.assertEqual(order.status, "On Hold")
		self.assertEqual(order.custom_ecommerce_payment_mode, TRANSFER)
		self.assertFalse(frappe.db.exists("Sales Invoice Item", {"sales_order": order.name}))
		request = payment_request_of(order.name)
		self.assertEqual((request.docstatus, request.company), (1, order.company))
		self.assertEqual(flt(request.grand_total), flt(order.rounded_total or order.grand_total))

	def give_up_on(self, method: str):
		_result, order = self.check_out(method)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		cancellation = get_sales_order_refund_status(order.name)["cancellation"]
		self.assertEqual((cancellation["gateway_refund"], cancellation["manual_refund"]), (0, 0))

		cancel_order(order.name, expected_version=cancellation["version"])

		frappe.set_user("Administrator")
		return frappe.db.get_value("Sales Order", order.name, ["name", "docstatus", "status"], as_dict=True)

	def test_a_transfer_that_came_meanwhile_stops_the_team_from_cancelling(self):
		_result, order = self.check_out(TRANSFER)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		read = get_sales_order_refund_status(order.name)["cancellation"]
		record_payment(order.name, flt(order.rounded_total or order.grand_total), "Bank transfer")

		with self.assertRaisesRegex(frappe.ValidationError, "refund has changed"):
			cancel_order(order.name, expected_version=read["version"])
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "docstatus"), 1)

	def test_the_team_gives_up_on_a_transfer_that_never_came(self):
		self.assertEqual(self.give_up_on(TRANSFER).docstatus, 2)

	def test_the_team_gives_up_on_an_account_order_nobody_paid(self):
		"""Its invoice stands: a credit note takes it back whole, nothing is paid out, and the order is closed."""
		order = self.give_up_on(ACCOUNT)
		self.assertEqual((order.docstatus, order.status), (1, "Closed"))
		invoices = frappe.get_all(
			"Sales Invoice",
			{"name": ["in", read_order_invoice_names(order.name)]},
			["is_return", "grand_total", "outstanding_amount"],
		)
		self.assertEqual(sorted(cint(row.is_return) for row in invoices), [0, 1])
		self.assertEqual(flt(sum(flt(row.grand_total) for row in invoices), 2), 0)
		self.assertEqual([flt(row.outstanding_amount) for row in invoices], [0, 0])
		paid_out = {
			"payment_type": "Pay",
			"party": frappe.db.get_value("Sales Order", order.name, "customer"),
		}
		self.assertFalse(frappe.db.exists("Payment Entry", paid_out))

	def test_an_account_order_takes_the_method_s_payment_terms_and_ships_normally(self):
		self.set_method("On Account Payment Settings", payment_terms_template=make_payment_terms())

		_result, order = self.check_out(ACCOUNT)

		self.assertNotEqual(order.status, "On Hold")
		self.assertEqual(order.payment_terms_template, PAYMENT_TERMS)
		self.assertEqual(
			getdate(order.payment_schedule[0].due_date), getdate(add_days(order.transaction_date, 30))
		)
		self.assertIsNone(payment_request_of(order.name))

	def test_the_terms_of_the_customer_hold_where_the_method_has_none(self):
		"""ERPNext filled the schedule of a transfer order again from its cart, due the same day: the 2 % the customer had
		for ten days were lost, with « Automatically Fetch Payment Terms from Order/Quotation » on."""
		frappe.db.set_value("Customer", self.customer, "payment_terms", make_payment_terms())
		self.set_until_the_end(
			"Payment Terms Template Detail",
			frappe.db.get_value("Payment Terms Template Detail", {"parent": PAYMENT_TERMS}),
			{"discount_type": "Percentage", "discount": 2, "discount_validity": 10},
		)
		frappe.clear_document_cache("Payment Terms Template", PAYMENT_TERMS)
		self.fetch_the_terms_of_the_order()

		_result, order = self.check_out(TRANSFER)

		self.assertEqual(order.payment_terms_template, PAYMENT_TERMS)
		(term,) = order.payment_schedule
		days = [add_days(order.transaction_date, days) for days in (30, 10)]
		self.assertEqual([term.due_date, term.discount_date], [getdate(day) for day in days])

	def set_until_the_end(self, doctype: str, name: str, values: dict):
		before = frappe.db.get_value(doctype, name, list(values), as_dict=True)
		self.addCleanup(frappe.db.set_value, doctype, name, before)
		frappe.db.set_value(doctype, name, values)

	def fetch_the_terms_of_the_order(self):
		self.set_until_the_end(
			"Accounts Settings", "Accounts Settings", {"automatically_fetch_payment_terms": 1}
		)

	def test_a_transfer_that_arrives_days_later_is_written_down(self):
		"""The same setting copied the day of an order without terms to its invoice: « Due Date cannot be before Posting
		Date », and the merchant could not write the money down."""
		self.set_until_the_end("Company", self.quotation.company, {"payment_terms": None})
		self.fetch_the_terms_of_the_order()
		_result, order = self.check_out(TRANSFER)
		(term,) = order.payment_schedule
		self.assertFalse(order.payment_terms_template)
		order.db_set("transaction_date", add_days(order.transaction_date, -3))
		term.db_set("due_date", add_days(term.due_date, -3))
		frappe.set_user(make_staff())

		record_payment(order.name, flt(order.rounded_total or order.grand_total), "Bank transfer")

		frappe.set_user("Administrator")
		(name,) = invoices_of(order.name)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", name, ["due_date", "outstanding_amount"]), (getdate(), 0)
		)

	def test_only_the_last_day_of_an_order_in_parts_moves(self):
		"""ERPNext refuses two parts due the same day, and looks at the last day alone."""
		_result, order = self.check_out(TRANSFER)
		parts = [*order.payment_schedule, frappe.copy_doc(order.payment_schedule[0])]
		parts[1].db_insert()
		today = getdate()

		def moved(*days: int) -> list:
			invoice = frappe.new_doc("Sales Invoice", posting_date=today)
			for part, day in zip(parts, days, strict=True):
				part.db_set("due_date", add_days(today, day))
				invoice.append("payment_schedule", {"due_date": part.due_date})
			offline.move_passed_days(invoice, [order.name])
			return [(getdate(part.due_date) - today).days for part in invoice.payment_schedule]

		self.assertEqual(moved(-4, -2), [-4, 0])
		self.assertEqual(moved(-4, 25), [-4, 25])

	def test_a_transfer_order_due_in_two_parts_still_asks_for_its_whole(self):
		"""The goods leave when all the money is there: the bill and the page never ask for the first half alone."""
		terms = make_payment_terms("ZZ Two Halves", {0: 50, 30: 50})
		frappe.db.set_value("Customer", self.customer, "payment_terms", terms)
		self.fetch_the_terms_of_the_order()

		_result, order = self.check_out(TRANSFER)

		total = flt(order.rounded_total or order.grand_total)
		self.assertEqual([part.payment_amount for part in order.payment_schedule], [total / 2] * 2)
		self.assertEqual(payment_request_of(order.name).grand_total, total)
		frappe.set_user(self.shopper)
		payment = build_order_detail_view(order.name)["payment_summary"]
		self.assertEqual((payment["left_to_pay"], payment["early_discount"]), (total, None))

	def test_the_terms_of_the_method_win_over_those_of_the_customer(self):
		theirs = make_payment_terms("ZZ Two Halves", {0: 50, 30: 50})
		frappe.db.set_value("Customer", self.customer, "payment_terms", theirs)
		transfer = "Transfer Before Shipping Payment Settings"
		self.set_method(transfer, payment_terms_template=make_payment_terms())
		self.fetch_the_terms_of_the_order()  # it is put back at the end
		for setting in (0, 1):
			with self.subTest(automatically_fetch_payment_terms=setting):
				order = frappe.new_doc("Sales Order", customer=self.customer, company=self.quotation.company)
				order.update({"transaction_date": getdate(), "grand_total": 300, "base_grand_total": 300})
				frappe.db.set_single_value("Accounts Settings", "automatically_fetch_payment_terms", setting)
				offline.set_order_payment_terms(order, TRANSFER, self.quotation)
				self.assertEqual(order.payment_terms_template, PAYMENT_TERMS)
				self.assertEqual(len(order.payment_schedule), 1)

	def test_an_invoice_on_account_that_is_late_stays_late(self):
		self.set_until_the_end("Company", self.quotation.company, {"payment_terms": None})
		self.fetch_the_terms_of_the_order()
		_result, order = self.check_out(ACCOUNT)
		(name,) = invoices_of(order.name)
		past = add_days(getdate(), -5)
		frappe.db.set_value("Sales Invoice", name, {"posting_date": past, "due_date": past})
		frappe.db.set_value("Payment Schedule", {"parent": name}, "due_date", past)
		frappe.set_user(make_staff())

		record_payment(order.name, 5, "Bank transfer")

		frappe.set_user("Administrator")
		self.assertEqual(invoices_of(order.name), [name])
		self.assertEqual(frappe.db.get_value("Sales Invoice", name, "due_date"), getdate(past))
		self.assertEqual(frappe.db.get_value("Payment Schedule", {"parent": name}, "due_date"), getdate(past))

	# On account the invoice is born with the order, and the money comes later.
	def test_an_account_order_is_invoiced_when_it_is_placed_on_its_terms(self):
		self.set_method("On Account Payment Settings", payment_terms_template=make_payment_terms())

		_result, order = self.check_out(ACCOUNT)

		[name] = invoices_of(order.name)
		invoice = frappe.get_doc("Sales Invoice", name)
		self.assertEqual(flt(invoice.outstanding_amount), flt(invoice.rounded_total or invoice.grand_total))
		self.assertEqual(invoice.payment_terms_template, PAYMENT_TERMS)
		self.assertEqual(getdate(invoice.due_date), getdate(add_days(invoice.posting_date, 30)))
		receipts = {"reference_name": ("in", [order.name, name]), "docstatus": 1}
		self.assertFalse(frappe.db.exists("Payment Entry Reference", receipts))

	def test_the_request_of_a_transfer_order_follows_its_payment_as_in_erpnext(self):
		_result, order = self.check_out(TRANSFER)
		request = payment_request_of(order.name).name
		frappe.set_user(make_staff())
		total = flt(order.rounded_total or order.grand_total)
		entry = record_payment(order.name, total, "Bank transfer")["payment_entry"]
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Payment Request", request, "status"), "Paid")

		frappe.get_doc("Payment Entry", entry).cancel()

		self.assertNotEqual(frappe.db.get_value("Payment Request", request, "status"), "Paid")

	def said_by_erpnext(self, order) -> str:
		return frappe.db.get_value("Sales Order", order.name, "status")

	def test_a_transfer_order_paid_on_its_invoice_is_one_to_prepare(self):
		_result, order = self.check_out(TRANSFER)
		frappe.set_user(make_staff())
		record_payment(order.name, flt(order.rounded_total or order.grand_total), "Bank transfer")
		frappe.set_user("Administrator")

		self.assertEqual(self.said_by_erpnext(order), "To Deliver")
		self.assertEqual(pick_stage(frappe.get_doc("Sales Order", order.name), frappe._dict()), "to_fulfil")

	def pay_the_rest_on_the_invoice(self, order) -> str:
		"""Booked at the desk. The invoice it pays."""
		invoice = frappe.db.get_value("Sales Invoice Item", {"sales_order": order.name}, "parent")
		payment = get_payment_entry("Sales Invoice", invoice)
		payment.reference_no = f"ZZ-BANK-{frappe.generate_hash(length=8)}"
		payment.reference_date = getdate()
		payment.insert()
		payment.submit()
		return invoice

	def test_a_transfer_order_paid_in_two_parts_waits_for_the_second(self):
		_result, order = self.check_out(TRANSFER)
		total = flt(order.rounded_total or order.grand_total)
		frappe.set_user(make_staff())
		record_payment(order.name, total - 5, "Bank transfer")
		self.assertEqual(self.said_by_erpnext(order), "On Hold")

		self.pay_the_rest_on_the_invoice(order)
		frappe.set_user("Administrator")

		self.assertEqual(self.said_by_erpnext(order), "To Deliver")

	def test_a_transfer_order_is_held_again_when_its_payment_is_cancelled(self):
		_result, order = self.check_out(TRANSFER)
		total = flt(order.rounded_total or order.grand_total)
		frappe.set_user(make_staff())
		entry = record_payment(order.name, total, "Bank transfer")
		self.assertEqual(self.said_by_erpnext(order), "To Deliver")

		frappe.get_doc("Payment Entry", entry["payment_entry"]).cancel()
		self.assertEqual(self.said_by_erpnext(order), "On Hold")

		# A part of it comes in: the rest is still owed.
		record_payment(order.name, total - 5, "Bank transfer")
		frappe.set_user("Administrator")
		self.assertEqual(self.said_by_erpnext(order), "On Hold")

	def test_a_transfer_order_is_held_again_when_one_of_its_two_payments_is_cancelled(self):
		_result, order = self.check_out(TRANSFER)
		frappe.set_user(make_staff())
		first = record_payment(order.name, flt(order.rounded_total or order.grand_total) - 5, "Bank transfer")
		self.pay_the_rest_on_the_invoice(order)
		self.assertEqual(self.said_by_erpnext(order), "To Deliver")

		frappe.get_doc("Payment Entry", first["payment_entry"]).cancel()

		frappe.set_user("Administrator")
		self.assertEqual(self.said_by_erpnext(order), "On Hold")

	def test_a_transfer_order_is_held_again_when_its_invoice_then_its_payment_are_cancelled(self):
		_result, order = self.check_out(TRANSFER)
		frappe.set_user(make_staff())
		entry = record_payment(order.name, flt(order.rounded_total or order.grand_total), "Bank transfer")
		invoice = frappe.db.get_value("Sales Invoice Item", {"sales_order": order.name}, "parent")

		frappe.set_user("Administrator")

		with as_role("head_accountant"):  # cancelling a booked invoice is the head accountant's
			frappe.get_doc("Sales Invoice", invoice).cancel()
			frappe.get_doc("Payment Entry", entry["payment_entry"]).cancel()

		self.assertEqual(self.said_by_erpnext(order), "On Hold")

	# ERPNext 16 mails every request it submits, its PDF drawn while the buyer waits; 15 only with a gateway.
	def test_erpnext_sends_no_mail_of_its_own_for_a_transfer_order(self):
		request_class = get_controller("Payment Request")
		submit = request_class.submit
		muted = []

		def submit_and_note(request):
			muted.append(bool(request.flags.mute_email))
			return submit(request)

		with (
			patch.object(request_class, "submit", submit_and_note),
			patch.object(request_class, "send_email") as send_email,
		):
			self.check_out(TRANSFER)

		self.assertEqual(muted, [True])
		send_email.assert_not_called()

	# The buyer of a transfer order gets the order itself, which carries its QR bill.
	def test_the_confirmation_of_a_transfer_order_carries_the_order_to_pay(self):
		_result, order = self.check_out(TRANSFER)

		[attachment] = get_order_attachments("order_confirmation", order)

		self.assertEqual((attachment["doctype"], attachment["name"]), ("Sales Order", order.name))
		erp_format = frappe.get_meta("Sales Order").default_print_format or "Standard"
		self.assertEqual(attachment["print_format"], erp_format)

	def test_the_order_page_offers_the_owner_of_a_transfer_order_the_order_to_pay(self):
		_result, order = self.check_out(TRANSFER)

		frappe.set_user(self.shopper)
		url = build_order_detail_view(order.name)["order_to_pay_url"]

		self.assertIn("doctype=Sales+Order", url)
		self.assertTrue(
			frappe.has_permission("Sales Order", "read", order.name) or order.owner == self.shopper
		)

		frappe.set_user("Administrator")
		record_payment(order.name, flt(order.rounded_total or order.grand_total), "Bank transfer")
		frappe.set_user(self.shopper)
		self.assertIsNone(build_order_detail_view(order.name)["order_to_pay_url"])

	def how_to_pay(self, order) -> str | None:
		frappe.set_user(self.shopper)
		return account.get_order(order.name)["payment_instructions"]

	def test_an_order_with_nothing_left_to_pay_no_longer_says_how_to_pay(self):
		_result, order = self.check_out(TRANSFER)
		total = flt(order.rounded_total or order.grand_total)
		self.assertTrue(self.how_to_pay(order))

		frappe.set_user(make_staff())
		record_payment(order.name, total - 5, "Wire Transfer")
		self.assertTrue(self.how_to_pay(order), "a part is still due")
		frappe.set_user(make_staff())
		record_payment(order.name, 5, "Wire Transfer")
		self.assertIsNone(self.how_to_pay(order), "paid in full")

		cancel_shopper_order(order.name)
		self.assertIsNone(self.how_to_pay(order), "cancelled")
		frappe.set_user(make_staff())
		create_refund_payment_entry(order.name)
		self.assertIsNone(self.how_to_pay(order), "sent back")

	def test_an_account_order_says_how_to_pay_until_it_is_cancelled(self):
		_result, order = self.check_out(ACCOUNT)
		self.assertTrue(self.how_to_pay(order))

		cancel_shopper_order(order.name)

		self.assertIsNone(self.how_to_pay(order))

	def test_a_part_sent_back_does_not_hide_how_to_pay_the_rest(self):
		_result, order = self.check_out(ACCOUNT)
		frappe.set_user(make_staff())
		record_payment(order.name, 20, "Wire Transfer")
		refund_part(order, 5)

		self.assertEqual(account.get_order(order.name)["payment_state"], "partially_refunded")
		self.assertTrue(self.how_to_pay(order), "most of the order is still owed")

	def test_a_confirmation_the_buyer_never_started_places_nothing(self):
		frappe.set_user(self.shopper)
		with self.assertRaises(frappe.ValidationError):
			resolve_checkout_payment(self.quotation.name, ACCOUNT)
		self.assertEqual(self.submitted_sales_orders(self.quotation.name), [])

	def test_a_second_confirmation_finds_the_first_order(self):
		self.check_out(TRANSFER)
		frappe.set_user(self.shopper)
		again = resolve_checkout_payment(self.quotation.name, TRANSFER)

		self.assertEqual(again["status"], "Paid")
		self.assertEqual(len(self.submitted_sales_orders(self.quotation.name)), 1)

	def test_the_sdk_completes_the_method_the_buyer_chose(self):
		from commera.sdk.checkout import get_payment_mode

		frappe.set_user(self.shopper)
		open_checkout(frappe.get_doc("Quotation", self.quotation.name), ACCOUNT)

		self.assertEqual(get_payment_mode(self.quotation.name), ACCOUNT)


# //// Neoffice — what a screen test of the shop's money found (16.12.2026).
class TestOfflineOrderPapers(OfflineCase):
	def request_of(self, order) -> str:
		return frappe.db.get_value("Payment Request", {"reference_name": order.name}, "name")

	@classmethod
	def setUpClass(cls):
		# Before the transaction of the tests starts: a column commits. The site of a shop that draws QR bills has it.
		if not frappe.get_meta("Mode of Payment").has_field("is_swiss_iban"):
			create_custom_field(
				"Mode of Payment",
				{"fieldname": "is_swiss_iban", "label": "Swiss IBAN", "fieldtype": "Check", "default": "0"},
			)
		super().setUpClass()

	def make_mode(self, name: str) -> str:
		if not frappe.db.exists("Mode of Payment", name):
			frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": name, "type": "Bank"}).insert(
				ignore_permissions=True
			)
		return name

	def make_swiss_mode(self, name: str, enabled: int = 1, with_account: bool = True) -> str:
		"""A mode of payment on a regular Swiss IBAN, taken out of the site again at the end of the test."""
		mode = frappe.get_doc(
			{
				"doctype": "Mode of Payment",
				"mode_of_payment": name,
				"type": "Bank",
				"enabled": enabled,
				"is_swiss_iban": 1,
			}
		)
		if with_account:
			mode.append("accounts", {"company": hooks.COMPANY, "default_account": hooks.DEFAULT_CASH_ACCOUNT})
		mode.insert(ignore_permissions=True)
		# Neoffice's theme reads the box from the bank account of the mode, and this one has none.
		frappe.db.set_value("Mode of Payment", name, "is_swiss_iban", 1)
		self.addCleanup(self.drop_swiss_mode, name)
		return name

	def drop_swiss_mode(self, name: str):
		settings = "Transfer Before Shipping Payment Settings"
		if frappe.db.get_single_value(settings, "mode_of_payment") == name:
			frappe.db.set_single_value(settings, "mode_of_payment", "")
		frappe.delete_doc("Mode of Payment", name, force=True, ignore_permissions=True)

	def choose_qr_mode(self, mode: str):
		self.set_method("Transfer Before Shipping Payment Settings", mode_of_payment=mode)

	def test_the_request_names_the_mode_its_qr_bill_is_drawn_with(self):
		mode = self.make_swiss_mode("ZZ Swiss Chosen")
		self.choose_qr_mode(mode)

		_result, order = self.check_out(TRANSFER)

		self.assertEqual(
			frappe.db.get_value("Payment Request", self.request_of(order), "mode_of_payment"), mode
		)

	def test_the_only_swiss_mode_is_taken_when_none_is_chosen(self):
		mode = self.make_mode("ZZ Swiss Transfer")
		with patch.object(offline, "get_qr_modes", return_value=[mode]):
			_result, order = self.check_out(TRANSFER)

		self.assertEqual(
			frappe.db.get_value("Payment Request", self.request_of(order), "mode_of_payment"), mode
		)

	# //// Neoffice — a QR bill asks for the money on the account of a mode that is switched on, of this company.
	def test_only_an_enabled_mode_with_an_account_of_the_company_draws_the_bill(self):
		mine = self.make_swiss_mode("ZZ Swiss Mine")
		off = self.make_swiss_mode("ZZ Swiss Off", enabled=0)
		elsewhere = self.make_swiss_mode("ZZ Swiss Elsewhere", with_account=False)

		modes = offline.get_qr_modes(hooks.COMPANY)

		self.assertIn(mine, modes)
		self.assertNotIn(off, modes)
		self.assertNotIn(elsewhere, modes)

	def test_the_settings_refuse_a_mode_that_cannot_draw_the_bill(self):
		off = self.make_swiss_mode("ZZ Swiss Off", enabled=0)
		elsewhere = self.make_swiss_mode("ZZ Swiss Elsewhere", with_account=False)
		for mode in (off, elsewhere):
			with self.subTest(mode=mode), self.assertRaisesRegex(frappe.ValidationError, "cannot draw"):
				self.set_method("Transfer Before Shipping Payment Settings", mode_of_payment=mode)

	def test_an_order_is_still_taken_when_the_chosen_mode_was_switched_off_since(self):
		mode = self.make_swiss_mode("ZZ Swiss Mine")
		self.choose_qr_mode(mode)
		frappe.db.set_value("Mode of Payment", mode, "enabled", 0)

		with patch("frappe.log_error") as log:
			_result, order = self.check_out(TRANSFER)

		self.assertFalse(frappe.db.get_value("Payment Request", self.request_of(order), "mode_of_payment"))
		# Said once per order in the Error Log: the merchant learns why the bills are gone. Frappe 16's own PDF engine
		# logs through the same patch (with `title=` as a keyword): only the shop's own message counts.
		titles = [call.args[0] if call.args else call.kwargs.get("title") for call in log.call_args_list]
		self.assertEqual(titles.count("Transfer order without a QR bill"), 1, msg=repr(log.call_args_list))

	def test_several_swiss_modes_ask_which_one_the_bill_is_drawn_with(self):
		with patch.object(offline, "get_qr_modes", return_value=["ZZ A", "ZZ B"]):
			with self.assertRaisesRegex(frappe.ValidationError, "QR bill"):
				self.set_method("Transfer Before Shipping Payment Settings", mode_of_payment="")

	def test_a_cancelled_order_asks_for_no_more_money(self):
		_result, order = self.check_out(TRANSFER)
		request = self.request_of(order)
		frappe.set_user(self.shopper)
		cancel_shopper_order(order.name)
		frappe.set_user("Administrator")

		self.assertEqual(frappe.db.get_value("Payment Request", request, "status"), "Cancelled")

	def test_a_transfer_order_paid_before_its_invoice_is_still_cancelled(self):
		_result, order = self.check_out(TRANSFER)
		frappe.set_user(make_staff())
		payment = get_payment_entry("Sales Order", order.name)
		payment.reference_no = f"ZZ-BANK-{frappe.generate_hash(length=8)}"
		payment.reference_date = getdate()
		payment.insert()
		payment.submit()
		frappe.set_user(self.shopper)
		cancel_shopper_order(order.name)
		frappe.set_user("Administrator")

		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "docstatus"), 2)
		# No provider holds this money: the cancel does not pay it out, nobody has sent it back yet.
		filters = {"payment_type": "Pay", "docstatus": 1, "reference_no": payment.reference_no}
		self.assertFalse(frappe.db.exists("Payment Entry", filters))
		# ERPNext detaches the money first, which puts the request back to « Requested »: no order, no request.
		self.assertEqual(self.request_status(order), "Cancelled")
		# It stays the order's, for the merchant to give back once the transfer back is made.
		status = get_refund_status(order.name)
		self.assertTrue(status["can_refund"])
		self.assertAlmostEqual(status["refundable_amount"], payment.paid_amount)
		frappe.set_user(make_staff())
		create_refund_payment_entry(order.name)
		frappe.set_user("Administrator")
		self.assertTrue(frappe.db.exists("Payment Entry", filters))
		self.assertFalse(get_refund_status(order.name)["can_refund"])

	def request_status(self, order) -> str:
		return frappe.db.get_value("Payment Request", self.request_of(order), "status")

	def pay_part_of(self, order):
		frappe.set_user(make_staff())
		payment = get_payment_entry("Sales Order", order.name)
		part = flt(order.rounded_total or order.grand_total) - 5  # as a bank that kept its fee
		payment.paid_amount = payment.received_amount = part
		payment.references[0].allocated_amount = part
		payment.reference_no = f"ZZ-BANK-{frappe.generate_hash(length=8)}"
		payment.reference_date = getdate()
		payment.insert()
		payment.submit()

	def test_a_transfer_order_paid_in_part_is_still_cancelled(self):
		_result, order = self.check_out(TRANSFER)
		self.pay_part_of(order)
		frappe.set_user(self.shopper)
		cancel_shopper_order(order.name)
		frappe.set_user("Administrator")

		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "docstatus"), 2)
		self.assertEqual(self.request_status(order), "Cancelled")

	def test_an_invoiced_transfer_order_paid_in_part_is_still_cancelled(self):
		_result, order = self.check_out(TRANSFER)
		frappe.set_user(make_staff())
		record_payment(order.name, flt(order.rounded_total or order.grand_total) - 5, "Wire Transfer")
		frappe.set_user(self.shopper)
		cancel_shopper_order(order.name)
		frappe.set_user("Administrator")

		self.assertEqual(self.request_status(order), "Cancelled")

	def money_paid_out(self, order) -> list[str]:
		filters = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: order.name}
		return frappe.get_all("Payment Entry", filters, pluck="name")

	def test_cancelling_a_paid_transfer_order_credits_it_and_sends_nothing_back_by_itself(self):
		_result, order = self.check_out(TRANSFER)
		total = flt(order.rounded_total or order.grand_total)
		frappe.set_user(make_staff())
		record_payment(order.name, total, "Wire Transfer")
		invoices = refunds.get_invoices(order.name)
		frappe.set_user(self.shopper)
		with patch("commera.orders.refunds.fire_order_refunded") as fired:
			cancel_shopper_order(order.name)
		frappe.set_user("Administrator")

		# The books are right: the invoice is credited, and no money has left the bank that did not leave it.
		notes = frappe.get_all(
			"Sales Invoice",
			{"is_return": 1, "docstatus": 1, "return_against": ["in", invoices]},
			["name", "outstanding_amount"],
		)
		self.assertEqual(len(notes), 1)
		self.assertAlmostEqual(notes[0].outstanding_amount, -total, places=2)
		self.assertEqual(self.money_paid_out(order), [])
		fired.assert_not_called()  # the shopper is not told « refunded » about money that is still there
		# The merchant gives it back when the transfer back is made.
		status = get_refund_status(order.name)
		self.assertTrue(status["can_refund"])
		self.assertAlmostEqual(status["refundable_amount"], total, places=2)
		frappe.set_user(make_staff())
		with patch("commera.orders.refunds.fire_order_refunded") as fired:
			create_refund_payment_entry(order.name)
		frappe.set_user("Administrator")
		self.assertEqual(len(self.money_paid_out(order)), 1)
		self.assertEqual(frappe.db.get_value("Sales Invoice", notes[0].name, "outstanding_amount"), 0)
		self.assertFalse(get_refund_status(order.name)["can_refund"])
		fired.assert_called_once()

	def test_an_account_order_is_paid_with_its_invoice_not_from_its_page(self):
		_result, order = self.check_out(ACCOUNT)
		frappe.set_user(self.shopper)
		view = build_order_detail_view(order.name)
		frappe.set_user("Administrator")

		self.assertIsNone(view["documents"]["pay_url"])


class TestOfflineSettlement(OfflineCase):
	def test_recording_the_money_releases_the_hold_and_closes_the_request(self):
		_result, order = self.check_out(TRANSFER)

		frappe.set_user(make_staff())
		record_payment(order.name, flt(order.rounded_total or order.grand_total), "Wire Transfer")

		order.reload()
		self.assertNotEqual(order.status, "On Hold")
		self.assertTrue(frappe.db.exists("Sales Invoice Item", {"sales_order": order.name, "docstatus": 1}))
		self.assertEqual(payment_request_of(order.name).status, "Paid")

	def test_a_part_payment_keeps_the_order_on_hold(self):
		_result, order = self.check_out(TRANSFER)

		frappe.set_user(make_staff())
		record_payment(order.name, 1, "Wire Transfer")

		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "status"), "On Hold")
		self.assertEqual(payment_request_of(order.name).status, "Partially Paid")

	def test_money_booked_on_the_order_releases_it(self):
		_result, order = self.check_out(TRANSFER)

		frappe.set_user(make_staff())
		payment = get_payment_entry("Sales Order", order.name)
		payment.reference_no = "ZZ-BANK-1"
		payment.reference_date = getdate()
		payment.insert()
		payment.submit()

		self.assertNotEqual(frappe.db.get_value("Sales Order", order.name, "status"), "On Hold")
		self.assertEqual(payment_request_of(order.name).status, "Paid")

	def test_the_payment_request_button_books_the_money(self):
		_result, order = self.check_out(TRANSFER)

		request = payment_request_of(order.name).name
		frappe.set_user(make_staff())
		offline.settle(request)

		self.assertEqual(payment_request_of(order.name).status, "Paid")
		self.assertNotEqual(frappe.db.get_value("Sales Order", order.name, "status"), "On Hold")

	# //// Neoffice — an order typed at the desk names no way of paying of the shop: held, its request settles all the same.
	def test_the_button_books_the_money_of_another_order_on_hold(self):
		_result, order = self.check_out(TRANSFER)
		request = payment_request_of(order.name).name
		frappe.db.set_value("Sales Order", order.name, "custom_ecommerce_payment_mode", None)

		frappe.set_user(make_staff())
		self.assertEqual(offline.settle(request)["status"], "Paid")

		self.assertNotEqual(frappe.db.get_value("Sales Order", order.name, "status"), "On Hold")

	def test_a_buyer_cannot_settle_their_own_request(self):
		_result, order = self.check_out(TRANSFER)
		request = payment_request_of(order.name).name
		frappe.set_user(self.shopper)

		with self.assertRaises(frappe.PermissionError):
			offline.settle(request)


class TestCheckoutTerms(OfflineCase):
	def setUp(self):
		super().setUp()
		make_terms()
		frappe.db.set_single_value("Commera Settings", "custom_checkout_terms", TERMS)

	def test_no_payment_starts_before_the_terms_are_accepted(self):
		frappe.set_user(self.shopper)
		with self.assertRaisesRegex(frappe.ValidationError, "terms"):
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), TRANSFER)

	def test_cash_on_delivery_needs_them_too(self):
		frappe.db.set_single_value("Commera Settings", "cod_enabled", 1)
		frappe.set_user(self.shopper)
		with self.assertRaisesRegex(frappe.ValidationError, "terms"):
			resolve_checkout_payment(self.quotation.name, "COD")

	def test_the_checkout_shows_the_terms_to_accept(self):
		html = frappe.render_template("templates/includes/neo_checkout_terms.html", {})

		self.assertIn('type="checkbox" required', html)
		self.assertIn("No returns after 14 days", html)
		self.assertIn("accept_terms", html)

	def test_the_checkout_shows_no_box_without_terms(self):
		frappe.db.set_single_value("Commera Settings", "custom_checkout_terms", "")

		html = frappe.render_template("templates/includes/neo_checkout_terms.html", {})

		self.assertNotIn("checkbox", html)

	def test_the_accepted_terms_travel_with_the_order(self):
		frappe.set_user(self.shopper)
		terms.record_acceptance(frappe.get_doc("Quotation", self.quotation.name))
		open_checkout(frappe.get_doc("Quotation", self.quotation.name), TRANSFER)
		resolve_checkout_payment(self.quotation.name, TRANSFER)
		frappe.set_user("Administrator")

		order = frappe.get_doc("Sales Order", self.submitted_sales_orders(self.quotation.name)[0])
		self.assertEqual(order.tc_name, TERMS)
		self.assertIn("No returns after 14 days", order.terms)
		self.assertTrue(order.custom_terms_accepted_on)


def payment_request_of(sales_order: str):
	name = frappe.db.get_value(
		"Payment Request", {"reference_doctype": "Sales Order", "reference_name": sales_order}
	)
	return frappe.get_doc("Payment Request", name) if name else None


def make_customer_group(name: str, *, parent: str | None = None, is_group: int = 0) -> str:
	if not frappe.db.exists("Customer Group", name):
		# A site set up in another language names its root otherwise.
		parent = parent or get_root_of("Customer Group")
		frappe.get_doc(
			{
				"doctype": "Customer Group",
				"customer_group_name": name,
				"parent_customer_group": parent,
				"is_group": is_group,
			}
		).insert(ignore_permissions=True)
	return name


def make_payment_terms(name: str = PAYMENT_TERMS, parts: dict | None = None) -> str:
	"""`parts`: what is due so many days after the invoice, in percent."""
	if not frappe.db.exists("Payment Terms Template", name):
		frappe.get_doc(
			{
				"doctype": "Payment Terms Template",
				"template_name": name,
				"terms": [
					{
						"invoice_portion": portion,
						"due_date_based_on": "Day(s) after invoice date",
						"credit_days": days,
					}
					for days, portion in (parts or {30: 100}).items()
				],
			}
		).insert(ignore_permissions=True)
	return name


def make_terms():
	if not frappe.db.exists("Terms and Conditions", TERMS):
		frappe.get_doc(
			{
				"doctype": "Terms and Conditions",
				"title": TERMS,
				"selling": 1,
				"terms": "No returns after 14 days.",
			}
		).insert(ignore_permissions=True)


def invoices_of(order_name: str) -> list[str]:
	filters = {"sales_order": order_name, "docstatus": 1}
	return list(set(frappe.get_all("Sales Invoice Item", filters=filters, pluck="parent")))


class TestAnOrderOnAccountLeavesBeforeItsMoney(OfflineCase):
	"""Its goods leave first and its invoice is paid later: it is to ship, like a cash on delivery."""

	def read_as_the_shop(self, order) -> dict:
		"""The tab it is filed under, and what the list and its own page say of it."""
		frappe.set_user(make_staff())
		page = get_orders(conditions=[["customer", "=", order.customer]])
		self.assertEqual([row["name"] for row in page["orders"]], [order.name])
		row = page["orders"][0]
		tabs = [tab for tab, count in page["tab_counts"].items() if count]
		self.assertEqual(row["state"]["key"], get_order(order.name)["state"]["key"])
		of_the_customer = get_customer(order.customer)["recent_orders"][0]
		self.assertEqual(row["state"]["key"], of_the_customer["state"]["key"])
		return {"tabs": tabs, "state": row["state"]["key"], "payment": row["payment_state"]["key"]}

	def test_it_is_to_ship_while_its_invoice_is_unpaid(self):
		_result, order = self.check_out(ACCOUNT)

		told = self.read_as_the_shop(order)

		self.assertEqual(told, {"tabs": ["to_ship"], "state": "to_fulfil", "payment": "pending"})

	def test_collected_in_store_it_is_to_prepare(self):
		_result, order = self.check_out(ACCOUNT)
		order.db_set("custom_is_store_pickup", 1)

		told = self.read_as_the_shop(order)

		self.assertEqual(told, {"tabs": ["to_collect"], "state": "to_fulfil", "payment": "pending"})

	def test_half_sent_the_rest_is_still_to_ship(self):
		_result, order = self.check_out(ACCOUNT)
		note = make_delivery_note(order.name)
		note.items[0].qty = 1
		note.flags.ignore_permissions = True
		note.insert()
		note.submit()

		told = self.read_as_the_shop(order)

		self.assertEqual(told, {"tabs": ["to_ship"], "state": "partly_fulfilled", "payment": "pending"})

	def test_held_back_by_the_merchant_it_is_not_to_ship(self):
		_result, order = self.check_out(ACCOUNT)
		order.reload()
		order.update_status("On Hold")

		told = self.read_as_the_shop(order)

		self.assertEqual(told, {"tabs": ["unpaid"], "state": "On Hold", "payment": "pending"})

	def test_what_no_parcel_carries_still_waits_for_its_money(self):
		_result, order = self.check_out(ACCOUNT)
		order.db_set("skip_delivery_note", 1)
		for invoice in invoices_of(order.name):  # an open invoice alone would keep it with the unpaid ones
			frappe.get_doc("Sales Invoice", invoice).cancel()

		told = self.read_as_the_shop(order)

		self.assertEqual(told, {"tabs": ["unpaid"], "state": "awaiting_payment", "payment": "pending"})

	def test_a_gift_card_sent_by_email_still_waits_for_its_money(self):
		_result, order = self.check_out(ACCOUNT)
		order.db_set({"commera_contains_gift_card": 1, "commera_digital_only": 1})

		told = self.read_as_the_shop(order)

		self.assertEqual(told, {"tabs": ["unpaid"], "state": "awaiting_payment", "payment": "pending"})

	def test_an_order_to_pay_before_shipping_is_not_to_ship(self):
		_result, order = self.check_out(TRANSFER)

		self.assertEqual(self.read_as_the_shop(order)["tabs"], ["unpaid"])
