# //// Neoffice — added file (no upstream equivalent)
"""Calls that Commera's code makes with Frappe 16 arguments or methods: Frappe 15, which the fleet runs, must answer
them as Frappe 16 does (see commera/frappe15.py)."""

import unittest

import frappe
from frappe.desk.doctype.todo.todo import ToDo
from frappe.tests import IntegrationTestCase

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16


class TestHasPermissionPrintLogs(IntegrationTestCase):
	"""The admin order screen asks `has_permission(…, print_logs=False)` for the shipping address: Frappe 15 refused the
	call, and the screen could not open any order."""

	def test_the_argument_is_taken_and_the_answer_is_the_same(self):
		self.assertTrue(
			frappe.permissions.has_permission("ToDo", ptype="read", user="Administrator", print_logs=False)
		)

	def test_a_user_without_the_right_gets_no(self):
		self.assertFalse(
			frappe.permissions.has_permission("ToDo", ptype="read", user="Guest", print_logs=False)
		)

	def test_a_refusal_prints_nothing_when_asked_not_to(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")
		printed = len(frappe.local.message_log)
		self.assertFalse(frappe.permissions.has_permission("ToDo", ptype="read", print_logs=False))
		self.assertEqual(len(frappe.local.message_log), printed)


class TestGuestMethodWithoutARateLimit(IntegrationTestCase):
	"""Frappe 16 marks a guest method left without a limit on purpose by `rate_limit=None`: on Frappe 15 the argument was
	refused when the module loaded, and every method of that module with it."""

	def test_the_mark_is_taken_and_the_method_is_open_on_its_http_methods_only(self):
		@frappe.whitelist(allow_guest=True, methods=["GET"], rate_limit=None)
		def unlimited():
			return "answered"

		self.addCleanup(forget_whitelisted, unlimited)
		self.assertIn(unlimited, frappe.guest_methods)
		self.assertNotIn("POST", frappe.allowed_http_methods_for_whitelisted_func[unlimited])
		self.assertEqual(unlimited(), "answered")

	def test_a_limit_given_there_is_refused(self):
		with self.assertRaises(TypeError):
			frappe.whitelist(allow_guest=True, rate_limit=5)


def forget_whitelisted(function):
	frappe.whitelisted.remove(function)
	frappe.guest_methods.remove(function)
	frappe.allowed_http_methods_for_whitelisted_func.pop(function)


class TestShippingRuleNetTotal(IntegrationTestCase):
	"""`StoreShippingRule.apply` reads the net total from `get_net_total`, which ERPNext 15's Shipping Rule lacks."""

	def test_the_net_total_is_the_documents_base_net_total(self):
		order = frappe._dict(base_net_total=125.5, apply_discount_on="Net Total", discount_amount=0)
		self.assertEqual(frappe.new_doc("Shipping Rule").get_net_total(order), 125.5)

	def test_a_rule_by_net_total_charges_the_amount_of_the_condition_the_total_falls_in(self):
		rule = frappe.new_doc("Shipping Rule")
		rule.calculate_based_on = "Net Total"
		rule.append("conditions", {"from_value": 0, "to_value": 100, "shipping_amount": 9})
		rule.append("conditions", {"from_value": 100, "to_value": 0, "shipping_amount": 5})
		self.assertEqual(
			rule.get_shipping_amount_from_rules(rule.get_net_total(frappe._dict(base_net_total=120))), 5
		)


class TestListFieldsAsDicts(IntegrationTestCase):
	"""The shim that takes query terms in `fields` turns Frappe 15's own way to ask for a function, a dict, into a query term."""

	def test_a_function_asked_for_as_a_dict_is_answered(self):
		rows = frappe.get_list(
			"DocType",
			fields=["module", {"COUNT": "name", "as": "total"}],
			group_by="module",
			order_by="total desc",
			limit=3,
		)

		self.assertTrue(rows)
		self.assertGreaterEqual(rows[0].total, rows[-1].total)

	def test_a_query_term_beside_a_dict_is_answered_too(self):
		from frappe.query_builder import DocType
		from frappe.query_builder.functions import Count

		table = DocType("DocType")
		rows = frappe.get_list(
			"DocType",
			fields=["module", {"MAX": "creation", "as": "last"}, Count(table.name).as_("total")],
			group_by="module",
			limit=3,
		)

		self.assertTrue(rows)
		self.assertIn("last", rows[0])
		self.assertIn("total", rows[0])


class Mixin:
	def said_by_the_mixin(self):
		return "mixed in"


class OtherMixin:
	def said_by_the_other(self):
		return "mixed in too"


class ToDoOnFrappe15(Mixin, ToDo):
	"""What an app declares for Frappe 15, beside the hook of Frappe 16 that names `Mixin`."""


@unittest.skipUnless(FRAPPE_15, "Frappe 16 mixes the classes in by itself")
class TestAClassMixedInTwice(IntegrationTestCase):
	"""The CRM extends Data Import by `extend_doctype_class` for Frappe 16 and by `override_doctype_class` for Frappe 15. Commera
	brings the first hook to Frappe 15: both played, and no Data Import could be read or saved (maintenance#4297)."""

	def controller(self, override, *mixins):
		from frappe.model.document import import_controller

		here = __name__ + "."
		hooks = {
			"override_doctype_class": {"ToDo": [here + override]} if override else {},
			"extend_doctype_class": {"ToDo": [here + mixin for mixin in mixins]},
		}
		with self.patch_hooks(hooks):
			return import_controller("ToDo")

	def test_a_class_its_app_already_mixed_in_is_not_added_again(self):
		self.assertIs(self.controller("ToDoOnFrappe15", "Mixin"), ToDoOnFrappe15)

	def test_the_class_of_another_app_is_still_added(self):
		controller = self.controller("ToDoOnFrappe15", "Mixin", "OtherMixin")
		self.assertTrue(issubclass(controller, ToDoOnFrappe15) and issubclass(controller, OtherMixin))

	def test_a_class_named_by_the_new_hook_alone_is_added(self):
		controller = self.controller(None, "Mixin")
		self.assertEqual(controller({"doctype": "ToDo"}).said_by_the_mixin(), "mixed in")
