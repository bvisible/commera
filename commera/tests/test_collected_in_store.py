# //// Neoffice — added file (no upstream equivalent)
"""A free Shipping Rule of the ERP whose buyers come to the shop: a pickup place, never a delivery that announces a parcel."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

from commera.api.admin import neo_delivery_options as options_api
from commera.api.admin import takeover as takeover_api
from commera.api.admin.delivery_options import (
	delete_delivery_option,
	get_delivery_options,
	save_delivery_option_rules,
	toggle_delivery_option,
)
from commera.api.admin.home import has_shipping
from commera.checkout.delivery import get_cart_shipping_options, is_delivery_unavailable
from commera.commera_b2b.method_rules import GROUPS_FIELD
from commera.commera_b2b.partner_api.access import ApiError
from commera.commera_b2b.partner_api.orders import choose_delivery
from commera.pickup_places import describe_place
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk.checkout import list_pickup_locations
from commera.shipping import collected
from commera.shipping.pricing import get_enabled_services
from commera.shipping.rule_services import ensure_rule_service
from commera.tests.test_dashboard_refuses_the_others import acting_as
from commera.tests.test_shipping_rule_services import (
	RuleServiceTestCase,
	band,
	get_company,
	get_service,
	make_rule,
)
from commera.webshop_catalog import left_behind, migration, takeover

MERCHANT, CUSTOMER = "collected-merchant@example.com", "collected-customer@example.com"
TEXT = "Come and get it at the counter."
SETTINGS = "Commera Settings"


class CollectedCase(RuleServiceTestCase):
	def setUp(self):
		# The former shop's own field, which a site that never had that shop lacks.
		if not frappe.get_meta("Shipping Rule").has_field("description"):
			create_custom_field(
				"Shipping Rule",
				{"fieldname": "description", "label": "Description", "fieldtype": "Small Text"},
			)
		super().setUp()
		create_user(MERCHANT, COMMERA_ADMIN)
		create_user(CUSTOMER, "Customer")
		frappe.db.set_value("User", CUSTOMER, "user_type", "Website User")
		self.set_pickup(0)
		self.addCleanup(frappe.clear_document_cache, SETTINGS, SETTINGS)
		collected.write_answers({})
		collected.write_record(collected.COLLECTED, {})
		self.place = self.make_place()
		self.company_address = self.give_address("Company", get_company(), "Billing", "Rue du Test 7")
		self.enterContext(patch.object(collected, "find_company_address", return_value=self.company_address))

	def set_pickup(self, enabled: int):
		frappe.db.set_single_value(SETTINGS, "store_pickup_enabled", enabled)
		frappe.clear_document_cache(SETTINGS, SETTINGS)

	def make_place(self, **fields) -> str:
		name = f"ZZ Counter {frappe.generate_hash(length=6)}"
		return self.insert(
			{"doctype": "Warehouse", "warehouse_name": name, "company": get_company(), **fields}
		)

	def make_free_rule(self, **fields):
		rule = make_rule("Fixed", shipping_amount=0, description=TEXT, **fields)
		get_enabled_services.clear_cache()
		return rule

	def keep_to_a_group(self, rule):
		option = frappe.get_doc("Shipping Service", get_service(rule).name)
		group = frappe.db.get_value("Customer Group", {"is_group": 0})
		option.append(GROUPS_FIELD, {"customer_group": group})
		option.save(ignore_permissions=True)

	def read_option(self, rule) -> dict:
		return frappe.db.get_value(
			"Shipping Service",
			{"custom_shipping_rule": rule.name},
			["name", "enabled", collected.PLACE],
			as_dict=True,
		)

	def offered(self) -> set:
		return {service["name"] for service in get_enabled_services()}

	def said_at_checkout(self) -> dict | None:
		return next((place for place in list_pickup_locations() if place["id"] == self.place), None)

	def give_address(self, doctype: str, name: str, address_type: str, line: str) -> str:
		return self.insert(
			{
				"doctype": "Address",
				"address_title": f"ZZ {address_type} {frappe.generate_hash(length=6)}",
				"address_type": address_type,
				"address_line1": line,
				"city": "Sion",
				"country": "Switzerland",
				"pincode": "1950",
				"links": [{"link_doctype": doctype, "link_name": name}],
			}
		)

	def read_line(self, rule) -> dict:
		"""The option as Settings > Delivery lists it."""
		name = get_service(rule).name
		with acting_as(MERCHANT):
			return next(row for row in get_delivery_options()["options"] if row["name"] == name)

	def say(self, rule, place: str | None, user: str = MERCHANT) -> dict:
		with acting_as(user):
			return options_api.save_delivery_option_collection(get_service(rule).name, place)


class TestWhichDeliveriesAreAskedAbout(CollectedCase):
	def test_only_those_that_cost_nothing_to_any_cart(self):
		for expected, rule in (
			(True, self.make_free_rule()),
			(True, make_rule(conditions=[band(0, 0, 0)])),
			(False, make_rule("Fixed", shipping_amount=9)),
			(False, make_rule(conditions=[band(100, 100000, 0)])),
			(False, make_rule(conditions=[band(0, 99.99, 9), band(100, 0, 0)])),
		):
			with self.subTest(based_on=rule.calculate_based_on, bands=len(rule.conditions)):
				self.assertEqual(collected.is_always_free(rule), expected)
				with acting_as(MERCHANT):
					asked = options_api.get_delivery_option_collection(get_service(rule).name)
				self.assertEqual(asked["is_asked"], expected)

	def test_a_paid_option_is_never_turned_into_a_pickup(self):
		rule = make_rule("Fixed", shipping_amount=9)
		with self.assertRaisesRegex(frappe.ValidationError, "has a price"):
			self.say(rule, self.place)
		self.assertTrue(get_service(rule).enabled)

	def test_an_option_without_an_erp_rule_of_its_own_is_not(self):
		"""The store's own rule would go on shipping its parcels for free."""
		option = self.insert({"doctype": "Shipping Service", "title": "ZZ By hand", "enabled": 1})
		with acting_as(MERCHANT):
			self.assertFalse(options_api.get_delivery_option_collection(option)["is_asked"])

	def test_nothing_is_shown_as_said_before_the_merchant_says_it(self):
		rule = self.make_free_rule()
		with acting_as(MERCHANT):
			asked = options_api.get_delivery_option_collection(get_service(rule).name)
		self.assertIsNone(asked["place"])
		self.assertEqual(self.say(rule, None)["place"], "")


class TestTheMerchantSaysThatTheBuyersCome(CollectedCase):
	def test_the_option_is_offered_no_more_and_its_place_takes_pickups(self):
		rule = self.make_free_rule()
		name = get_service(rule).name
		self.assertIn(name, self.offered())
		self.assertIsNone(self.said_at_checkout())

		answer = self.say(rule, self.place)

		self.assertEqual(answer["place"], self.place)
		self.assertNotIn(name, self.offered())
		place = self.said_at_checkout()
		self.assertIn("Rue du Test 7", " ".join(place["lines"]))
		self.assertEqual(place["instructions"], TEXT)
		self.assertEqual(
			self.read_line(rule)["collected_at"],
			frappe.db.get_value("Warehouse", self.place, "warehouse_name"),
		)

	def test_the_company_keeps_an_address_of_its_own(self):
		self.say(self.make_free_rule(), self.place)
		address = frappe.get_all(
			"Dynamic Link",
			{"link_doctype": "Warehouse", "link_name": self.place, "parenttype": "Address"},
			pluck="parent",
		)
		self.assertEqual(len(address), 1)
		self.assertNotEqual(address[0], self.company_address)
		self.assertEqual(frappe.db.get_value("Address", self.company_address, "address_type"), "Billing")
		# Under the company's name, two places would read the same.
		self.assertEqual(
			self.said_at_checkout()["title"], frappe.db.get_value("Warehouse", self.place, "warehouse_name")
		)

	def test_the_buyers_are_sent_to_the_place_s_own_address_when_it_has_one(self):
		self.give_address("Warehouse", self.place, "Warehouse", "Rue du Comptoir 3")
		without = self.make_place()
		places = {place["value"]: place for place in collected.get_places(get_company())}
		self.assertIn("Rue du Comptoir 3", places[self.place]["address"])
		self.assertIn("Rue du Test 7", places[without]["address"])

		self.say(self.make_free_rule(), self.place)

		said = self.said_at_checkout()
		self.assertIn("Rue du Comptoir 3", " ".join(said["lines"]))
		self.assertEqual(said["title"], frappe.db.get_value("Warehouse", self.place, "warehouse_name"))

	def test_an_option_kept_to_some_buyers_is_not_opened_to_all_unseen(self):
		rule = self.make_free_rule()
		self.keep_to_a_group(rule)

		with self.assertRaisesRegex(frappe.ValidationError, "open to everyone"):
			self.say(rule, self.place)

		self.assertTrue(self.read_option(rule).enabled)
		self.assertFalse(frappe.db.get_value("Warehouse", self.place, "custom_store_pickup"))

	def test_a_window_left_open_does_not_keep_a_pickup_to_some(self):
		rule = self.make_free_rule()
		self.say(rule, self.place)
		group = frappe.db.get_value("Customer Group", {"is_group": 0})
		with acting_as(MERCHANT), self.assertRaisesRegex(frappe.ValidationError, "open to everyone"):
			save_delivery_option_rules(get_service(rule).name, {"customer_groups": [group]})

	def test_a_place_closed_since_is_said_and_opens_again(self):
		rule = self.make_free_rule()
		self.assertTrue(self.say(rule, self.place)["takes_pickups"])
		close = {
			"the place": lambda: frappe.db.set_value("Warehouse", self.place, "custom_store_pickup", 0),
			"the shop's switch": lambda: self.set_pickup(0),
		}
		for what, closes in close.items():
			with self.subTest(closed=what):
				closes()
				self.assertEqual(self.read_line(rule)["takes_pickups"], False)
				with acting_as(MERCHANT):
					read = options_api.get_delivery_option_collection(get_service(rule).name)
				self.assertEqual((read["place"], read["takes_pickups"]), (self.place, False))

				self.assertTrue(self.say(rule, self.place)["takes_pickups"])
				self.assertIsNotNone(self.said_at_checkout())

	def test_a_place_left_open_is_said(self):
		rule, other = self.make_free_rule(), self.make_place()
		name = frappe.db.get_value("Warehouse", self.place, "warehouse_name")
		self.assertIsNone(self.say(rule, self.place)["left_open"])
		self.assertIsNone(self.say(rule, self.place)["left_open"], "it was not left")
		self.assertEqual(self.say(rule, other)["left_open"], name)

		self.say(rule, self.place)
		self.assertEqual(self.say(rule, None)["left_open"], name)

		self.say(rule, self.place)
		frappe.db.set_value("Warehouse", self.place, "custom_store_pickup", 0)
		self.assertIsNone(self.say(rule, None)["left_open"])

	def test_what_the_merchant_wrote_of_the_place_stays(self):
		frappe.db.set_value("Warehouse", self.place, "commera_pickup_instructions", "Ring twice.")
		self.say(self.make_free_rule(), self.place)
		self.assertEqual(self.said_at_checkout()["instructions"], "Ring twice.")

	def test_neither_the_switch_nor_the_rule_brings_the_delivery_back(self):
		rule = self.make_free_rule()
		self.say(rule, self.place)
		name = get_service(rule).name

		with acting_as(MERCHANT), self.assertRaisesRegex(frappe.ValidationError, "collected in store"):
			toggle_delivery_option(name, 1)
		for disabled in (1, 0):
			rule.disabled = disabled
			rule.save(ignore_permissions=True)
		self.assertFalse(self.read_option(rule).enabled)

	def test_delivered_after_all_it_is_offered_again_and_the_place_stays(self):
		rule = self.make_free_rule()
		self.say(rule, self.place)

		answer = self.say(rule, None)

		self.assertEqual(answer["place"], "")
		self.assertIn(get_service(rule).name, self.offered())
		self.assertIsNotNone(self.said_at_checkout())

	def test_a_place_nobody_could_find_is_refused_before_anything_changes(self):
		rule = self.make_free_rule()
		with (
			patch.object(collected, "find_company_address", return_value=None),
			self.assertRaisesRegex(frappe.ValidationError, "has no address"),
		):
			self.say(rule, self.place)
		for wrong in (self.make_place(disabled=1), self.make_place(is_group=1), "ZZ Nowhere"):
			with self.subTest(place=wrong), self.assertRaises(frappe.ValidationError):
				self.say(rule, wrong)
		self.assertTrue(self.read_option(rule).enabled)
		self.assertFalse(frappe.db.get_value("Warehouse", self.place, "custom_store_pickup"))

	def test_only_who_runs_the_shop_says_it(self):
		rule = self.make_free_rule()
		for user in (CUSTOMER, "Guest"):
			with self.subTest(user=user):
				with self.assertRaises(frappe.PermissionError):
					self.say(rule, self.place, user)
				with acting_as(user), self.assertRaises(frappe.PermissionError):
					options_api.get_delivery_option_collection(get_service(rule).name)
				with acting_as(user), self.assertRaises(frappe.PermissionError):
					takeover_api.get_free_deliveries()


class TestTheRuleSaysHowItsGoodsGo(CollectedCase):
	"""« Delivery mode », on the Shipping Rule: a field of the Neoffice theme."""

	def setUp(self):
		super().setUp()
		if not frappe.get_meta("Shipping Rule").has_field(collected.MODE):
			self.skipTest("the theme is not installed here")
		self.rule = self.make_free_rule()

	def propose(self, mode: str | None, places: list[str]) -> str | None:
		frappe.db.set_value("Shipping Rule", self.rule.name, collected.MODE, mode)
		return collected.get_question(self.rule, [{"value": place} for place in places])["answer"]

	def test_it_answers_for_a_delivery_and_names_a_place_only_without_a_doubt(self):
		other = self.make_place()
		both = [other, self.place]
		self.assertIsNone(self.propose(None, both))
		for mode in collected.SENT:
			self.assertEqual(self.propose(mode, both), "")
		self.assertIsNone(self.propose(collected.PICKUP, both), "two places, none takes pickups")
		self.assertEqual(self.propose(collected.PICKUP, [other]), other)

		frappe.db.set_value("Warehouse", self.place, "custom_store_pickup", 1)
		self.assertEqual(self.propose(collected.PICKUP, both), self.place)

		collected.write_answers({self.rule.name: ""})
		self.assertEqual(self.propose(collected.PICKUP, both), "", "the merchant said it")

	def test_home_asks_nothing_of_a_rule_said_to_be_delivered(self):
		option = get_service(self.rule).name
		self.assertIn(option, collected.get_unsaid())
		for mode, asked in ((collected.PICKUP, True), (collected.SENT[0], False)):
			with self.subTest(mode=mode):
				self.propose(mode, [])
				self.assertEqual(option in collected.get_unsaid(), asked)
		with acting_as(MERCHANT):
			self.assertEqual(options_api.get_delivery_option_collection(option)["place"], "")

	def test_a_place_that_could_not_be_opened_is_asked_about_again_whatever_the_erp_says(self):
		"""The takeover left the option a delivery: nothing but an error log told it."""
		option = get_service(self.rule).name
		collected.write_answers({self.rule.name: self.place})
		for mode in (None, *collected.SENT):
			with self.subTest(mode=mode):
				self.propose(mode, [])
				self.assertIn(option, collected.get_unsaid())
				self.assertTrue(self.read_line(self.rule)["awaits_place"])
				with acting_as(MERCHANT):
					self.assertIsNone(options_api.get_delivery_option_collection(option)["place"])

	def test_the_settings_ask_for_the_place_of_a_rule_whose_buyers_come(self):
		self.assertFalse(self.read_line(self.rule)["awaits_place"])
		self.propose(collected.PICKUP, [])
		for answer in (self.place, None):
			collected.write_answers({})
			self.say(self.rule, answer)
			self.assertFalse(self.read_line(self.rule)["awaits_place"])
		collected.write_answers({})
		self.assertTrue(self.read_line(self.rule)["awaits_place"])
		self.rule.reload()
		self.rule.shipping_amount = 9
		self.rule.save(ignore_permissions=True)
		self.assertFalse(self.read_line(self.rule)["awaits_place"], "it has a price")


class TestAShopThatOnlyHandsOverInStore(CollectedCase):
	def test_no_parcel_leaves_for_free_without_a_delivery(self):  # role-check: ok the shop writes the cart
		rule = self.make_free_rule()
		self.say(rule, self.place)
		cart = self.make_quotation()

		self.assertTrue(collected.only_collects())
		self.assertTrue(is_delivery_unavailable(cart))
		self.assertEqual(get_cart_shipping_options(cart), {"options": [], "unavailable": True})

		cart.custom_is_store_pickup = 1
		self.assertFalse(is_delivery_unavailable(cart))

	def test_a_resellers_program_is_told_what_the_option_is(self):  # role-check: ok the shop writes the cart
		"""« The shop does not deliver this order to this address » sent the reseller after an address that was right."""
		rule = self.make_free_rule()
		self.say(rule, self.place)
		cart = self.make_quotation()
		for wanted, code in ((get_service(rule).name, "delivery_option_unknown"), (None, "not_deliverable")):
			with self.subTest(wanted=wanted), self.assertRaises(ApiError) as refused:
				choose_delivery(cart, {"delivery_option": wanted})
			self.assertEqual(refused.exception.code, code)
			self.assertEqual("collected in store" in refused.exception.message, bool(wanted))

	def test_tidied_away_the_option_or_its_rule_bring_no_free_parcel_back(self):
		rule, other = self.make_free_rule(), self.make_free_rule()
		self.say(rule, self.place)
		self.say(other, self.place)
		rule.delete(ignore_permissions=True)
		with acting_as(MERCHANT):
			delete_delivery_option(get_service(other).name)
		self.assertTrue(collected.only_collects())

		# Anything saved in the ERP makes the option again: it is the same pickup.
		other.save(ignore_permissions=True)
		get_enabled_services.clear_cache()
		option = self.read_option(other)
		self.assertEqual((option.enabled, option[collected.PLACE]), (0, self.place))
		self.assertTrue(collected.only_collects())

		self.say(other, None)
		self.assertIn(option.name, self.offered())

	def test_a_rule_keeps_what_was_said_of_it_under_another_name(self):
		sent, rule = self.make_free_rule(), self.make_free_rule()
		self.say(sent, None)
		self.say(rule, self.place)
		for name in (sent.name, rule.name):
			frappe.rename_doc("Shipping Rule", name, f"{name} renamed", force=True)
		self.assertEqual(
			collected.read_record(),
			{
				collected.SAID: {f"{sent.name} renamed": "", f"{rule.name} renamed": self.place},
				collected.COLLECTED: {f"{rule.name} renamed": self.place},
			},
		)

	def test_home_says_it_when_no_place_takes_the_buyers_of_such_a_shop(self):
		self.say(self.make_free_rule(), self.place)
		self.assertTrue(has_shipping(frappe.get_doc(SETTINGS)), "it has no delivery to set up")
		left_behind.write_kept({})
		self.assertEqual(left_behind.get_lines(), [])

		frappe.db.set_value("Warehouse", {"custom_store_pickup": 1}, "custom_store_pickup", 0)

		with acting_as(MERCHANT):
			line = left_behind.get_lines()[0]
		self.assertEqual((line["tab"], line["to_do"], line["can_settle"]), ("pickup", True, True))

	def test_beside_a_delivery_or_without_any_pickup_nothing_changes(self):
		self.assertFalse(collected.only_collects(), "a shop that never set a delivery")
		self.say(self.make_free_rule(), self.place)
		make_rule("Fixed", shipping_amount=9)
		get_enabled_services.clear_cache()
		self.assertFalse(collected.only_collects())


class TestTheTakeoverAsksFirst(CollectedCase):
	"""The former shop's rules have no option yet: Commera's hooks sleep until the takeover."""

	def setUp(self):
		super().setUp()
		self.enterContext(patch.object(migration, "get_promise_no_rule_keeps", return_value=None))
		self.enterContext(patch.object(takeover, "read_awaited", return_value=True))
		with patch("commera.shipping.rule_services.ensure_rule_service"):
			self.rule = self.make_free_rule()
			self.paid = make_rule("Fixed", shipping_amount=9)
		self.journal = {}
		frappe.local.lang = "en"

	def ask(self) -> dict:
		with acting_as(MERCHANT):
			questions = takeover_api.get_free_deliveries()
		self.assertNotIn(self.paid.name, [question["rule"] for question in questions])
		return next(question for question in questions if question["rule"] == self.rule.name)

	def start(self, place):
		with acting_as(MERCHANT):
			rules = [question["rule"] for question in takeover_api.get_free_deliveries()]
			answers = {rule: "" for rule in rules} | {self.rule.name: place}
			with patch.object(migration, "check_ready"), patch.object(takeover, "start"):
				takeover_api.start_takeover(frappe.as_json(answers))

	def run_step(self) -> dict:
		report = migration.run_shipping(self.journal, [], {})
		get_enabled_services.clear_cache()
		left_behind.write_kept({})
		left_behind.keep({"shipping": report})
		return report

	def read_home(self) -> list[str]:
		with acting_as(MERCHANT):
			return [line["text"] for line in left_behind.get_lines() if self.rule.label in line["text"]]

	def test_the_answer_makes_a_pickup_and_the_way_back_gives_everything_back(self):
		question = self.ask()
		self.assertEqual((question["text"], question["answer"]), (TEXT, None))
		self.assertIn(self.place, [place["value"] for place in question["places"]])

		self.start(self.place)
		self.assertEqual(self.ask()["answer"], self.place, "kept for the next try")
		self.run_step()

		option = self.read_option(self.rule)
		self.assertEqual((option.enabled, option[collected.PLACE]), (0, self.place))
		self.assertTrue(self.read_option(self.paid).enabled)
		self.assertIsNotNone(self.said_at_checkout())
		self.assertEqual(self.read_home(), [])

		migration.undo_shipping(self.journal)
		self.assertIsNone(self.read_option(self.rule))
		self.assertIsNone(self.said_at_checkout())
		self.assertFalse(frappe.db.get_single_value(SETTINGS, "store_pickup_enabled"))
		self.assertFalse(
			frappe.db.exists("Dynamic Link", {"link_doctype": "Warehouse", "link_name": self.place})
		)
		kept = ["custom_store_pickup", "commera_pickup_instructions"]
		self.assertFalse(any(frappe.db.get_value("Warehouse", self.place, kept)))

	def test_a_place_open_before_stays_open_after_the_way_back(self):
		self.set_pickup(1)
		frappe.db.set_value("Warehouse", self.place, "custom_store_pickup", 1)
		self.start(self.place)
		self.run_step()

		migration.undo_shipping(self.journal)

		self.assertTrue(frappe.db.get_value("Warehouse", self.place, "custom_store_pickup"))
		self.assertTrue(frappe.db.get_single_value(SETTINGS, "store_pickup_enabled"))

	def test_an_order_to_collect_keeps_its_address_after_the_way_back(self):
		self.start(self.place)
		self.run_step()
		order = frappe.new_doc("Sales Order")
		order.update({"custom_store": self.place, "custom_is_store_pickup": 1, "docstatus": 1})
		order.name = f"ZZ-{frappe.generate_hash(length=8)}"
		order.db_insert()

		migration.undo_shipping(self.journal)

		self.assertIsNone(self.said_at_checkout())
		place = describe_place(self.place)
		self.assertIn("Rue du Test 7", " ".join(place["lines"]))
		self.assertEqual(place["instructions"], TEXT)

	def test_an_option_the_shop_had_already_is_asked_about_and_given_back(self):
		"""Its rule was saved after Commera came, or took back the option an older rule had left."""
		ensure_rule_service(self.rule)
		get_enabled_services.clear_cache()
		self.assertIsNone(self.ask()["answer"])

		self.start(self.place)
		self.run_step()
		self.assertEqual(self.read_option(self.rule)[collected.PLACE], self.place)
		self.assertNotIn(self.read_option(self.rule).name, self.journal["shipping"]["created"])

		# Moved to another place meanwhile, it comes back all the same.
		self.say(self.rule, self.make_place())
		migration.undo_shipping(self.journal)
		option = self.read_option(self.rule)
		self.assertEqual((option.enabled, option[collected.PLACE]), (1, None))

	def test_the_way_back_forgets_an_option_tidied_away_since(self):
		self.start(self.place)
		self.run_step()
		frappe.delete_doc("Shipping Service", self.read_option(self.rule).name, ignore_permissions=True)

		migration.undo_shipping(self.journal)

		self.assertNotIn(self.rule.name, collected.read_record()[collected.COLLECTED])
		self.assertEqual(self.ask()["answer"], self.place, "proposed again at the next takeover")

	def test_an_address_the_erp_names_by_now_does_not_stop_the_way_back(self):
		self.start(self.place)
		self.run_step()
		with patch.object(frappe, "delete_doc", side_effect=frappe.LinkExistsError):
			collected.close_places(self.journal["shipping"]["places"], [])
		self.assertIsNone(self.said_at_checkout())

	def test_a_place_for_an_option_kept_to_some_is_refused_before_the_takeover(self):
		ensure_rule_service(self.rule)
		self.keep_to_a_group(self.rule)
		with self.assertRaisesRegex(frappe.ValidationError, "open to everyone"):
			self.start(self.place)

	def test_a_second_try_keeps_what_was_said_the_first_time(self):
		collected.write_answers({"ZZ earlier rule": ""})
		self.start(self.place)
		self.assertEqual(collected.read_answers()["ZZ earlier rule"], "")

	def test_said_to_be_sent_it_is_a_delivery_and_is_not_asked_about_again(self):
		self.start("")
		self.run_step()
		self.assertTrue(self.read_option(self.rule).enabled)
		self.assertEqual(self.read_home(), [])

	def test_nobody_asked_home_asks_until_the_merchant_says_it(self):
		self.run_step()
		self.assertEqual(len(self.read_home()), 1)

		self.say(self.rule, None)
		self.assertEqual(self.read_home(), [])

		collected.write_answers({})
		self.assertEqual(len(self.read_home()), 1)
		self.say(self.rule, self.place)
		self.assertEqual(self.read_home(), [])

	def test_a_place_closed_meanwhile_does_not_stop_the_takeover(self):
		self.start(self.place)
		frappe.db.set_value("Warehouse", self.place, "disabled", 1)

		self.run_step()

		self.assertTrue(self.read_option(self.rule).enabled)
		self.assertEqual(len(self.read_home()), 1)

	def test_a_question_left_open_or_a_place_that_is_none_starts_nothing(self):
		with patch.object(takeover, "start") as start, patch.object(migration, "check_ready"):
			for answers in ({}, {self.rule.name: "ZZ Nowhere"}):
				with (
					self.subTest(answers=answers),
					acting_as(MERCHANT),
					self.assertRaises(frappe.ValidationError),
				):
					takeover_api.start_takeover(answers)
			start.assert_not_called()
		self.assertEqual(collected.read_answers(), {})
