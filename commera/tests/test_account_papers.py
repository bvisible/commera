# //// Neoffice — added file (no upstream equivalent)
"""The invoices and the deliveries of the account: one's own, nobody else's. Every reading is made as the buyer."""

import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from commera import account_menu, account_papers, invoice_payments
from commera.account_papers import DELIVERY, INVOICE
from commera.api.storefront import orders, papers
from commera.commera_b2b.offline import PICKUP, TRANSFER
from commera.emails import notifications
from commera.localization import url
from commera.orders.neo_payments import read_taken_off
from commera.orders.print_views import get_credit_note_view
from commera.platform.compat import make_delivery_note, make_sales_invoice, make_sales_return
from commera.refunds import set_against
from commera.shop_themes import papers_view
from commera.shop_themes.papers_view import (
	build_delivery_list_view,
	build_invoice_list_view,
	get_amount_due,
	get_parcel_headline,
)
from commera.taxes import service
from commera.tests.test_account_menu import render_starter_page
from commera.tests.test_admin_orders import ITEM_RATE, acting_as, make_test_sales_order
from commera.tests.test_order_access import make_staff_user, make_website_user

TOTAL = 2 * ITEM_RATE
UNKNOWN = "ZZ-NO-SUCH-PAPER"


def bill(order, submit=True, qty=None):
	invoice = make_sales_invoice(order.name)
	if qty:
		invoice.items[0].qty = qty
	invoice.flags.ignore_permissions = True
	invoice.insert()
	if submit:
		invoice.submit()
	return invoice


def ship(order, qty=None, submit=True, **values):
	note = make_delivery_note(order.name)
	if qty:
		note.items[0].qty = qty
	note.flags.ignore_permissions = True
	note.insert()
	if submit:
		note.submit()
	if values:
		note.db_set(values)
	return note


def pay(invoice, amount=None):
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	entry = get_payment_entry(INVOICE, invoice.name, party_amount=amount)
	entry.reference_no, entry.reference_date = "ZZ-PAID", nowdate()
	entry.flags.ignore_permissions = True
	entry.insert()
	entry.submit()
	invoice.reload()
	return entry


def join_portal(customer, user):
	"""The account becomes one of the customer's portal users, as the office does it."""
	frappe.get_doc("User", user).add_roles("Customer")
	doc = frappe.get_doc("Customer", customer)
	doc.append("portal_users", {"user": user})
	doc.save(ignore_permissions=True)


class PaperCase(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.response.clear)
		self.shopper = make_website_user()
		self.other = make_website_user()
		self.order = make_test_sales_order()
		self.order.db_set("owner", self.shopper)


class TestWhoReadsAPaper(PaperCase):
	def setUp(self):
		super().setUp()
		self.invoice = bill(self.order)
		self.note = ship(self.order)
		self.enterContext(patch.object(frappe, "get_print", return_value=b"%PDF-1.4 zz"))

	def names(self, user):
		frappe.set_user(user)
		invoices = {row["name"] for row in build_invoice_list_view()["invoices"]}
		return invoices | {row["name"] for row in build_delivery_list_view()["deliveries"]}

	def refused(self, method, name):
		"""The answer to an account that may not read `name`: its class and its words."""
		with self.assertRaises(frappe.DoesNotExistError) as raised:
			method(name)
		self.assertIsNone(frappe.response.get("filecontent"))
		return str(raised.exception).replace(name, "*")

	def test_the_buyer_reads_the_papers_of_their_order(self):
		self.assertEqual(self.names(self.shopper), {self.invoice.name, self.note.name})

		papers.download_invoice(self.invoice.name)
		self.assertEqual(frappe.response["type"], "pdf")
		self.assertEqual(frappe.response["filename"], f"{self.invoice.name}.pdf")
		papers.download_delivery_note(self.note.name)
		self.assertEqual(frappe.response["filecontent"], b"%PDF-1.4 zz")

	def test_another_account_reads_none_of_them(self):
		self.assertEqual(self.names(self.other), set())

		self.assertEqual(
			self.refused(papers.download_invoice, self.invoice.name),
			self.refused(papers.download_invoice, UNKNOWN),
		)
		self.assertEqual(
			self.refused(papers.download_delivery_note, self.note.name),
			self.refused(papers.download_delivery_note, UNKNOWN),
		)

	def test_a_visitor_and_an_office_account_without_a_right_get_nothing(self):
		frappe.set_user("Guest")
		for method in (papers.download_invoice, papers.download_delivery_note):
			with self.assertRaises(frappe.PermissionError):
				method(self.invoice.name)
		frappe.set_user("Administrator")
		frappe.set_user(make_staff_user("Employee"))
		self.refused(papers.download_invoice, self.invoice.name)

	def test_the_customers_portal_account_reads_what_the_office_made(self):
		join_portal(self.order.customer, self.other)

		self.assertEqual(self.names(self.other), {self.invoice.name, self.note.name})
		papers.download_invoice(self.invoice.name)
		self.assertEqual(frappe.response["type"], "pdf")

	def test_a_paper_of_two_buyers_is_nobodys(self):
		"""One invoice bills the orders of two accounts: neither reads what the other bought."""
		foreign = make_test_sales_order()
		foreign.db_set("owner", self.other)
		for doctype, field, name in (
			(INVOICE, "sales_order", self.invoice.name),
			(DELIVERY, "against_sales_order", self.note.name),
		):
			row = frappe.get_all(f"{doctype} Item", {"parent": name}, ["*"], limit=1)[0]
			row.update({"name": None, "doctype": f"{doctype} Item", "idx": 2, field: foreign.name})
			frappe.get_doc(row).db_insert()

		for user in (self.shopper, self.other):
			self.assertEqual(self.names(user), set())
			self.refused(papers.download_invoice, self.invoice.name)
			self.refused(papers.download_delivery_note, self.note.name)

	def test_a_draft_is_not_a_paper_yet(self):
		draft = bill(make_test_sales_order(), submit=False)
		frappe.db.set_value(INVOICE, draft.name, "customer", self.order.customer)
		join_portal(self.order.customer, self.shopper)

		self.assertNotIn(draft.name, self.names(self.shopper))
		self.refused(papers.download_invoice, draft.name)

	def test_printing_gives_no_right_that_lasts(self):
		frappe.set_user(self.shopper)
		with patch.object(frappe, "get_print", side_effect=RuntimeError("no printer")):
			with self.assertRaises(RuntimeError):
				papers.download_invoice(self.invoice.name)

		self.assertFalse(frappe.local.flags.ignore_print_permissions)


class TestThePrintFormat(PaperCase):
	def formats(self, erp, shop):
		self.enterContext(patch.object(frappe.get_meta(INVOICE), "default_print_format", erp))
		real = frappe.get_cached_value

		def answer(doctype, *args, **kwargs):
			if doctype == "Commera Settings" and "print_format" in args:
				return shop
			return real(doctype, *args, **kwargs)

		self.enterContext(patch.object(frappe, "get_cached_value", side_effect=answer))

	def test_an_invoice_to_pay_keeps_the_erps_format_which_carries_the_bill(
		self,
	):  # role-check: ok the office's papers are the scene
		self.order.db_set("order_type", "Shopping Cart")
		invoice = bill(self.order)
		self.formats("ZZ ERP", "ZZ Shop")

		self.assertEqual(account_papers.get_print_format(invoice), "ZZ ERP")
		pay(invoice)
		self.assertEqual(account_papers.get_print_format(invoice), "ZZ Shop")

	def test_a_paid_order_prints_the_erps_invoice(self):  # role-check: ok the office bills
		"""Its migration writes « Commera Invoice » in the settings of every site: nobody chose it."""
		self.order.db_set("order_type", "Shopping Cart")
		invoice = bill(self.order)
		pay(invoice)
		for installed in ("Commera Invoice", "Standard", None):
			with self.subTest(installed=installed):
				self.formats("ZZ ERP", installed)
				self.assertEqual(account_papers.get_print_format(invoice), "ZZ ERP")
				self.assertEqual(notifications.get_invoice_print_format(), "ZZ ERP")

	def test_an_erp_without_a_format_prints_the_shops(self):  # role-check: ok the office bills
		self.order.db_set("order_type", "Shopping Cart")
		invoice = bill(self.order)
		for due in (True, False):
			with self.subTest(due=due):
				self.formats(None, "Commera Invoice")
				self.assertEqual(account_papers.get_print_format(invoice), "Commera Invoice")
			if due:
				pay(invoice)

	def test_the_link_of_an_order_gives_the_same_invoice(
		self,
	):  # role-check: ok the office's papers are the scene
		self.order.db_set("owner", self.shopper)
		invoice = bill(self.order)
		pay(invoice)
		self.formats("ZZ ERP", "Commera Invoice")
		frappe.set_user(self.shopper)

		link = parse_qs(urlsplit(orders.get_invoice_url(self.order.name)).query)

		self.assertEqual((link["name"], link["format"]), ([invoice.name], ["ZZ ERP"]))

	def test_a_transfer_order_is_mailed_with_its_order(self):  # role-check: ok the office bills
		self.order.db_set({"order_type": "Shopping Cart", "custom_ecommerce_payment_mode": TRANSFER})
		self.formats("ZZ ERP", "Commera Invoice")
		self.enterContext(patch.object(frappe.get_meta("Sales Order"), "default_print_format", "ZZ Order"))

		[paper] = notifications.get_order_attachments("order_confirmation", self.order)
		self.assertEqual((paper["doctype"], paper["name"]), ("Sales Order", self.order.name))
		self.assertEqual((paper["print_format"], paper["print_format_attachment"]), ("ZZ Order", 1))

		invoice = bill(self.order)
		[paper] = notifications.get_order_attachments("order_confirmation", self.order)
		self.assertEqual((paper["name"], paper["print_format"]), (invoice.name, "ZZ ERP"))

	def test_the_settings_name_the_invoice_that_is_printed(self):
		self.formats("Standard", "Commera Invoice")

		said = service.get_tax_settings()

		self.assertEqual(said["invoice_format"], "Standard")
		self.assertNotIn("Commera Invoice", [option["value"] for option in said["invoice_format_options"]])

	def test_an_office_invoice_keeps_the_erps_format(
		self,
	):  # role-check: ok the office's papers are the scene
		invoice = bill(self.order)
		pay(invoice)
		self.formats("ZZ ERP", "ZZ Shop")

		self.assertEqual(account_papers.get_print_format(invoice), "ZZ ERP")


class TestTheInvoicePage(PaperCase):
	def rows(self):
		frappe.set_user(self.shopper)
		view = build_invoice_list_view()
		return {row["name"]: row for row in view["invoices"]}, view

	def test_an_invoice_to_pay_says_how_much_and_by_when(self):
		invoice = bill(self.order)
		invoice.db_set("due_date", add_days(nowdate(), 10))

		rows, view = self.rows()

		row = rows[invoice.name]
		self.assertEqual((row["state"]["key"], row["is_due"], row["amount"]), ("to_pay", True, TOTAL))
		self.assertIsNone(row["amount_due"])
		self.assertTrue(row["due_by"])
		self.assertEqual(row["subject"]["label"], self.order.name)
		self.assertIn(self.order.name, row["subject"]["url"])
		self.assertEqual(view["to_pay"]["count"], 1)
		self.assertEqual(view["to_pay"]["totals"], [{"currency": self.order.currency, "amount": TOTAL}])

	def test_a_late_invoice_says_so_with_its_due_date_and_keeps_its_button(self):
		invoice = bill(self.order)
		invoice.db_set("due_date", nowdate())
		self.assertEqual(self.rows()[0][invoice.name]["state"]["key"], "to_pay", "due today is in time")

		frappe.set_user("Administrator")
		invoice.db_set("due_date", add_days(nowdate(), -1))
		self.order.db_set(
			"custom_ecommerce_payment_mode", "COD"
		)  # what an order of the office carries by itself
		with patch.object(papers_view, "get_pay_urls", return_value={invoice.name: "/pay"}):
			rows, view = self.rows()
			notice = papers_view.get_overdue_notice()
			with patch.object(account_menu, "is_turned_off", return_value=False):
				home, listed = (
					render_starter_page(f"account/{page}") for page in ("orders/index", "invoices")
				)

		row = rows[invoice.name]
		self.assertEqual((row["state"]["key"], row["is_due"], row["pay_url"]), ("overdue", True, "/pay"))
		self.assertEqual(row["due_by"], papers_view.say_day(invoice.due_date))
		self.assertEqual((view["to_pay"]["overdue"], view["to_pay"]["label"]), (1, "1 overdue invoice"))
		self.assertTrue(view["to_pay"]["late_since"])
		self.assertEqual(view["to_pay"]["due_by"], "")
		self.assertEqual((notice["overdue"], notice["pay_url"]), (1, "/pay"))
		self.assertIn("data-overdue", home)
		self.assertIn("1 overdue invoice", home)
		self.assertIn(f"due on {row['due_by']}", listed)
		self.assertEqual((home.count('href="/pay"'), listed.count('href="/pay"')), (1, 2), "a button on each")

	def test_the_home_says_nothing_while_no_invoice_is_late(self):
		bill(self.order).db_set("due_date", add_days(nowdate(), 5))
		frappe.set_user(self.shopper)
		self.assertIsNone(papers_view.get_overdue_notice())
		frappe.set_user("Guest")
		self.assertIsNone(papers_view.get_overdue_notice())

	def test_nobody_is_late_who_owes_nothing_yet(self):
		"""Paid on delivery, or with a credit note about to be taken off: no late invoice, and no day gone by."""
		invoice = bill(self.order)
		invoice.db_set("due_date", add_days(nowdate(), -5))
		self.order.db_set({"custom_ecommerce_payment_mode": "COD", "order_type": "Shopping Cart"})
		rows, view = self.rows()
		self.assertEqual((rows[invoice.name]["state"]["key"], rows[invoice.name]["due_by"]), ("to_pay", ""))
		self.assertEqual((view["to_pay"]["overdue"], view["to_pay"]["due_by"]), (0, ""))

		# Paid in store: late once the goods are gone without the money, not while they wait there.
		frappe.set_user("Administrator")
		for delivered, state in ((0, "to_pay"), (50, "to_pay"), (100, "overdue")):
			self.order.db_set({"custom_ecommerce_payment_mode": PICKUP, "per_delivered": delivered})
			self.assertEqual(self.rows()[0][invoice.name]["state"]["key"], state, delivered)
			frappe.set_user("Administrator")

		self.order.db_set("custom_ecommerce_payment_mode", None)
		for held in ("get_credited", "get_unbooked"):
			with patch.object(invoice_payments, held, return_value={invoice.name}):
				self.assertEqual(self.rows()[0][invoice.name]["state"]["key"], "to_pay", held)

	def test_one_late_invoice_among_others_is_counted(self):
		self.assertEqual(papers_view.say_how_many(3, 1), "3 invoices to pay, 1 overdue")
		self.assertEqual(papers_view.say_how_many(2, 2), "2 overdue invoices")
		self.assertEqual(papers_view.say_how_many(2, 0), "2 invoices to pay")

	def test_money_kept_as_credit_is_not_told_as_a_refund_to_come(self):
		invoice = bill(self.order)
		pay(invoice)
		note = make_sales_return(invoice.name)
		note.flags.ignore_permissions = True
		note.insert()
		note.submit()
		frappe.db.set_value(INVOICE, note.name, "outstanding_amount", -TOTAL)
		with patch.object(papers_view, "read_kept_credit", return_value={note.name}):
			self.assertEqual(self.rows()[0][note.name]["state"]["key"], "kept")

	def test_a_part_already_paid_is_not_asked_twice(self):
		invoice = bill(self.order)
		pay(invoice, 1)

		rows, view = self.rows()

		self.assertEqual(rows[invoice.name]["amount_due"], TOTAL - 1)
		self.assertEqual(view["to_pay"]["totals"][0]["amount"], TOTAL - 1)

	def test_a_paid_invoice_asks_nothing(self):
		invoice = bill(self.order)
		pay(invoice)

		rows, view = self.rows()

		self.assertEqual(rows[invoice.name]["state"]["key"], "paid")
		self.assertFalse(rows[invoice.name]["is_due"])
		self.assertIsNone(view["to_pay"])

	def test_an_invoice_nobody_paid_is_not_told_as_paid_once_credited(self):
		"""The shop took the goods back: a credit note brings the invoice to zero, and no money came."""
		for paid, state in ((0, "credited"), (ITEM_RATE, "paid")):
			with self.subTest(paid=paid):
				frappe.set_user("Administrator")
				order = make_test_sales_order()
				order.db_set("owner", self.shopper)
				invoice = bill(order)
				if paid:
					pay(invoice, paid)
				with acting_as("accountant"):
					note = make_sales_return(invoice.name)
					note.items[0].qty = -(TOTAL - paid) / ITEM_RATE
					note.update_outstanding_for_self = 0
					note.calculate_taxes_and_totals()  # as the desk does before it saves
					note.insert()
					note.submit()
				rows = self.rows()[0]
				self.assertEqual(rows[invoice.name]["state"]["key"], state)
				self.assertFalse(rows[invoice.name]["is_due"])

	def test_an_invoice_paid_with_the_credit_of_another_sale_is_paid(self):
		returned, bought = bill(self.order, qty=1), bill(self.order, qty=1)
		pay(returned)
		with acting_as("accountant"):
			note = make_sales_return(returned.name)
			note.insert()
			note.submit()
			set_against(bought.name, note.name)
		self.assertEqual(self.rows()[0][bought.name]["state"]["key"], "paid")
		frappe.set_user("Administrator")
		names = [returned.name, bought.name]
		self.assertEqual(read_taken_off(names), {bought.name: ITEM_RATE})
		self.assertEqual(read_taken_off(names, own=True), {})
		closing = get_credit_note_view(note.reload())["copy"]["closing"]
		self.assertIn(bought.name, closing)
		self.assertNotIn(returned.name, closing)

	def test_a_credit_note_says_whether_the_money_is_back(self):
		invoice = bill(self.order)
		pay(invoice)
		note = make_sales_return(invoice.name)
		note.flags.ignore_permissions = True
		note.insert()
		note.submit()

		frappe.db.set_value(INVOICE, note.name, "outstanding_amount", -TOTAL)
		row = self.rows()[0][note.name]
		self.assertEqual((row["state"]["key"], row["amount"]), ("refund_due", TOTAL))
		self.assertTrue(row["is_credit_note"])
		self.assertIn(invoice.name, row["subject"]["label"])

		frappe.set_user("Administrator")
		frappe.db.set_value(INVOICE, note.name, "outstanding_amount", 0)
		self.assertEqual(self.rows()[0][note.name]["state"]["key"], "deducted")

		frappe.set_user("Administrator")
		reference = {"reference_doctype": INVOICE, "reference_name": note.name, "docstatus": 1}
		frappe.get_doc(
			{
				"doctype": "Payment Entry Reference",
				"parent": "ZZ-PAY",
				"parenttype": "Payment Entry",
				"parentfield": "references",
				**reference,
			}
		).db_insert()
		self.assertEqual(self.rows()[0][note.name]["state"]["key"], "refunded")

	def test_what_is_owed_is_said_in_the_currency_of_the_invoice(self):
		row = frappe._dict(
			outstanding_amount=95, currency="EUR", party_account_currency="CHF", conversion_rate=0.95
		)
		self.assertEqual(get_amount_due(row), 100)
		row.party_account_currency = "EUR"
		self.assertEqual(get_amount_due(row), 95)

	def test_the_oldest_invoice_to_pay_is_told_from_any_page(self):
		first = bill(self.order)
		first.db_set({"due_date": add_days(nowdate(), 3), "posting_date": add_days(nowdate(), -30)})
		second = make_test_sales_order()
		second.db_set("owner", self.shopper)
		pay(bill(second))
		frappe.set_user(self.shopper)

		view = build_invoice_list_view(page=1, page_size=1)

		self.assertEqual((view["page_count"], view["total"]), (2, 2))
		self.assertNotIn(first.name, [row["name"] for row in view["invoices"]])
		self.assertTrue(view["to_pay"]["is_elsewhere"])
		self.assertEqual(build_invoice_list_view(page=99, page_size=1)["page"], 2)


class TestTheDeliveryPage(PaperCase):
	def parcels(self):
		frappe.set_user(self.shopper)
		return {row["name"]: row for row in build_delivery_list_view()["deliveries"]}

	def test_each_parcel_says_where_it_is(self):
		tracking = {
			"custom_tracking_number": "ZZ-99",
			"custom_tracking_url": "https://track.example.com/ZZ-99",
		}
		arrived = ship(
			self.order,
			1,
			custom_fulfilment_status="Delivered",
			custom_delivered_at="2025-01-09 15:00:00",
			**tracking,
		)
		leaving = ship(self.order, 1, custom_fulfilment_status="Fulfilled", **tracking)

		parcels = self.parcels()

		self.assertEqual(list(parcels), [leaving.name, arrived.name])
		on_its_way, delivered = parcels[leaving.name], parcels[arrived.name]
		self.assertEqual((on_its_way["state"], delivered["state"]), ("shipped", "delivered"))
		self.assertEqual(on_its_way["track_url"], "https://track.example.com/ZZ-99")
		self.assertIsNone(delivered["track_url"])
		self.assertIn("ZZ-99", " ".join(on_its_way["details"]))
		self.assertIn("2 of 2", " ".join(on_its_way["details"]))
		self.assertEqual([step["done"] for step in on_its_way["steps"]], [True, True, False, False])
		self.assertTrue(all(step["done"] for step in delivered["steps"]))
		self.assertIn("2025", delivered["headline"])
		# The year is only said of another year.
		self.assertNotIn(nowdate()[:4], get_parcel_headline("delivered", nowdate()))

	def test_a_parcel_being_prepared_is_told_and_has_no_paper(self):
		draft = ship(self.order, 1, submit=False)

		parcel = self.parcels()[draft.name]

		self.assertEqual(parcel["state"], "preparing")
		self.assertIsNone(parcel["pdf_url"])
		self.assertIn(self.order.name, parcel["order_url"])
		# One unit is in no parcel yet: nobody can say how many there will be.
		self.assertNotIn(" of ", " ".join(parcel["details"]))

	def test_an_office_delivery_without_an_order_is_there_too(self):
		note = ship(self.order)
		join_portal(self.order.customer, self.other)
		frappe.db.set_value(f"{DELIVERY} Item", {"parent": note.name}, "against_sales_order", None)
		frappe.set_user(self.other)

		rows = build_delivery_list_view()["deliveries"]

		self.assertEqual([row["name"] for row in rows], [note.name])
		self.assertIsNone(rows[0]["order_url"])
		self.assertTrue(rows[0]["pdf_url"])

	def test_a_return_is_not_a_delivery(self):
		note = ship(self.order)
		note.db_set("is_return", 1)

		self.assertEqual(self.parcels(), {})


class TestThePagesAsDrawn(PaperCase):
	def draw(self, page):
		frappe.set_user(self.shopper)
		return render_starter_page(f"account/{page}")

	def test_the_invoice_page(self):
		invoice = bill(self.order)

		html = self.draw("invoices")

		self.assertIn(invoice.name, html)
		self.assertIn("commera.api.storefront.papers.download_invoice", html)
		self.assertIn('aria-current="page"', html)

	def test_the_pay_button_is_there_with_an_address_only(self):
		invoice = bill(self.order)
		for address in ("/account/invoices/pay?name=x", None):
			urls = {invoice.name: address} if address else {}
			with (
				self.subTest(address=address),
				patch("commera.shop_themes.papers_view.get_pay_urls", return_value=urls),
			):
				self.assertEqual(bool(re.search(r">\s*Pay\s*<", self.draw("invoices"))), bool(address))

	def test_the_delivery_page(self):
		note = ship(self.order, custom_fulfilment_status="Fulfilled")

		html = self.draw("shipments")

		self.assertIn(f'data-parcel="{note.name}"', html)
		self.assertIn("On its way", html)

	def test_an_account_without_papers_is_told_so(self):
		self.assertIn("No invoices yet", self.draw("invoices"))
		self.assertIn("No deliveries yet", self.draw("shipments"))

	def test_the_pages_are_the_accounts(self):
		from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import DEFAULT_ROUTES

		routes = {route["template_path"]: route for route in DEFAULT_ROUTES}
		for page in ("invoices", "shipments"):
			self.assertEqual(routes[f"pages/account/{page}.html"]["requires_auth"], 1)


class TestTheMenuLeadsThere(PaperCase):
	def pages(self, draws=True, turned_off=()):
		frappe.set_user(self.shopper)
		with (
			patch.object(account_menu, "theme_draws", return_value=draws),
			patch.object(account_menu, "is_turned_off", side_effect=lambda route: route in turned_off),
		):
			return account_menu.get_shop_pages()

	def test_the_shop_draws_them_where_its_theme_can(self):
		pages = self.pages()
		self.assertEqual(pages["invoices"][1], url("/account/invoices"))
		self.assertEqual(pages["shipments"][1], url("/account/shipments"))

		self.assertFalse({"invoices", "shipments"} & set(self.pages(draws=False)))

	def test_a_page_the_merchant_took_out_of_the_portal_stays_out(self):
		self.assertNotIn("invoices", self.pages(turned_off=("/invoices",)))

	def test_the_deliveries_show_though_the_erps_own_list_is_off(self):
		"""That list was switched off long before the shop had a page of deliveries."""
		self.assertIn("shipments", self.pages(turned_off=("/shipments",)))

	def test_the_portals_settings_say_which(self):
		if not account_menu.HAS_PORTAL:
			self.skipTest("This Frappe has no portal")
		settings = frappe._dict(
			menu=[frappe._dict(route="/invoices", enabled=0), frappe._dict(route="/shipments", enabled=1)],
			custom_menu=[],
		)
		with patch.object(frappe, "get_cached_doc", return_value=settings):
			self.assertTrue(account_menu.is_turned_off("/invoices"))
			self.assertFalse(account_menu.is_turned_off("/shipments"))
			self.assertFalse(account_menu.is_turned_off("/not-a-row"))
