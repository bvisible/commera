# //// Neoffice — added file (no upstream equivalent). The name a buyer reads in front of an e-mail of the shop.
"""An e-mail of the shop left under the name of the company, beside the logo and the words of a shop that may be called
otherwise (31.12.2026). It leaves under the shop's name, at the address the site already writes from."""

import ast
from email.utils import parseaddr
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import neo_sign_in, notifications, shop_name, shop_notices
from commera.automation.actions import SendStoreEmailTemplate
from commera.b2b import visitor_request
from commera.tests import test_customer_emails  # the module: a class named here would be played twice
from commera.tests.test_no_email_by_role import MAILER, our_code

SHOP = "Fleurs, Fruits & Tilleuls"
ADDRESS = "boutique@example.com"
BUYER = "lea.frey@example.com"


class TestTheShopSignsItsEmails(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.addCleanup(frappe.db.rollback)
		self.name_the_shop(SHOP)
		self.sendmail = self.enterContext(patch.object(frappe, "sendmail"))
		frappe.db.set_value("Email Account", {"default_outgoing": 1}, "default_outgoing", 0)
		account = {"doctype": "Email Account", "name": "Shop Under Test", "email_id": ADDRESS}
		frappe.get_doc({**account, "enable_outgoing": 1, "default_outgoing": 1}).db_insert()

	def name_the_shop(self, name: str):
		frappe.db.set_single_value("Commera Settings", "store_name", name)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def make_order(self):
		case = test_customer_emails.TestCustomerEmails()
		case.setUp()
		self.addCleanup(case.doCleanups)
		return case, case.make_order(contact_email=BUYER)

	def assert_signed(self, name: str = SHOP):
		self.sendmail.assert_called_once()
		self.assertEqual(parseaddr(self.sendmail.call_args.kwargs["sender"]), (name, ADDRESS))

	def test_the_confirmation_of_an_order(self):
		case, order = self.make_order()
		case.send_event("order_placed", order)
		self.assert_signed()

	def test_an_account_that_exists_already(self):
		notifications.send_account_exists_email(BUYER, "https://shop.example.com/login")
		self.assert_signed()

	def test_a_sign_in_that_no_code_opens(self):
		neo_sign_in.send_the_way_in(BUYER, None, neo_sign_in.read_door(), "https://shop.example.com")
		self.assert_signed()

	def test_words_in_the_frame_of_the_shop(self):
		notifications.send_in_shop_frame(BUYER, "Your access is open", "<p>Words</p>")
		self.assert_signed()

	def test_words_in_the_frame_of_another_keep_the_name_of_their_frame(self):
		brand = {**notifications.get_brand_context(), "name": "Maison Rochat"}
		notifications.send_in_shop_frame(BUYER, "A catalogue", "<p>Words</p>", brand=brand)
		self.assert_signed("Maison Rochat")

	def test_a_sender_given_on_purpose_stays(self):
		sender = shop_name.write_sender("Maison Rochat")
		notifications.send_in_shop_frame(BUYER, "A catalogue", "<p>Words</p>", sender=sender)
		self.assert_signed("Maison Rochat")

	def test_an_email_of_a_flow(self):
		_, order = self.make_order()
		template = {"doctype": "Email Template", "name": f"Flow {frappe.generate_hash(length=6)}"}
		template |= {"subject": "Thank you", "use_html": 1, "response_html": "<p>Words</p>"}
		written = frappe.get_doc(template).insert(ignore_permissions=True).name
		SendStoreEmailTemplate().execute(order, {"email_template": written}, {})
		self.assert_signed()

	def test_a_notice_to_the_merchant(self):
		about = ("Company", frappe.db.get_value("Company", {}), "A quote is asked for", "<p>Words</p>")
		contact = patch.object(visitor_request, "read_contact_address", return_value="contact@example.com")
		with contact, self.set_user("Guest"):  # a visitor asks for a quote
			shop_notices.send(*about)
		self.assert_signed()

	def test_a_shop_without_a_name_of_its_own_signs_as_its_company(self):
		self.name_the_shop("")
		self.addCleanup(frappe.clear_document_cache, "Website Settings", "Website Settings")
		frappe.db.set_single_value("Website Settings", "app_name", "Neoffice")
		frappe.clear_document_cache("Website Settings", "Website Settings")
		notifications.send_account_exists_email(BUYER, "https://shop.example.com/login")
		self.assert_signed(frappe.db.get_single_value("Commera Settings", "company"))

	def test_a_site_that_cannot_send_names_nobody(self):
		frappe.db.set_value("Email Account", {"default_outgoing": 1}, "enable_outgoing", 0)
		self.assertIsNone(shop_name.write_sender())

	def test_every_email_we_write_says_who_it_comes_from(self):
		unsigned = [
			f"{module}.{function.name}"
			for module, text in our_code().items()
			for function in ast.walk(ast.parse(text))
			if isinstance(function, ast.FunctionDef)
			and any(
				isinstance(node, ast.Call) and ast.unparse(node.func) == MAILER for node in ast.walk(function)
			)
			and not any(
				isinstance(node, ast.Name) and node.id == "write_sender" for node in ast.walk(function)
			)
		]
		self.assertEqual(unsigned, [])
