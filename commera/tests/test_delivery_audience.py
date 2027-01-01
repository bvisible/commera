# //// Neoffice — added file (no upstream equivalent)
"""A delivery option is offered to the shops and customer groups it names (shipping/audience.py): on the cart, at
the choice and at payment. None named means every shop and every buyer (note 116 § 2.3)."""

from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.tests import IntegrationTestCase
from frappe.utils.nestedset import get_root_of

from commera import shop
from commera.api.admin.delivery_options import (
	get_delivery_option_rules,
	get_delivery_options,
	save_delivery_option_rules,
)
from commera.checkout.delivery import find_option, get_cart_shipping_options, is_delivery_unavailable
from commera.checkout.refusals import CheckoutPriceChangedError
from commera.checkout.totals import reprice_selected_option
from commera.platform.roles import COMMERA_ADMIN
from commera.shipping.customizations import CUSTOM_FIELDS
from commera.shipping.pricing import get_enabled_services, quote_services
from commera.shipping.providers import use_providers
from commera.tests.test_admin_markets import make_user
from commera.tests.test_order_access import make_website_user

PRO, PRO_SUB, RETAIL = "ZZ Pro Group", "ZZ Pro Sub Group", "ZZ Retail Group"


def get_company() -> str:
	"""The suite's company, else the site's own: a clone of a real site is not seeded."""
	if frappe.db.exists("Company", "Lifestyle Demo"):
		return "Lifestyle Demo"
	return frappe.defaults.get_global_default("company")


def make_group(name: str, parent: str | None = None) -> str:
	# A site set up in another language names its root otherwise.
	parent = parent or get_root_of("Customer Group")
	if not frappe.db.exists("Customer Group", name):
		opened = not frappe.db.get_value("Customer Group", parent, "is_group")
		if opened:
			frappe.db.set_value("Customer Group", parent, "is_group", 1)
		frappe.get_doc(
			{"doctype": "Customer Group", "customer_group_name": name, "parent_customer_group": parent}
		).insert(ignore_permissions=True)
		if opened:
			# Frappe 16 takes no group under one that is not opened, ERPNext no customer in one that is.
			frappe.db.set_value("Customer Group", parent, "is_group", 0)
	return name


def has_shops() -> bool:
	"""A shop is the theme's Website Profile: a bench without the theme has one shop and no row to name."""
	return bool(frappe.db.exists("DocType", "Website Profile"))


def make_shop(title: str) -> str | None:
	"""A shop's row alone: the theme's own hooks on a new profile are not what these tests are about."""
	if not has_shops():
		return None
	profile = frappe.get_doc(
		{
			"doctype": "Website Profile",
			"title": title,
			"primary_domain": f"{title}.test",
			"enabled": 1,
			"website_online": 1,
		}
	)
	profile.name = title
	profile.db_insert()
	return title


def make_option(title: str, charge: float = 20.0) -> str:
	return (
		frappe.get_doc({"doctype": "Shipping Service", "title": title, "enabled": 1, "backup_charge": charge})
		.insert(ignore_permissions=True)
		.name
	)


def keep_option_to(name: str, shops: list[str] | None = None, groups: list[str] | None = None):
	option = frappe.get_doc("Shipping Service", name)
	option.set("neo_shops", [{"website_profile": shop_name} for shop_name in shops or []])
	option.set("neo_customer_groups", [{"customer_group": group} for group in groups or []])
	option.save(ignore_permissions=True)


class AudienceCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		create_custom_fields({"Shipping Service": CUSTOM_FIELDS["Shipping Service"]}, update=True)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(get_enabled_services.clear_cache)
		# The demo site has real services: only the ones these tests make are quoted. No live provider is called.
		self.enterContext(use_providers({}))
		# The VAT of a fee is not what these tests are about.
		for module in ("shipping.fee_vat", "checkout.delivery", "neo_cart_charges"):
			self.enterContext(patch(f"commera.{module}.has_fee_vat", return_value=True))
		suffix = frappe.generate_hash(length=6)
		self.shops = has_shops()
		self.shop_a = make_shop(f"ZZ Shop A {suffix}")
		self.shop_b = make_shop(f"ZZ Shop B {suffix}")
		make_group(PRO)
		make_group(PRO_SUB, PRO)
		make_group(RETAIL)
		self.open = make_option(f"ZZ Open {suffix}")
		self.pro = make_option(f"ZZ Pro {suffix}")
		keep_option_to(self.pro, groups=[PRO])
		self.shop_b_only = self.both = None
		if self.shops:
			self.shop_b_only = make_option(f"ZZ Shop B {suffix}")
			self.both = make_option(f"ZZ Pro on B {suffix}")
			keep_option_to(self.shop_b_only, shops=[self.shop_b])
			keep_option_to(self.both, shops=[self.shop_b], groups=[PRO])
		self.mine = {self.open, self.pro, self.shop_b_only, self.both} - {None}
		self.disable_the_others()
		self.buyers = {}
		self.address_owner = self.make_customer(RETAIL)
		self.item = self.make_item()

	def needs_shops(self):
		if not self.shops:
			self.skipTest("a shop is a Website Profile, which the theme brings")

	def disable(self, *names):
		for name in filter(None, names):
			frappe.db.set_value("Shipping Service", name, "enabled", 0)
		get_enabled_services.clear_cache()

	def disable_the_others(self):
		for name in frappe.get_all("Shipping Service", filters={"enabled": 1}, pluck="name"):
			if name not in self.mine:
				frappe.db.set_value("Shipping Service", name, "enabled", 0)
		get_enabled_services.clear_cache()

	def make_customer(self, group: str) -> str:
		"""A customer of the shop with its portal account: the account is the one that asks for the options."""
		self.last_buyer = make_website_user()
		customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": f"ZZ Delivery Buyer {frappe.generate_hash(length=6)}",
				"customer_type": "Individual",
				"customer_group": group,
				"portal_users": [{"user": self.last_buyer}],
			}
		).insert(ignore_permissions=True)
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "ZZ Delivery",
				"address_type": "Shipping",
				"address_line1": "1 Test Street",
				"city": "Bengaluru",
				"country": "India",
				"pincode": "560001",
			}
		)
		address.append("links", {"link_doctype": "Customer", "link_name": customer.name})
		self.address = address.insert(ignore_permissions=True).name
		return customer.name

	def make_item(self) -> str:
		return (
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": f"ZZ Delivery Item {frappe.generate_hash(length=6)}",
					"item_group": frappe.get_all("Item Group", {"is_group": 0}, pluck="name", limit=1)[0],
					"stock_uom": "Nos",
					"is_stock_item": 0,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def make_cart(self, group: str, shop_name: str | None = None, guest: bool = False):
		company = get_company()
		quotation = frappe.new_doc("Quotation")
		quotation.update(
			{
				"quotation_to": "Customer",
				"party_name": self.make_customer(group),
				"company": company,
				"order_type": "Shopping Cart",
				"currency": frappe.get_cached_value("Company", company, "default_currency"),
				"conversion_rate": 1,
				"shipping_address_name": self.address,
			}
		)
		if shop_name:
			quotation.set(shop.STAMP_FIELD, shop_name)
		if guest:
			quotation.set("custom_guest_cart_key", f"zz-{frappe.generate_hash(length=8)}")
		quotation.append("items", {"item_code": self.item, "qty": 1, "rate": 100})
		quotation.insert(ignore_permissions=True)
		self.buyers[quotation.name] = self.last_buyer
		return quotation

	def as_buyer(self, *, cart):
		"""The shop prepares the cart; what the buyer is offered is asked in the buyer's own session."""
		return self.set_user(self.buyers[cart.name])

	def offered_to(self, quotation) -> set[str]:
		"""The titles of the options these tests made that the cart is offered."""
		with self.as_buyer(cart=quotation):
			options = get_cart_shipping_options(quotation).get("options") or []
		return {option["title"] for option in options} & self.mine


class TestWhoIsOfferedWhat(AudienceCase):
	def test_an_option_naming_nothing_is_offered_to_everyone(self):
		for group in (RETAIL, PRO, PRO_SUB):
			with self.subTest(group=group):
				self.assertIn(self.open, self.offered_to(self.make_cart(group, self.shop_a)))

	def test_a_group_option_is_offered_to_that_group_and_to_its_sub_groups(self):
		in_group, in_sub_group = self.make_cart(PRO, self.shop_a), self.make_cart(PRO_SUB, self.shop_a)
		self.assertIn(self.pro, self.offered_to(in_group))
		self.assertIn(self.pro, self.offered_to(in_sub_group))

	def test_a_group_option_is_not_offered_to_another_group(self):
		cart = self.make_cart(RETAIL, self.shop_a)
		self.assertNotIn(self.pro, self.offered_to(cart))

	def test_a_guest_cart_never_proves_a_group(self):
		cart = self.make_cart(PRO, self.shop_a, guest=True)
		self.assertEqual(self.offered_to(cart), {self.open})

	def test_a_shop_option_is_offered_on_that_shop_only(self):
		self.needs_shops()
		there, elsewhere = self.make_cart(RETAIL, self.shop_b), self.make_cart(RETAIL, self.shop_a)
		self.assertIn(self.shop_b_only, self.offered_to(there))
		self.assertNotIn(self.shop_b_only, self.offered_to(elsewhere))

	def test_a_shop_and_a_group_named_must_both_hold(self):
		self.needs_shops()
		both = self.make_cart(PRO, self.shop_b)
		wrong_shop, wrong_group = self.make_cart(PRO, self.shop_a), self.make_cart(RETAIL, self.shop_b)
		self.assertIn(self.both, self.offered_to(both))
		self.assertNotIn(self.both, self.offered_to(wrong_shop))
		self.assertNotIn(self.both, self.offered_to(wrong_group))

	def test_the_quote_leaves_out_what_the_cart_is_not_offered(self):
		cart = self.make_cart(RETAIL, self.shop_a)
		with self.as_buyer(cart=cart):
			titles = {row["title"] for row in quote_services(None, {}, [], {}, quotation=cart)}
		self.assertIn(self.open, titles)
		self.assertFalse(titles & {self.pro, self.shop_b_only, self.both})


class TestTheChoiceAndThePayment(AudienceCase):
	def test_an_option_kept_away_cannot_be_chosen(self):
		cart = self.make_cart(RETAIL, self.shop_a)
		with self.as_buyer(cart=cart):
			with self.assertRaises(frappe.ValidationError):
				find_option(cart, self.pro)
			self.assertEqual(find_option(cart, self.open)["title"], self.open)

	def test_a_stored_price_is_no_way_round_at_payment(self):
		kept = self.make_cart(RETAIL, self.shop_a)
		kept.update({"custom_delivery_option": self.pro, "custom_delivery_charge": 20})
		offered = self.make_cart(PRO, self.shop_a)
		offered.update({"custom_delivery_option": self.pro, "custom_delivery_charge": 20})
		# What is booked on the cart is not what these tests are about: the option is found, or it is not.
		with patch("commera.checkout.totals.apply_delivery_option") as apply:
			with self.as_buyer(cart=kept), self.assertRaises(CheckoutPriceChangedError):
				reprice_selected_option(kept)
			self.assertFalse(apply.called)
			with self.as_buyer(cart=offered):
				self.assertTrue(reprice_selected_option(offered))
			self.assertEqual(apply.call_args.args[1]["title"], self.pro)

	def test_a_buyer_that_no_option_is_offered_to_is_not_delivered(self):
		self.disable(self.open, self.shop_b_only)
		cart, served = self.make_cart(RETAIL, self.shop_a), self.make_cart(PRO, self.shop_b)
		with self.as_buyer(cart=cart):
			self.assertTrue(is_delivery_unavailable(cart))
			self.assertEqual(get_cart_shipping_options(cart), {"options": [], "unavailable": True})
		with self.as_buyer(cart=served):
			self.assertFalse(is_delivery_unavailable(served))

	def test_an_open_profile_does_not_offer_back_the_option_it_covers(self):
		rate = {"service_code": "zz-express", "service_name": "Express", "amount": 9.0}
		frappe.db.set_value(
			"Shipping Service", self.pro, {"provider": "ZZ Post", "service_code": "zz-express"}
		)
		get_enabled_services.clear_cache()
		cart = self.make_cart(RETAIL, self.shop_a)
		with (
			patch("commera.shipping.pricing.get_open_rate_profiles", return_value=["ZZ Post"]),
			patch("commera.shipping.pricing.get_live_quotes", return_value={"ZZ Post": [rate]}),
			patch(
				"commera.shipping.pricing.is_offline_provider",
				side_effect=lambda profile: profile != "ZZ Post",
			),
			self.as_buyer(cart=cart),
		):
			rows = quote_services(None, {"country": "India"}, [{"weight": 1}], {}, quotation=cart)
		self.assertNotIn("zz-express", {row["service_code"] for row in rows})


class TestTheMerchantSetsThem(AudienceCase):
	def as_admin(self):
		return patch.dict(frappe.local.flags, {"in_test": False}), self.set_user(make_user(COMMERA_ADMIN))

	def test_the_shop_admin_sets_and_reads_them_and_the_cart_follows(self):
		retail, pro = self.make_cart(RETAIL, self.shop_a), self.make_cart(PRO, self.shop_b)
		flags, user = self.as_admin()
		with flags, user:
			rules = {"customer_groups": [PRO], **({"shops": [self.shop_b]} if self.shops else {})}
			saved = save_delivery_option_rules(self.open, rules)
			self.assertEqual((saved["shops"], saved["customer_groups"]), (rules.get("shops", []), [PRO]))
			self.assertEqual(get_delivery_option_rules(self.open)["shops"], rules.get("shops", []))
			listed = {option["name"]: option for option in get_delivery_options()["options"]}
			self.assertEqual(listed[self.open]["customer_groups"], [PRO])
		self.assertNotIn(self.open, self.offered_to(retail))
		self.assertIn(self.open, self.offered_to(pro))
		flags, user = self.as_admin()
		with flags, user:
			save_delivery_option_rules(self.open, {"shops": [], "customer_groups": []})
		self.assertIn(self.open, self.offered_to(retail))

	def test_a_visitor_and_a_customer_set_and_read_nothing(self):
		for user in ("Guest", make_user()):
			with patch.dict(frappe.local.flags, {"in_test": False}), self.set_user(user):
				with self.assertRaises(frappe.PermissionError):
					get_delivery_option_rules(self.open)
				with self.assertRaises(frappe.PermissionError):
					save_delivery_option_rules(self.open, {"customer_groups": [PRO]})
		self.assertEqual(get_delivery_option_rules(self.open)["customer_groups"], [])

	def test_a_shop_a_group_or_a_key_that_does_not_exist_is_refused(self):
		unknown = [{"customer_groups": ["ZZ No Such Group"]}]
		if self.shops:
			unknown.append({"shops": ["ZZ No Such Shop"]})
		for rules in unknown:
			with self.subTest(rules=rules), self.assertRaises(frappe.DoesNotExistError):
				save_delivery_option_rules(self.open, rules)
		with self.assertRaises(frappe.ValidationError):
			save_delivery_option_rules(self.open, {"minimum_age": 18})
