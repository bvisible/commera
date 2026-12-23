# //// Neoffice — added file (no upstream equivalent). "Gift cards" in the shopper's account.
"""A signed-in shopper sees the cards of their own customer, never another's."""

import os

import frappe
from frappe.utils.data import add_days, today
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.commera_loyalty.account import get_my_gift_cards
from commera.shop_themes.doctype.shop_theme.shop_theme import render_theme_context
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import DEFAULT_ROUTES
from commera.shop_themes.theme_resolver import ThemePageRenderer
from commera.tests.test_gift_cards import GiftCardCartCase, make_card


class TestMyGiftCards(GiftCardCartCase):
	def sign_in_a_holder(self) -> str:
		user = f"zz_cards_{frappe.generate_hash(length=8)}@example.com"
		new_user = {"doctype": "User", "email": user, "first_name": "ZZ Holder", "send_welcome_email": 0}
		frappe.get_doc(new_user).insert(ignore_permissions=True)
		customer = frappe.get_doc("Customer", self.customer)
		customer.append("portal_users", {"user": user})
		customer.save(ignore_permissions=True)
		return user

	def test_a_shopper_sees_their_cards_and_only_theirs(self):
		user = self.sign_in_a_holder()
		mine = make_card(40, self.customer)
		make_card(20)  # another customer's
		frappe.set_user(user)
		cards = get_my_gift_cards()
		self.assertEqual([(card["code"], card["balance"]) for card in cards], [(mine.code, 40)])

	def test_the_account_page_lists_them_behind_the_sign_in(self):
		route = next(r for r in DEFAULT_ROUTES if r["url_pattern"] == r"^account/gift-cards$")
		self.assertTrue(route["requires_auth"])
		user = self.sign_in_a_holder()
		card = make_card(40, self.customer)
		frappe.set_user(user)
		html = render_account_page(route["template_path"], "/account/gift-cards")
		self.assertIn(card.code, html)
		self.assertIn('href="/account/gift-cards"', html)

	def test_a_card_says_what_is_left_and_until_when(self):
		user = self.sign_in_a_holder()
		make_card(40, self.customer, custom_commera_value=100, valid_upto=add_days(today(), 30))
		used = make_card(20, self.customer)
		frappe.db.set_value("Coupon Code", used.name, "gift_card_amount", 0)
		past = {"valid_from": add_days(today(), -30), "valid_upto": add_days(today(), -1)}
		make_card(10, self.customer, **past)
		frappe.set_user(user)
		cards = get_my_gift_cards()
		self.assertEqual([card["usable"] for card in cards], [True, False, False], "what pays comes first")
		self.assertEqual((cards[0]["balance"], cards[0]["share"]), (40, 40))
		self.assertIn("100.00", cards[0]["worth"])
		self.assertTrue(cards[0]["note"].startswith("Valid until"))
		notes = " ".join(card["note"] for card in cards[1:])
		self.assertIn("Fully used", notes)
		self.assertIn("Expired on", notes)

	def test_a_visitor_has_none(self):
		make_card(40, self.customer)
		frappe.set_user("Guest")
		self.assertEqual(get_my_gift_cards(), [])


def render_account_page(template_path: str, path: str, **asked) -> str:
	theme = os.path.join(frappe.get_app_path("commera"), "themes", "commera_standard")
	name = "Commera Standard"
	context = {"theme_name": name, "theme_type": "Sections", "names": [name], "dirs": [theme]}
	saved = getattr(frappe.local, "request", None), frappe.local.form_dict
	frappe.local.request = Request(EnvironBuilder(path=path).get_environ())
	frappe.local.form_dict = frappe._dict(asked)
	try:
		with render_theme_context({**context, "apps": {name: "commera"}, "settings_doctype": None}):
			renderer = ThemePageRenderer(path.strip("/"))
			renderer.theme_dirs, renderer.template_path = [theme], template_path
			return renderer.render().get_data(as_text=True)
	finally:
		frappe.local.request, frappe.local.form_dict = saved
