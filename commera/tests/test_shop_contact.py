# //// Neoffice — added file (no upstream equivalent)
"""Whom a shopper writes to: the shop's own contact, else its company's, else the contact page; and what the merchant
reads under a field left empty."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase

from commera import guest_gates, shop_contact
from commera.api.admin.settings import get_store_settings, save_store_settings
from commera.neo_storefront_access import render_closed_page
from commera.platform.roles import COMMERA_ADMIN
from commera.platform.store_config import get_store_company
from commera.shop_themes import neo_orders_view

SHOP, FIRM = "shop@example.test", "firm@example.test"
SHOP_PHONE, FIRM_PHONE = "+41 21 000 00 01", "+41 21 000 00 02"
MERCHANT = "zz-contact-merchant@example.test"


class ContactCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(self.forget)
		self.addCleanup(frappe.set_user, "Administrator")
		self.company = get_store_company()
		self.assertTrue(self.company)
		frappe.db.delete("Shop Web Page", {"route": ("in", shop_contact.CONTACT_ROUTES)})
		# A new site has it switched off.
		frappe.db.set_single_value("Contact Us Settings", "is_disabled", 0)
		self.set_contact()

	def forget(self):
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		frappe.clear_document_cache("Company", self.company)

	def switch_off_the_contact_page(self):
		frappe.db.set_single_value("Contact Us Settings", "is_disabled", 1)
		for doctype in ("Web Page", "Builder Page"):
			if frappe.db.exists("DocType", doctype):
				frappe.db.set_value(doctype, {"route": "contact"}, "published", 0)

	def set_contact(self, email=None, phone=None, firm_email=None, firm_phone=None):
		settings = {"contact_email": email, "contact_phone": phone}
		frappe.db.set_value("Commera Settings", "Commera Settings", settings)
		frappe.db.set_value("Company", self.company, {"email": firm_email, "phone_no": firm_phone})
		self.forget()


class TestTheOrder(ContactCase):
	def read(self, **contact) -> tuple:
		self.set_contact(**contact)
		found = shop_contact.get_contact()
		return found["email"], found["phone"], found["page"]

	def test_the_shops_own_details_come_first(self):
		read = self.read(email=SHOP, phone=SHOP_PHONE, firm_email=FIRM, firm_phone=FIRM_PHONE)

		self.assertEqual(read, (SHOP, SHOP_PHONE, None))

	def test_a_shop_that_set_nothing_gives_its_companys(self):
		self.assertEqual(self.read(firm_email=FIRM, firm_phone=FIRM_PHONE), (FIRM, FIRM_PHONE, None))
		self.assertEqual(self.read(firm_email=FIRM), (FIRM, None, None))
		self.assertEqual(self.read(firm_phone=FIRM_PHONE), (None, FIRM_PHONE, None))

	def test_a_shop_that_gives_a_number_alone_still_shows_an_email(self):
		self.assertEqual(self.read(phone=SHOP_PHONE, firm_email=FIRM), (FIRM, SHOP_PHONE, None))

	def test_a_shop_that_gives_its_email_alone_is_not_called_at_its_companys_number(self):
		read = self.read(email=SHOP, firm_email=FIRM, firm_phone=FIRM_PHONE)

		self.assertEqual(read, (SHOP, None, None))

	def test_a_field_of_spaces_is_an_empty_one(self):
		read = self.read(email="  ", phone=" ", firm_email=f" {FIRM} ", firm_phone="\t")

		self.assertEqual(read, (FIRM, None, None))

	def test_without_any_of_them_the_contact_page_answers(self):
		self.assertEqual(self.read(), (None, None, "/contact"))

	def test_a_shop_without_a_company_still_answers(self):
		self.set_contact()
		with patch.object(shop_contact, "get_store_company", return_value=None):
			self.assertEqual(shop_contact.get_contact()["page"], "/contact")


class TestTheContactPage(ContactCase):
	def test_the_merchants_own_page_wins(self):
		page = frappe.new_doc("Shop Web Page")
		page.name = "zz-contact"
		page.update({"title": "ZZ Contact", "route": "contact-us", "published": 1})
		page.db_insert()

		self.assertEqual(shop_contact.get_contact()["page"], "/page/contact-us")

	def test_a_contact_page_switched_off_is_not_linked(self):
		self.switch_off_the_contact_page()

		self.assertIsNone(shop_contact.get_contact()["page"])

		# A page the merchant wrote at the address answers all the same.
		page = frappe.new_doc("Web Page")
		page.name = "zz-contact"
		page.update({"title": "ZZ Contact", "route": "contact", "published": 1})
		page.db_insert()
		self.assertEqual(shop_contact.get_contact()["page"], "/contact")


class TestThePagesOfTheShop(ContactCase):
	def test_the_closed_page_gives_the_companys_details(self):
		self.set_contact(firm_email=FIRM, firm_phone=FIRM_PHONE)
		body = self.get_closed_page()

		self.assertIn(f'href="mailto:{FIRM}"', body)
		self.assertIn(f'href="tel:{FIRM_PHONE}"', body)

	def test_the_closed_page_leads_to_the_contact_page_when_there_is_nothing_else(self):
		body = self.get_closed_page()

		self.assertIn("Contact us for a price or an order.", body)
		self.assertIn('href="/contact"', body)
		self.assertNotIn("mailto:", body)

	def get_closed_page(self) -> str:
		lang, frappe.local.lang = frappe.local.lang, "en"
		self.addCleanup(setattr, frappe.local, "lang", lang)
		with patch.object(guest_gates, "shows_no_price", return_value=True):
			return render_closed_page("cart", "prices").get_data(as_text=True)

	def test_the_support_link_of_an_order_is_the_same_contact(self):
		self.set_contact(firm_email=FIRM)
		support = neo_orders_view.get_support_contact("SO-1")
		self.assertEqual(support["email"], FIRM)
		self.assertTrue(support["href"].startswith(f"mailto:{FIRM}?subject="))

		self.set_contact()
		support = neo_orders_view.get_support_contact("SO-1")
		self.assertEqual((support["email"], support["href"], support["is_email"]), (None, "/contact", False))

	def test_an_order_offers_no_link_when_the_shop_gives_none(self):
		self.switch_off_the_contact_page()

		self.assertIsNone(neo_orders_view.get_support_contact("SO-1")["href"])

	def test_a_single_button_writes_calls_or_leads_to_the_contact_page(self):
		"""The one of the API page and of an order."""
		self.set_contact(firm_email=FIRM, firm_phone=FIRM_PHONE)
		self.assertEqual(shop_contact.get_contact_link(), f"mailto:{FIRM}")
		self.assertEqual(shop_contact.get_contact_link("Order 1"), f"mailto:{FIRM}?subject=Order%201")
		self.set_contact(firm_phone=FIRM_PHONE)
		self.assertEqual(shop_contact.get_contact_link(), f"tel:{FIRM_PHONE}")
		self.set_contact()
		self.assertEqual(shop_contact.get_contact_link(), "/contact")


class TestWhatTheMerchantReads(ContactCase):
	"""Under a field left empty: what the shop shows in its place, and where that comes from."""

	def setUp(self):
		super().setUp()
		create_user(MERCHANT, COMMERA_ADMIN)
		frappe.set_user(MERCHANT)

	def read(self, **contact) -> dict:
		self.set_contact(**contact)
		return get_store_settings()["contact_shown"]

	def test_what_comes_from_the_company_names_it(self):
		shown = self.read(firm_email=FIRM, firm_phone=FIRM_PHONE)

		self.assertEqual(
			shown,
			{"company": self.company, "email": FIRM, "phone": FIRM_PHONE, "page": None},
		)

	def test_an_email_of_the_shops_own_leaves_the_number_out(self):
		shown = self.read(email=SHOP, firm_email=FIRM, firm_phone=FIRM_PHONE)

		self.assertEqual((shown["email"], shown["phone"]), (SHOP, None))

	def test_a_change_is_answered_with_what_the_shop_shows_from_now_on(self):
		self.set_contact(firm_email=FIRM, firm_phone=FIRM_PHONE)
		saved = save_store_settings(contact_email=SHOP)
		self.assertEqual((saved["contact_shown"]["email"], saved["contact_shown"]["phone"]), (SHOP, None))

		saved = save_store_settings(contact_email="")
		self.assertEqual(
			(saved["contact_shown"]["email"], saved["contact_shown"]["phone"]), (FIRM, FIRM_PHONE)
		)
