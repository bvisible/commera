# //// Neoffice — added file (no upstream equivalent). A shop discount IS the ERP's Pricing Rule and Coupon Code.
"""What the shop's "Discounts" screen saves is what the desk and the till read, and gives the same amount there."""

import frappe
from frappe import client
from frappe.desk.search import search_link
from frappe.utils.data import add_days, flt, today

from commera.api.admin import discounts as admin_discounts
from commera.api.admin import gift_cards as admin_cards
from commera.checkout.charges import get_order_charge_lines
from commera.commera_loyalty import cards, ledger
from commera.discounts.neo_pricing import is_typed_at_the_desk, take_shop_coupon
from commera.emails.notifications import get_order_totals
from commera.patches import close_coupon_codes_to_commera_admin
from commera.platform.compat import make_sales_invoice
from commera.platform.roles import add_admin_permission
from commera.tests import shop_discounts
from commera.tests.test_discount_codes import SHIRT_RATE, DiscountCodeTestCase, as_role


class TestShopDiscountsAreTheErps(DiscountCodeTestCase):
	def setUp(self):
		super().setUp()
		sale_price_list = frappe.db.get_single_value("Commera Settings", "sale_price_list")
		self.addCleanup(self.set_sale_price_list, sale_price_list)
		self.set_sale_price_list(self.price_list)

	def set_sale_price_list(self, price_list: str):
		frappe.db.set_single_value("Commera Settings", "sale_price_list", price_list)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def save(self, **values) -> dict:
		draft = {
			"title": f"ZZ {frappe.generate_hash(length=6)}",
			"method": "Code",
			"discount_type": "Amount Off Order",
			"value_type": "Percentage",
			"value": 10,
			"code": f"zz{frappe.generate_hash(length=6)}",
			**values,
		}
		saved = admin_discounts.save_discount(draft)
		# A live rule would price every later cart and order of the class.
		self.addCleanup(shop_discounts.switch_off, saved["name"])
		return saved

	def get_coupon(self, code: str) -> frappe._dict | None:
		return frappe.db.get_value(
			"Coupon Code",
			{"coupon_code": code},
			["name", "pricing_rule", "maximum_use", "used"],
			as_dict=True,
		)

	def desk_order(self, lines: dict[str, int], coupon: str | None = None, typed: dict | None = None):
		company = frappe.db.get_single_value("Commera Settings", "company")
		order = frappe.new_doc("Sales Order")
		order.update(
			{
				"company": company,
				"customer": self.customer.name,
				"selling_price_list": self.price_list,
				"delivery_date": add_days(today(), 2),
				"coupon_code": coupon,
			}
		)
		for item_code, qty in lines.items():
			line = {"item_code": item_code, "qty": qty, "warehouse": self.warehouse, **(typed or {})}
			order.append("items", line)
		with as_role("sales_manager"):
			order.insert()
		return order

	def test_a_code_discount_saved_in_the_shop_is_a_pricing_rule_and_a_coupon(self):
		saved = self.save(code="zz-erp-order")

		rule = frappe.get_doc("Pricing Rule", saved["name"])
		self.assertEqual(
			(rule.apply_on, rule.selling, rule.coupon_code_based, flt(rule.discount_percentage)),
			("Transaction", 1, 1, 10.0),
		)
		self.assertEqual(self.get_coupon("ZZ-ERP-ORDER").pricing_rule, rule.name)
		self.assertFalse(frappe.db.exists("DocType", "Commera Discount"), "the engine beside the ERP is gone")

	def test_a_product_discount_saved_in_the_shop_is_a_rule_on_its_items(self):
		saved = self.save(
			method="Automatic",
			code=None,
			discount_type="Amount Off Products",
			applies_to="Specific Products",
			targets=[{"role": "Applies To", "target_type": "Item", "target": self.shirt}],
		)

		rule = frappe.get_doc("Pricing Rule", saved["name"])
		self.assertEqual((rule.apply_on, rule.coupon_code_based), ("Item Code", 0))
		self.assertEqual([row.item_code for row in rule.items], [self.shirt])

	def test_an_automatic_discount_of_the_shop_reaches_a_desk_order(self):
		self.save(
			method="Automatic",
			code=None,
			discount_type="Amount Off Products",
			applies_to="Specific Products",
			targets=[{"role": "Applies To", "target_type": "Item", "target": self.shirt}],
		)

		order = self.desk_order({self.shirt: 2})

		self.assertEqual(flt(self.get_line(order, self.shirt).rate), flt(SHIRT_RATE * 0.9))

	def test_the_cart_and_the_desk_give_the_same_amount_for_a_code(self):
		self.save(code="zz-same")
		coupon = self.get_coupon("ZZ-SAME")

		cart = self.create_quotation(
			{self.shirt: 2}, codes=["ZZ-SAME"]
		)  # role-check: ok the shop writes a shopper's cart itself
		order = self.desk_order({self.shirt: 2}, coupon=coupon.name)

		self.assertEqual(order.custom_discount_codes, "ZZ-SAME", "the desk's coupon joins the shop's codes")
		self.assertFalse(order.coupon_code, "the ERP's own engine does not apply it a second time")
		self.assertEqual(flt(cart.grand_total, 2), flt(order.grand_total, 2))
		self.assertEqual(flt(order.grand_total, 2), flt(SHIRT_RATE * 2 * 0.9, 2))

	def test_a_price_typed_at_the_desk_keeps_its_discount_to_the_invoice(self):
		"""An article without a price in the list: the second save took the discount off a list price of 0, and billed 0.00."""
		on_the_shirt = [{"role": "Applies To", "target_type": "Item", "target": self.shirt}]
		self.save(
			code="zz-typed",
			discount_type="Amount Off Products",
			applies_to="Specific Products",
			targets=on_the_shirt,
		)
		coupon = self.get_coupon("ZZ-TYPED").name

		def billed(doc):
			return flt(doc.items[0].rate, 2), flt(doc.items[0].custom_code_discount, 2), flt(doc.net_total, 2)

		for listed in (SHIRT_RATE, 0):
			if not listed:
				frappe.db.delete("Item Price", {"item_code": self.shirt})
			with self.subTest(listed=listed):
				order = self.desk_order({self.shirt: 2}, coupon=coupon, typed={"rate": 75})
				self.assertEqual(billed(order), (67.5, 7.5, 135))
				with as_role("sales_manager"):
					for _time in range(2):
						order = frappe.get_doc("Sales Order", order.name).save()
						self.assertEqual(billed(order), (67.5, 7.5, 135))
					order.submit()
				self.assertEqual(billed(order), (67.5, 7.5, 135))
				with as_role("accountant"):
					invoice = make_sales_invoice(order.name)
					invoice.insert()
					invoice.save()
				self.assertEqual(billed(invoice), (67.5, 7.5, 135))
				# The code taken off gives back the price typed; 0 typed gives the article away, code or not.
				other = self.desk_order({self.shirt: 2}, coupon=coupon, typed={"rate": 75})
				other.custom_discount_codes = ""
				gift = self.desk_order({self.shirt: 2}, coupon=coupon, typed={"rate": 75})
				all_of_it = {"discount_percentage": 100, "discount_amount": listed} if listed else {}
				gift.items[0].update({"rate": 0, **all_of_it})  # what the form of the ERP sends
				with as_role("sales_manager"):
					self.assertEqual(billed(other.save()), (75, 0, 150))
					self.assertEqual([billed(gift.save()) for _time in range(2)], [(0, 0, 0)] * 2)

	def test_another_companys_order_is_not_priced_by_the_shop(self):
		shop = frappe.db.get_single_value(
			"Commera Settings", "company"
		) or frappe.defaults.get_global_default("company")
		order = frappe.new_doc("Sales Order")
		order.company = shop
		self.assertTrue(is_typed_at_the_desk(order))

		order.company = "ZZ Another Company"

		self.assertFalse(is_typed_at_the_desk(order), "the ERP's own rules stay inside their company")

	def test_a_till_sale_keeps_its_coupon_for_the_erp_to_count(self):
		self.save(code="zz-till")
		coupon = self.get_coupon("ZZ-TILL").name
		sale = frappe.new_doc("Sales Invoice")
		sale.update({"is_pos": 1, "coupon_code": coupon})

		take_shop_coupon(sale)

		self.assertEqual(sale.coupon_code, coupon)
		self.assertFalse(sale.get("custom_discount_codes"))

	def test_a_code_without_a_usage_limit_can_be_ordered(self):
		saved = self.save(code="zz-no-limit")

		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-NO-LIMIT").name)
		with as_role("sales_manager"):
			order.submit()

		self.assertEqual(order.docstatus, 1)
		self.assertEqual(shop_discounts.get_uses("ZZ-NO-LIMIT"), 1)
		self.assertEqual(shop_discounts.get_counters(saved["name"])[0], 1)

	def test_a_desk_order_counts_its_use_when_it_is_confirmed(self):  # role-check: ok shop's own cart
		self.save(code="zz-confirmed", usage_limit=1)

		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-CONFIRMED").name)
		self.assertEqual(shop_discounts.get_uses("ZZ-CONFIRMED"), 0)
		with as_role("sales_manager"):
			order.submit()

		self.assertEqual(shop_discounts.get_uses("ZZ-CONFIRMED"), 1)
		cart = self.create_quotation(
			{self.shirt: 1}, codes=["ZZ-CONFIRMED"]
		)  # role-check: ok the shop writes a shopper's cart itself
		self.assertEqual(flt(cart.net_total), flt(SHIRT_RATE), "a used-up code gives nothing")

	def test_the_shops_administrator_manages_discounts_on_the_erps_records(self):
		user = self.shop_administrator()
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)

		saved = self.save(code="zz-by-role")
		listed = [row["name"] for row in admin_discounts.get_discounts(search="zz-by-role")["discounts"]]
		renamed = admin_discounts.save_discount({**saved, "code": "zz-renamed"})
		admin_discounts.create_codes(saved["name"], 2, "zzgen-")
		made = admin_discounts.get_discount(saved["name"])["generated_codes"]
		admin_discounts.delete_discount(saved["name"])

		self.assertEqual(listed, [saved["name"]])
		self.assertEqual(renamed["code"], "ZZ-RENAMED")
		self.assertEqual(made, 2)
		self.assertFalse(
			frappe.db.exists("Coupon Code", {"coupon_code": ["in", ["ZZ-BY-ROLE", "ZZ-RENAMED"]]})
		)
		self.assertFalse(frappe.db.exists("Coupon Code", {"pricing_rule": saved["name"]}))

	def test_the_shops_administrator_manages_gift_cards(self):
		user = self.shop_administrator()
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)

		card = admin_cards.give_gift_card(40, "ZZ gift", customer=self.customer.name)
		listed = [row["ref"] for row in admin_cards.get_gift_cards(page_length=100)["cards"]]
		code = admin_cards.read_gift_card_code(card["ref"])["code"]
		ended = admin_cards.save_gift_card(card["ref"], {"valid_upto": add_days(today(), 30)})
		stopped = admin_cards.set_gift_card_enabled(card["ref"], 0)

		self.assertIn(card["ref"], listed)
		self.assertEqual(ledger.get_card(code).gift_card_amount, 40)
		self.assertEqual(str(ended["valid_upto"]), add_days(today(), 30))
		self.assertEqual(stopped["state"], "off")

	def shop_administrator(self) -> str:
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"zz-shop-{frappe.generate_hash(length=8)}@example.com",
				"first_name": "ZZ Shop",
				"send_welcome_email": 0,
				"roles": [{"role": "Commera Admin"}],
			}
		).insert(ignore_permissions=True)
		return user.name

	def erp_rule(self) -> str:
		rule = frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": f"ZZ ERP {frappe.generate_hash(length=8)}",
				"apply_on": "Transaction",
				"selling": 1,
				"company": frappe.db.get_single_value("Commera Settings", "company")
				or frappe.defaults.get_global_default("company"),
				"price_or_product_discount": "Price",
				"rate_or_discount": "Discount Amount",
				"discount_amount": 1,
				"coupon_code_based": 1,
				"disable": 1,
			}
		).insert(ignore_permissions=True)
		return rule.name

	def gift_card(self, rule: str):
		card = frappe.get_doc(
			{
				"doctype": "Coupon Code",
				"coupon_name": f"ZZ Card {frappe.generate_hash(length=8)}",
				"coupon_code": f"ZZGC{frappe.generate_hash(length=8)}".upper(),
				"coupon_type": "Gift Card",
				"customer": self.customer.name,
				"pricing_rule": rule,
			}
		)
		card.flags.ignore_validate = True
		return card.insert(ignore_permissions=True)

	def test_the_shops_administrator_reaches_the_shops_rules_and_no_other(self):
		saved = self.save(code="zz-mine")
		rule = self.erp_rule()
		user = self.shop_administrator()
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)

		rules = frappe.get_list("Pricing Rule", pluck="name", limit_page_length=0)

		self.assertNotIn(rule, rules)
		self.assertIn(saved["name"], rules)
		for ptype in ("read", "write", "delete"):
			self.assertFalse(frappe.has_permission("Pricing Rule", ptype, doc=rule), ptype)
		taken = frappe.get_doc("Pricing Rule", rule)
		taken.custom_applied_by_shop = 1
		with self.assertRaises(frappe.PermissionError):
			taken.save()

	def test_a_gift_card_never_hangs_from_a_discount_of_the_shop(self):
		first = frappe.get_doc("Pricing Rule", ledger.shared_rule(37.65))
		says = ("apply_on", "price_or_product_discount", "is_cumulative", "valid_upto", "selling", "buying")
		says += ("coupon_code_based", "disable", "margin_type", "rate_or_discount", "discount_amount")
		saved = self.save(code="zz-same-terms")
		frappe.db.set_value("Pricing Rule", saved["name"], {field: first.get(field) for field in says})
		frappe.delete_doc("Pricing Rule", first.name, ignore_permissions=True)

		card = cards.give_card(37.65, "ZZ gift")

		rule = frappe.db.get_value("Coupon Code", card, "pricing_rule")
		self.assertTrue(rule)
		self.assertNotEqual(rule, saved["name"])

	def test_a_discount_a_gift_card_hangs_from_is_kept_with_the_card(self):
		saved = self.save(code="zz-holds-a-card")
		card = self.gift_card(saved["name"])

		with self.assertRaises(frappe.LinkExistsError):
			admin_discounts.delete_discount(saved["name"])

		self.assertTrue(frappe.db.exists("Coupon Code", card.name))
		self.assertTrue(self.get_coupon("ZZ-HOLDS-A-CARD"))

	def test_a_site_that_still_gives_the_right_on_the_codes_keeps_its_gift_cards_closed(self):
		saved = self.save(code="zz-still-given")
		card = self.gift_card(self.erp_rule())
		user = self.shop_administrator()
		self.addCleanup(close_coupon_codes_to_commera_admin.execute)
		add_admin_permission("Coupon Code", ("read", "write", "create", "delete"))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)

		codes = frappe.get_list("Coupon Code", pluck="name", limit_page_length=0)

		self.assertIn(self.get_coupon("ZZ-STILL-GIVEN").name, codes)
		self.assertNotIn(card.name, codes, "a gift card is money: its code stays out of reach")
		for ptype in ("read", "write", "delete"):
			self.assertFalse(frappe.has_permission("Coupon Code", ptype, doc=card.name), ptype)
		minted = shop_discounts.desk_coupon(f"ZZMINT{frappe.generate_hash(length=6)}", saved["name"])
		minted.update({"coupon_type": "Gift Card", "customer": self.customer.name})
		with self.assertRaises(frappe.PermissionError):
			minted.insert()

	def test_the_standard_api_gives_the_shops_administrator_no_code_and_no_card(self):
		saved = self.save(code="zz-by-api")
		code = self.get_coupon("ZZ-BY-API").name
		card = self.gift_card(self.erp_rule()).name
		user = self.shop_administrator()
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)

		minted = {
			"doctype": "Coupon Code",
			"coupon_name": "ZZ minted",
			"coupon_code": "ZZ-MINTED",
			"coupon_type": "Promotional",
			"pricing_rule": saved["name"],
			"maximum_use": 1,
		}
		attempts = {
			"list": lambda: client.get_list("Coupon Code", fields=["name", "coupon_code"]),
			"count": lambda: client.get_count("Coupon Code", {"coupon_type": "Gift Card"}),
			"search": lambda: search_link("Coupon Code", "", ignore_user_permissions=1),
			"create": lambda: client.insert(minted),
		}
		for name in (code, card):
			attempts |= {
				f"read {name}": lambda name=name: client.get("Coupon Code", name),
				f"use again {name}": lambda name=name: client.set_value("Coupon Code", name, "used", 0),
				f"delete {name}": lambda name=name: client.delete("Coupon Code", name),
			}
		for label, attempt in attempts.items():
			with self.subTest(attempt=label), self.assertRaises(frappe.PermissionError):
				attempt()

	def test_a_free_delivery_discount_takes_nothing_off_the_rules_own_value(self):
		saved = self.save(code="zz-free", discount_type="Free Shipping", value=10, shipping_percentage=100)

		rule = frappe.get_doc("Pricing Rule", saved["name"])

		self.assertEqual(
			(flt(rule.discount_percentage), flt(rule.discount_amount)),
			(0.0, 0.0),
			"the till reads the rule's value: a free delivery takes nothing off the articles",
		)

	def test_a_discount_that_gives_nothing_is_refused(self):
		for value in (0, "abc"):
			with self.assertRaises(frappe.ValidationError):
				self.save(code=f"zz{frappe.generate_hash(length=6)}", value=value)
		with self.assertRaises(frappe.ValidationError) as refused:
			self.save(code="zz<x>")
		self.assertNotIsInstance(refused.exception, frappe.NameError)

	def test_a_code_carries_its_discounts_dates_and_customer(self):
		saved = self.save(
			code="zz-terms",
			starts_on=add_days(today(), -5),
			ends_on=add_days(today(), 5),
			eligibility="Specific Customers",
			customers=[{"customer": self.customer.name}],
		)

		def terms():
			return frappe.db.get_value(
				"Coupon Code", {"coupon_code": "ZZ-TERMS"}, ["valid_from", "valid_upto", "customer"]
			)

		self.assertEqual(
			tuple(map(str, terms())),
			(str(add_days(today(), -5)), str(add_days(today(), 5)), self.customer.name),
		)
		shop_discounts.change(
			saved["name"], ends_on=add_days(today(), 9), eligibility="Everyone", customers=[]
		)
		self.assertEqual((str(terms()[1]), terms()[2]), (str(add_days(today(), 9)), None))
		shop_discounts.change(saved["name"], enabled=0)
		self.assertLess(str(terms()[1]), today(), "a switched-off discount's code is refused at the till too")

	def direct_invoice(self, code: str):
		invoice = frappe.new_doc("Sales Invoice")
		invoice.update(
			{
				"company": frappe.db.get_single_value("Commera Settings", "company"),
				"customer": self.customer.name,
				"selling_price_list": self.price_list,
				"due_date": add_days(today(), 10),
				"coupon_code": self.get_coupon(code).name,
			}
		)
		invoice.append("items", {"item_code": self.shirt, "qty": 1, "warehouse": self.warehouse})
		with as_role("accountant"):
			invoice.insert()
			invoice.submit()
		return invoice

	def test_an_invoice_made_straight_at_the_desk_counts_the_use(self):
		saved = self.save(code="zz-invoiced", usage_limit=1)

		first = self.direct_invoice("ZZ-INVOICED")

		self.assertEqual(flt(first.net_total), flt(SHIRT_RATE * 0.9))
		self.assertEqual(shop_discounts.get_uses("ZZ-INVOICED"), 1)
		self.assertEqual(shop_discounts.get_counters(saved["name"])[0], 1)
		second = self.direct_invoice("ZZ-INVOICED")
		self.assertEqual(flt(second.net_total), flt(SHIRT_RATE), "the limit holds on invoices too")

	def test_a_cancelled_desk_invoice_gives_its_use_back(self):
		saved = self.save(code="zz-cancelled", usage_limit=1)
		invoice = self.direct_invoice("ZZ-CANCELLED")

		with as_role("head_accountant"):  # cancelling a booked invoice is the head accountant's
			invoice.cancel()

		self.assertEqual(shop_discounts.get_uses("ZZ-CANCELLED"), 0)
		self.assertEqual(shop_discounts.get_counters(saved["name"]), (0, 0, 0))
		again = self.direct_invoice("ZZ-CANCELLED")
		self.assertEqual(flt(again.net_total), flt(SHIRT_RATE * 0.9))

	def test_a_code_the_desk_cannot_use_says_why(self):
		self.save(code="zz-late", ends_on=add_days(today(), -1), starts_on=add_days(today(), -9))
		frappe.clear_messages()

		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-LATE").name)

		said = " ".join(str(message.get("message")) for message in frappe.get_message_log())
		self.assertIn("ZZ-LATE", said, "a refused code is not dropped in silence")
		self.assertFalse(order.custom_discount_codes)

	# role-check: ok the shop writes a shopper's cart itself, and the screen's delete is the act
	def test_a_discount_in_an_open_cart_can_still_be_deleted(self):
		saved = self.save(code="zz-in-cart")
		cart = self.create_quotation({self.shirt: 1}, codes=["ZZ-IN-CART"])
		self.assertLess(flt(cart.grand_total), flt(SHIRT_RATE))

		admin_discounts.delete_discount(saved["name"])

		cart.reload()
		self.assertEqual(flt(cart.grand_total), flt(SHIRT_RATE), "the cart is priced again without it")

	def test_an_order_page_reads_the_vat_after_the_discount(self):
		company = frappe.db.get_single_value("Commera Settings", "company")
		self.save(code="zz-vat-page")
		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-VAT-PAGE").name)
		order.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"description": "VAT 8.1% included",
				"account_head": frappe.db.get_value(
					"Account",
					{"company": company, "root_type": "Liability", "account_type": "", "is_group": 0},
				),
				"rate": 8.1,
				"included_in_print_rate": 1,
			},
		)
		with as_role("sales_manager"):
			order.save()

		shown = get_order_charge_lines(order.name, order.shipping_rule)["taxes"]

		self.assertEqual([row["amount"] for row in shown], [flt(flt(order.grand_total) * 8.1 / 108.1, 2)])

	def test_the_confirmation_reads_the_vat_after_the_discount(self):
		tax = frappe._dict(
			charge_type="On Net Total",
			tax_amount=8.1,
			tax_amount_after_discount_amount=7.29,
			included_in_print_rate=1,
			description="VAT 8.1%",
			account_head="VAT",
		)
		order = frappe._dict(
			taxes=[tax],
			items=[],
			doctype="Sales Order",
			discount_amount=0,
			is_rounded_total_disabled=lambda: True,
		)

		totals = get_order_totals(order, [{"amount": 90}], 90)

		self.assertEqual([row["amount"] for row in totals["included_taxes"]], [7.29])

	def test_a_code_too_long_is_refused_in_words_a_shop_owner_reads_and_nothing_is_written(self):
		rules = frappe.db.count("Pricing Rule")
		# Without a title, the code is the title of the rule, which the ERP refused first with its own message.
		for title in ("", "Summer"):
			with self.subTest(title=title):
				with self.assertRaisesRegex(frappe.ValidationError, "1 to 64"):
					self.save(title=title, code="A" * 300)
				self.assertEqual(frappe.db.count("Pricing Rule"), rules)
