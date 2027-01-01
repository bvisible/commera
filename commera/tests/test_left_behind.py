# //// Neoffice — added file (no upstream equivalent)
"""What a takeover leaves behind is named to the merchant in words: before it, and after it until it is settled."""

import ast
import inspect
import re
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user

from commera.api.admin import takeover as takeover_api
from commera.api.admin.home import get_home
from commera.api.admin.integrations import save_profile
from commera.api.admin.payments import get_payment_integration
from commera.commera_b2b import method_rules
from commera.platform.roles import COMMERA_ADMIN
from commera.shipping import collected, free_delivery, rule_services
from commera.shipping.pricing import get_enabled_services
from commera.tests.test_dashboard_refuses_the_others import acting_as
from commera.tests.test_free_delivery_kept import ShopWithRules
from commera.tests.test_offline_payments import make_payment_terms
from commera.tests.test_payment_migration import METHODS, QR_MODES, SECRET, PaymentMigrationCase
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import (
	coupons,
	left_behind,
	migration,
	payment_methods,
	preflight,
	takeover,
)

# The functions of payment_methods.py that answer a code by itself, and the name it is said under.
RETURNED = {"read_old_stripe": "old_keys", "find_missing": "to_enter"}
OWNER, CUSTOMER = "left-behind-owner@example.com", "left-behind-customer@example.com"
INCLUDED = migration.get_included_products
IN_PARTS = "On Account: paying in several instalments does not come over."
NO_ACCOUNT = "commera.commera_swiss_payments.gateway.TwintGateway.find_provider"


class Reading:
	"""What the merchant reads, as the shop's owner: never the System Manager."""

	def make_people(self):
		create_user(OWNER, COMMERA_ADMIN)
		create_user(CUSTOMER, "Customer")
		frappe.db.set_value("User", CUSTOMER, "user_type", "Website User")
		frappe.db.delete(migration.JOURNAL, {"name": ["!=", migration.RECORD]})
		frappe.local.lang = "en"

	def ask_before(self, awaited=True) -> list[dict]:
		with acting_as(OWNER), patch.object(takeover, "read_awaited", return_value=awaited):
			return takeover_api.get_left_behind()

	def ask_home(self) -> list[dict]:
		with acting_as(OWNER):
			return get_home()["left_behind"]

	def read(self, lines) -> list[str]:
		return [line["text"] for line in lines]


class LeftBehindCase(Reading, PaymentMigrationCase):
	def setUp(self):
		super().setUp()
		self.make_people()
		for target, name, value in (
			(migration, "get_included_products", ([], {})),
			(migration, "get_settings_not_carried", {}),
			(migration, "get_dead_measurement", None),
			(migration, "get_promise_no_rule_keeps", None),
			(migration, "get_journal", {}),
			(coupons, "find_not_taken", []),
		):
			self.enterContext(patch.object(target, name, return_value=value))

	def run_and_keep(self):
		report = self.run_step()
		left_behind.keep({"payments": report})
		return report

	def switch_on(self, slug):
		save_profile(get_payment_integration(slug), 1)


class TestTheWindowNamesWhatWillNotComeOver(LeftBehindCase):
	def test_each_way_to_pay_that_stays_off_or_has_no_equivalent_is_said_in_words(self):
		self.old_stripe(secret="sk_live_")
		self.old_way("PayPal ZZ", "PayPal Settings")
		self.old_way("Braintree ZZ", restrict_payment_methods="card")
		self.add_row(None, settlement="Transfer before shipping")

		with patch(QR_MODES, return_value=["ZZ Draft", "ZZ Wire"]):
			lines = self.ask_before()

		said = self.read(lines)
		for words in (
			"Stripe stays off until its keys are entered.",
			"PayPal stays off until its keys are entered.",
			"Transfer Before Shipping stays off until you choose the bank account that receives the money.",
			"Braintree ZZ has no equivalent here and does not come over.",
		):
			self.assertIn(words, said)
		to_do = {line["method"] for line in lines if line["to_do"]}
		self.assertEqual(to_do, {"stripe", "paypal", "transfer_before_shipping"})
		self.assertFalse(any(re.search(r"[a-z]_[a-z]", text) for text in said), said)

	def test_nothing_to_say_says_nothing(self):
		self.assertEqual(self.ask_before(), [])
		self.old_stripe()
		self.assertEqual(self.ask_before(awaited=False), [])

	def test_reading_it_changes_nothing_and_shows_no_key(self):
		self.old_stripe()
		self.old_invoice(introduction="ZZ words", age=18)

		answer = frappe.as_json(self.ask_before())

		self.assertNotIn(SECRET, answer)
		self.assertNotIn("sk_", answer)
		self.assertNotIn("pk_", answer)
		self.assertFalse(self.is_on("stripe") or self.is_on("on_account"))
		self.assertFalse(self.secret_of("stripe"))
		self.assertFalse(method_rules.read_method_rules(METHODS["on_account"][0])["minimum_age"])

	def test_the_window_says_what_the_takeover_then_does(self):
		self.need_swiss()
		self.old_stripe()
		self.old_way("PayPal ZZ", "PayPal Settings", payment_terms_template=self.terms)
		self.old_way("Twint ZZ", "Twint Bridge Settings", only_customer_group=self.group)
		self.old_way("Braintree ZZ")
		self.old_invoice(introduction="ZZ words")
		self.switch_on("wallee")
		self.old_way("Wallee ZZ", "Wallee Settings")

		with patch(NO_ACCOUNT, return_value=None):
			before = self.ask_before()
			self.run_and_keep()

		self.assertTrue(before)
		self.assertCountEqual(self.read(before), self.read(self.ask_home()))

	def test_a_method_already_on_here_is_said_to_keep_its_settings(self):
		self.switch_on("paypal")
		self.old_way("PayPal ZZ", "PayPal Settings")

		[line] = self.ask_before()

		self.assertEqual(line["text"], "PayPal is already on here and keeps the settings it has here.")
		self.assertFalse(line["to_do"])

	def make_plans(self):
		thirds = make_payment_terms("ZZ Three Parts", {30: 34, 60: 33, 90: 33})
		return [
			{"title": "ZZ Once", "payment_terms_template": self.terms},
			{"title": "ZZ Three times", "payment_terms_template": thirds},
		]

	def test_an_invoice_paid_in_several_parts_is_named(self):
		self.old_invoice(plans=self.make_plans())

		[line] = [line for line in self.ask_before() if line["text"] == IN_PARTS]
		self.assertFalse(line["to_do"])
		self.run_and_keep()
		self.assertIn(IN_PARTS, self.read(self.ask_home()))

	def test_one_paid_at_once_is_not(self):
		self.old_invoice(plans=[{"title": "ZZ Once", "payment_terms_template": self.terms}])

		self.assertNotIn(IN_PARTS, self.read(self.ask_before()))

	def test_plans_the_former_shop_did_not_offer_are_not_said(self):
		with patch.object(self, "old_way"):
			self.old_invoice(plans=self.make_plans())
		self.old_way("On Account ZZ", settlement="On account")

		self.assertFalse([text for text in self.read(self.ask_before()) if "instalments" in text])

	def test_who_may_pay_on_account_is_not_asked_once_chosen(self):
		self.old_invoice()
		self.assertIn("no customer can pay this way", self.read(self.ask_before())[0])

		method_rules.write_method_rules(METHODS["on_account"][0], {"customer_groups": [self.group]})
		self.assertEqual(self.ask_before(), [])

	def test_what_holds_no_product_back_is_not_even_read(self):
		"""With thousands of products, the warnings of the check made the merchant wait before a window that says none."""
		with (
			patch.object(migration, "get_included_products", new=INCLUDED),
			patch.object(preflight, "get_warnings", side_effect=AssertionError("read for nothing")),
		):
			self.ask_before()

	def test_a_customer_is_refused(self):
		for ask in (takeover_api.get_left_behind, get_home):
			with self.subTest(ask=ask.__name__), acting_as(CUSTOMER):
				self.assertRaises(frappe.PermissionError, ask)


class TestHomeSaysItUntilItIsSettled(LeftBehindCase):
	def test_a_method_left_off_leaves_the_list_once_it_is_on(self):
		self.add_row(None, settlement="Transfer before shipping", only_customer_group=self.group)
		with patch(QR_MODES, return_value=["ZZ Draft", "ZZ Wire"]):
			self.run_and_keep()

		[line] = self.ask_home()
		self.assertEqual((line["method"], line["tab"]), ("transfer_before_shipping", "payments"))
		self.assertTrue(line["to_do"] and line["can_settle"])

		self.switch_on("transfer_before_shipping")
		self.assertEqual(self.ask_home(), [])

	def test_the_webhook_secret_is_asked_until_it_is_typed_and_never_when_it_already_was(self):
		doctype = METHODS["stripe"][0]
		self.old_stripe()
		self.run_and_keep()

		[line] = self.ask_home()
		self.assertIn("does not tell the shop", line["text"])
		self.assertTrue(line["to_do"])

		settings = frappe.get_single(doctype)
		settings.webhook_secret = "whsec_ZZ_test_value"
		settings.save()
		self.assertEqual(self.ask_home(), [])
		self.assertEqual(payment_methods.run_payments({})["to_enter"], {})

	def test_only_the_system_manager_is_sent_to_type_the_keys_of_a_provider(self):
		self.old_way("PayPal ZZ", "PayPal Settings")
		self.run_and_keep()

		[line] = self.ask_home()
		self.assertTrue(line["to_do"])
		self.assertFalse(line["can_settle"])
		self.assertTrue(
			get_home()["left_behind"][0]["can_settle"]
		)  # role-check: ok the one who types the keys

	def test_an_invoice_needs_a_look_until_groups_are_chosen_and_no_rule_is_promised(self):
		doctype = METHODS["on_account"][0]
		self.old_invoice()
		self.run_and_keep()

		[line] = self.ask_home()
		self.assertEqual(
			line["text"],
			"On Account: no customer can pay this way, except a reseller, until you choose in its settings who may.",
		)
		method_rules.write_method_rules(doctype, {"customer_groups": [self.group]})
		self.assertEqual(self.ask_home(), [])

	def test_a_rule_commera_refused_is_said_without_the_words_of_the_error(self):
		self.old_invoice(age=18)
		write = method_rules.write_method_rules

		def refuse(doctype, rules):
			if "minimum_age" in rules:
				frappe.throw("ZZ inner words of the refusal")
			return write(doctype, rules)

		with patch.object(method_rules, "write_method_rules", side_effect=refuse):
			self.run_and_keep()

		said = self.read(self.ask_home())
		self.assertIn("On Account: the former shop's minimum age could not be kept. Enter it again.", said)
		self.assertNotIn("ZZ inner words", frappe.as_json(said))

		write(METHODS["on_account"][0], {"minimum_age": 18})
		self.assertFalse([text for text in self.read(self.ask_home()) if "minimum age" in text])

	def test_a_method_that_failed_is_said_without_its_error_until_it_is_on(self):
		self.old_way("PayPal ZZ", "PayPal Settings")
		with patch.object(payment_methods, "write_rules", side_effect=ValueError("ZZ secret words")):
			self.run_and_keep()

		[line] = self.ask_home()
		self.assertEqual(line["text"], "PayPal could not be brought over and stays off.")
		kept = frappe.get_all(migration.JOURNAL, filters={"name": ["!=", migration.RECORD]}, pluck="journal")
		self.assertNotIn("ZZ secret words", "".join(kept))
		self.switch_on("paypal")
		self.assertEqual(self.ask_home(), [])

	def test_two_accounts_of_one_method_are_said_once_by_its_name(self):
		for name in ("Stripe ZZ", "Stripe YY"):
			self.old_stripe(gateway=name)
		webshop = frappe.get_doc("Webshop Settings")
		for row in webshop.payment_methods:
			frappe.db.set_value(row.doctype, row.name, "restrict_payment_methods", "card")

		said = [text for text in self.read(self.ask_before()) if "cards and wallets" in text]

		self.assertEqual(len(said), 1)
		self.assertTrue(said[0].startswith("Stripe: "))

	def test_a_method_that_kept_its_settings_is_no_longer_said_to_be_on_once_it_is_off(self):
		self.switch_on("paypal")
		self.old_way("PayPal ZZ", "PayPal Settings")
		self.run_and_keep()
		self.assertTrue(self.ask_home())
		save_profile(get_payment_integration("paypal"), 0)
		self.assertEqual(self.ask_home(), [])

	def test_a_list_that_cannot_be_kept_or_read_stops_neither_the_takeover_nor_home(self):
		with (
			patch.object(migration, "check_ready"),
			patch.object(migration, "run_steps", return_value={"payments": {}}),
			patch.object(left_behind, "get_notes", side_effect=RuntimeError),
		):
			self.assertEqual(migration.run(), {"payments": {}})
		with patch.object(left_behind, "read_kept", side_effect=RuntimeError):
			self.assertEqual(self.ask_home(), [])


class TestEveryCodeHasItsSentence(LeftBehindCase):
	def get_codes(self) -> set[tuple[str, str]]:
		"""Each `name: code` payment_methods.py can say, read in its source; "*" for a name only known when it runs."""
		found = set()

		def add(name, value):
			if isinstance(value, ast.List | ast.Tuple | ast.IfExp):
				parts = [value.body, value.orelse] if isinstance(value, ast.IfExp) else value.elts
				for part in parts:
					add(name, part)
			elif isinstance(value, ast.Constant) and isinstance(value.value, str):
				found.add((name, value.value))

		for node in ast.walk(ast.parse(inspect.getsource(payment_methods))):
			if isinstance(node, ast.FunctionDef) and node.name in RETURNED:
				for each in ast.walk(node):
					if isinstance(each, ast.Return):
						add(RETURNED[node.name], each.value)
			elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
				target = node.targets[0]
				if getattr(target.value, "id", "") == "named":
					add(getattr(target.slice, "value", "*"), node.value)
			elif isinstance(node, ast.Return | ast.Assign) and node.value:
				for each in ast.walk(node.value):
					if isinstance(each, ast.Dict):
						for key, value in zip(each.keys, each.values, strict=True):
							if getattr(key, "value", None) in ("old_keys", "not_offered", "to_enter"):
								add(key.value, value)
			elif isinstance(node, ast.Call) and getattr(node.func, "id", "") == "name_it":
				add("", node.args[3])
		return found

	def test_each_code_of_the_payments_step(self):
		sentences = left_behind.get_sentences()
		codes = self.get_codes()
		self.assertLessEqual(
			{
				("to_enter", "api_keys"),
				("to_enter", "webhook_secret"),
				("to_enter", "provider_account"),
				("to_enter", "mode_of_payment"),
				("old_keys", "controller_missing"),
				("old_keys", "several_accounts"),
				("old_keys", "keys_mismatch"),
				("old_keys", "commera_keys_unchecked"),
				("not_offered", "no_equivalent"),
				("audience", "resellers_only"),
				("mode_of_payment", "not_a_qr_mode"),
				("", "no_equivalent"),
				("", "tile_restriction"),
				("", "checkout_display"),
			},
			codes,
		)
		# `named[fieldname] = …` names a field of an old row; an unmatched setting of the invoice names itself.
		fields = {
			(name, "no_equivalent") for name in (*payment_methods.FIELD_ROWS, "invoice_introduction_text")
		}
		refused = {(rule, "refused: ZZ") for rule in payment_methods.NO_RULE}
		for name, code in {pair for pair in codes if pair[0] != "*"} | fields | refused | {("failed", "ZZ")}:
			with self.subTest(name=name, code=code):
				self.assertIn(left_behind.get_code(name, code), sentences)

	def test_each_reason_a_product_stays_behind(self):
		reasons = set(preflight.BLOCKERS) - {"no_public_price"}  # that one alone does not hold a product back
		self.assertLessEqual(reasons, set(left_behind.get_sentences()))

	def test_a_code_nobody_wrote_a_sentence_for_is_still_said(self):
		left_behind.keep({"payments": {"to_enter": {"paypal": ["zz_new_code"]}, "not_carried": {}}})

		self.assertEqual(self.read(self.ask_home()), ["PayPal needs a look in its settings."])


class TestTheRestOfTheShop(Reading, MigrationCase):
	def setUp(self):
		super().setUp()
		self.make_people()
		# The site may hold websites that are offline: a takeover waits for them, which is not what is played here.
		self.enterContext(patch.object(migration, "get_shops_sold_offline", return_value=[]))
		self.set_old(
			guest_customer=None,
			default_product_sort="relevance",
			enable_field_filters=0,
			free_shipping_from=0,
		)
		for table in ("Website Filter Field", "Website Attribute"):
			if frappe.db.exists("DocType", table):
				frappe.db.delete(table, {"parent": "Webshop Settings"})
		frappe.db.set_single_value("Website Settings", "google_analytics_id", None)
		frappe.clear_document_cache("Website Settings", "Website Settings")

	def set_old(self, **values):
		for fieldname, value in values.items():
			frappe.db.set_single_value("Webshop Settings", fieldname, value)
		frappe.clear_document_cache("Webshop Settings", "Webshop Settings")

	def test_the_settings_with_no_place_here_are_said_before_and_after(self):
		self.set_old(guest_customer="ZZ Walk-in", default_product_sort="rating")
		frappe.db.set_single_value("Website Settings", "google_analytics_id", "UA-1234-1")
		frappe.clear_document_cache("Website Settings", "Website Settings")
		frappe.db.set_single_value("Analytics Settings", "ga4_measurement_id", None)
		expected = {
			"Each guest order gets a customer of its own, no longer the shared customer ZZ Walk-in.",
			"The order the former shop's product lists opened in does not come over.",
			"Google Analytics does not take the identifier UA-1234-1. Enter one that starts with G-.",
		}
		with patch.object(migration, "get_included_products", return_value=([], {})):
			self.assertLessEqual(expected, set(self.read(self.ask_before())))
			migration.save_journal({})
			for _run in range(2):  # a takeover stopped halfway is started again
				self.run_migration("settings")
				self.assertLessEqual(expected, set(self.read(self.ask_home())))

			frappe.db.set_single_value("Analytics Settings", "ga4_measurement_id", "G-ZZ00000000")
			for lines in (self.ask_home(), self.ask_before()):
				self.assertFalse([text for text in self.read(lines) if "Google" in text])

	def test_the_reviews_left_out_are_counted(self):
		for left_out, said in ((0, []), (3, ["missing: 3."])):
			with self.subTest(left_out=left_out):
				left_behind.write_kept({})
				left_behind.keep({"reviews": {"reviews": 1, "left_out": left_out, "wishes": 0}})
				self.assertEqual([text[-11:] for text in self.read(self.ask_home())], said)

	def test_a_filter_the_new_lists_have_too_is_not_called_lost(self):
		names = ["item_group", "brand", "zz_no_such_field"]
		with (
			patch.object(frappe, "get_all", side_effect=self.answer_filters(names)),
			patch.object(frappe.db, "exists", return_value=True),
		):
			left = migration.get_settings_not_carried({"enable_field_filters": 1})
		self.assertEqual(left["filter_fields"], ["zz_no_such_field"])

	def answer_filters(self, names):
		def answer(doctype, *args, **kwargs):
			return list(names) if doctype == "Website Filter Field" else []

		return answer

	def test_a_free_delivery_no_rule_gives_is_said_until_a_rule_gives_it(self):
		self.set_old(free_shipping_from=100)
		# The free deliveries of the site itself are asked about too (test_collected_in_store.py).
		self.enterContext(patch.object(collected, "get_unsaid", return_value=[]))
		with patch.object(free_delivery, "get_product_threshold", return_value=None):
			self.run_migration("shipping")
			[line] = self.ask_home()
		self.assertEqual((line["to_do"], line["tab"]), (True, "shipping"))
		self.assertIn("100", line["text"])
		with patch.object(free_delivery, "get_product_threshold", return_value=100):
			self.assertEqual(self.ask_home(), [])

	def test_a_free_delivery_that_a_rule_will_give_is_no_false_alarm_before(self):
		"""The delivery rules become options of the shop during the takeover: before it, none is offered yet."""
		self.set_old(free_shipping_from=100)
		seen = []

		def threshold(currency, offered=()):
			seen.append(list(offered))
			return None

		with (
			patch.object(free_delivery, "get_product_threshold", side_effect=threshold),
			patch(
				"commera.shipping.rule_services.get_rules_to_offer", return_value=[frappe._dict(name="ZZ")]
			),
			patch.object(migration, "get_included_products", return_value=([], {})),
		):
			self.ask_before()
		self.assertEqual(seen, [["ZZ"]])

	def test_a_product_left_out_is_named_until_it_has_its_page(self):
		self.publish(self.plain)
		frappe.db.set_value("Item", self.plain, {"disabled": 1, "item_name": "ZZ Old lamp"})
		included = migration.get_included_products([self.plain])
		self.assertEqual(included[1], {self.plain: ["not_for_sale"]})

		with patch.object(migration, "get_included_products", return_value=included):
			before = self.read(self.ask_before())
			self.run_migration("products")
		said = "Not brought over, because an article is disabled or not for sale: ZZ Old lamp."
		self.assertIn(said, before)
		self.assertIn(said, self.read(self.ask_home()))

		frappe.db.set_value("Item", self.plain, "disabled", 0)
		migration.run_steps(["products"], codes=[self.plain])
		self.assertTrue(self.get_pages(self.plain))
		self.assertNotIn(said, self.read(self.ask_home()))

	def test_a_product_deleted_since_is_no_longer_named(self):
		left_behind.write_kept({"products": [{"code": "not_for_sale", "products": ["ZZ deleted since"]}]})
		self.assertEqual(self.ask_home(), [])

	def test_undoing_the_takeover_forgets_what_it_said(self):
		self.set_old(guest_customer="ZZ Walk-in")
		self.run_migration("settings")
		self.assertTrue(self.ask_home())

		migration.rollback(["settings"])

		self.assertEqual(self.ask_home(), [])

	def test_a_shop_already_taken_over_is_told_too(self):
		from commera.patches import name_what_the_takeover_left as patch_module

		self.set_old(guest_customer="ZZ Walk-in")
		named = {"to_enter": {"paypal": ["api_keys"]}, "not_carried": {}}
		with patch.object(migration, "get_included_products", return_value=([], {})):
			patch_module.execute()
			self.assertEqual(self.ask_home(), [])  # never taken over: nothing to say
			migration.save_journal({"settings": {}, "payments": {"named": named, "kept": ["wallee"]}})
			frappe.db.set_global(takeover.PROGRESS, takeover.DONE)
			patch_module.execute()

		said = self.read(self.ask_home())
		self.assertIn("PayPal stays off until its keys are entered.", said)
		self.assertTrue([text for text in said if "ZZ Walk-in" in text])
		self.assertFalse([text for text in said if "already on" in text])


class TestARuleAboutToBeOffered(ShopWithRules):
	def test_it_counts_for_the_free_delivery_the_window_foresees(self):
		rule = self.make_free_from(92.5)
		frappe.db.delete(rule_services.SERVICE, {"custom_shipping_rule": rule})
		get_enabled_services.clear_cache()

		offered = [each.name for each in rule_services.get_rules_to_offer()]

		self.assertIn(rule, offered)
		self.assertIsNone(free_delivery.get_product_threshold(self.currency))
		self.assertEqual(free_delivery.get_product_threshold(self.currency, [rule]), 100)
