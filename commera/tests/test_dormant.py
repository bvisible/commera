# //// Neoffice — added file (no upstream equivalent)
import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.modules import patch_handler
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request

from commera import dormant, frappe15
from commera.tests.shop_support import use_shop

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16
# A site whose webshop was never taken over keeps its own not-found page (test_webshop_takeover.py).
TAKEN_OVER = patch("commera.webshop_catalog.takeover.is_awaited", return_value=False)


@contextmanager
def site_config(value):
	"""Run with `commera_active` set to `value` in this process's view of the site_config."""
	before = frappe.local.conf.get(dormant.ACTIVE_KEY)
	frappe.local.conf[dormant.ACTIVE_KEY] = value
	try:
		yield
	finally:
		frappe.local.conf[dormant.ACTIVE_KEY] = before


def load_hooks(app=None):
	# Frappe 15 remembers the loader's answer for the length of a request.
	getattr(frappe.local, "request_cache", {}).clear()
	return frappe._load_app_hooks(app)


def hooks_of_other_apps():
	hooks = {}
	for app in frappe.get_installed_apps(_ensure_on_bench=True):
		if app != dormant.APP:
			for key, value in load_hooks(app).items():
				frappe.append_hook(hooks, key, value)
	return hooks


class RecordingRow(frappe._dict):
	"""An item row that remembers every write."""

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		object.__setattr__(self, "writes", [])

	def __setitem__(self, key, value):
		self.writes.append((key, value))
		super().__setitem__(key, value)

	__setattr__ = __setitem__


class TestDormantSite(IntegrationTestCase):
	def assert_reads_nothing_of_commera(self):
		others = hooks_of_other_apps()
		asleep = load_hooks()
		for key in (set(asleep) | set(others)) - dormant.ALWAYS_VISIBLE:
			self.assertEqual(asleep.get(key), others.get(key), key)

	def test_a_sleeping_site_reads_the_hooks_of_the_other_apps_and_nothing_of_commera(self):
		with site_config(1):
			self.assertTrue(set(load_hooks(dormant.APP)) - dormant.ALWAYS_VISIBLE)
		with site_config(0):
			self.assert_reads_nothing_of_commera()

	def test_an_absent_key_sleeps_too(self):
		with site_config(None):
			self.assert_reads_nothing_of_commera()

	def test_an_active_site_reads_the_hooks_of_commera(self):
		with site_config(1):
			hooks = load_hooks()
		self.assertIn(
			"commera.discounts.pricing.apply_code_discounts", hooks["doc_events"]["Sales Order"]["validate"]
		)
		self.assertIn({"from_route": "/cart", "to_route": "/cart/cart.html"}, hooks["website_route_rules"])
		self.assertIn("commera.localization.routing.localize_request", hooks["before_request"])

	def test_an_install_still_finds_what_it_needs_of_a_sleeping_app(self):
		with site_config(0):
			own = load_hooks(dormant.APP)
		self.assertEqual(own["required_apps"], ["frappe/erpnext", "frappe/builder"])
		self.assertIn("before_uninstall", own)
		for hidden in (
			"after_install",
			"doc_events",
			"scheduler_events",
			"page_renderer",
			"website_route_rules",
		):
			self.assertNotIn(hidden, own)

	def test_a_sleeping_site_runs_none_of_the_data_patches(self):
		with site_config(0):
			asleep = [patch.split()[0] for patch in patch_handler.get_patches_from_app(dormant.APP)]
			self.assertEqual(asleep, ["commera.patches.merge_ecommerce_module_into_commera"])
			self.assertNotIn("commera.patches.enable_webmcp", patch_handler.get_all_patches())
		with site_config(1):
			self.assertIn("commera.patches.enable_webmcp", patch_handler.get_patches_from_app(dormant.APP))

	def test_the_patches_of_the_other_apps_still_run_on_a_sleeping_site(self):
		with site_config(0):
			self.assertTrue(patch_handler.get_patches_from_app("frappe"))

	def test_a_sleeping_site_syncs_the_doctypes_of_commera_and_no_report_or_print_format(self):
		from frappe.model.sync import get_doc_files

		module = os.path.join(os.path.dirname(frappe.get_app_path(dormant.APP)), "commera", "commera")
		with site_config(0):
			asleep = get_doc_files([], module)
		with site_config(1):
			awake = get_doc_files([], module)
		self.assertTrue(asleep)
		self.assertTrue(all(dormant.is_doctype_file(path, module) for path in asleep))
		self.assertTrue(set(asleep) < set(awake))
		self.assertTrue(any("/print_format/" in path for path in awake))
		self.assertFalse(any("/print_format/" in path or "/report/" in path for path in asleep))

	def test_a_sleeping_site_syncs_the_files_of_the_other_apps_whole(self):
		from frappe.model.sync import get_doc_files

		module = os.path.join(frappe.get_app_path("frappe"), "printing")
		with site_config(0):
			asleep = get_doc_files([], module)
		with site_config(1):
			awake = get_doc_files([], module)
		self.assertEqual(asleep, awake)
		self.assertTrue(any("/print_format/" in path for path in awake))

	def test_a_sleeping_site_imports_no_dashboard_card_or_chart_of_commera(self):
		from frappe.utils import dashboard

		with patch.object(dashboard, "make_records") as make_records:
			with site_config(0):
				dashboard.make_records_in_module(dormant.APP, "Commera")
				self.assertFalse(make_records.called)
				dashboard.make_records_in_module("frappe", "Core")
				self.assertTrue(make_records.called)
			make_records.reset_mock()
			with site_config(1):
				dashboard.make_records_in_module(dormant.APP, "Commera")
				self.assertTrue(make_records.called)

	def test_a_sleeping_site_serves_none_of_the_web_pages_of_commera(self):
		from frappe.website.page_renderers.template_page import TemplatePage
		from frappe.website.router import get_pages_from_path

		routes = ("index", "404", "sitemap", "cart/cart", "commera", "llms")
		with site_config(0):
			for route in routes:
				self.assertNotEqual(getattr(TemplatePage(route), "app", None), dormant.APP, route)
			self.assertFalse(TemplatePage("cart/cart").can_render())
			self.assertEqual(get_pages_from_path("www", dormant.APP, frappe.get_app_path(dormant.APP)), {})
			self.assertTrue(get_pages_from_path("www", "frappe", frappe.get_app_path("frappe")))

	def test_a_sleeping_site_finds_the_templates_of_the_other_apps_by_their_bare_names(self):
		from jinja2 import Environment, TemplateNotFound

		def source_of(name):
			frappe.local.jloader = None
			loader = frappe.get_jloader()
			return loader.get_source(Environment(loader=loader), name)[1]

		with site_config(0):
			self.assertNotIn(f"{os.sep}commera{os.sep}www{os.sep}", source_of("www/404.html"))
			with self.assertRaises(TemplateNotFound):
				source_of("www/storefront-cart.html")
		with site_config(1), TAKEN_OVER:
			self.assertIn(f"{os.sep}commera{os.sep}www{os.sep}", source_of("www/404.html"))
			self.assertTrue(source_of("commera/templates/emails/macros.html"))
		frappe.local.jloader = None

	def test_an_active_site_serves_the_web_pages_of_commera_before_those_of_the_other_apps(self):
		from frappe.website.page_renderers.template_page import TemplatePage

		with site_config(1), TAKEN_OVER:
			self.assertEqual(TemplatePage("404").app, dormant.APP)
			self.assertTrue(TemplatePage("cart/cart").can_render())

	def test_a_sleeping_site_refuses_visitors_the_methods_of_commera(self):
		from commera.api.storefront.products import get_products

		with site_config(0):
			self.assertNotIn(get_products, frappe.whitelisted)
			self.assertNotIn(get_products, frappe.guest_methods)
			self.assertIn(frappe.ping, frappe.guest_methods)
			self.assertIn(frappe.client.get_list, frappe.whitelisted)
		with site_config(1):
			self.assertIn(get_products, frappe.whitelisted)
			self.assertIn(get_products, frappe.guest_methods)

	def test_a_sleeping_site_keeps_its_robots_txt(self):
		from commera.discovery.robots import setup_robots_txt

		before = frappe.db.get_single_value("Website Settings", "robots_txt")
		self.addCleanup(frappe.db.set_single_value, "Website Settings", "robots_txt", before)
		frappe.db.set_single_value("Website Settings", "robots_txt", "")
		with site_config(0):
			setup_robots_txt()
		self.assertFalse(frappe.db.get_single_value("Website Settings", "robots_txt"))
		with site_config(1):
			setup_robots_txt()
		self.assertIn("managed by commera", frappe.db.get_single_value("Website Settings", "robots_txt"))

	def test_a_sleeping_site_closes_no_shop_even_on_a_website_offline(self):
		"""The old shop of a website marked offline answers a sleeping site as it did before this app was installed."""
		use_shop(self, enabled=1, website_online=0)
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.enterContext(patch("commera.webshop_catalog.takeover.is_serving", return_value=False))
		shut = "webshop.webshop.shopping_cart.cart.place_order"
		# told, not looked up: the old shop's app may be absent from a test site
		self.enterContext(patch("commera.neo_storefront_access.get_api_method", return_value=shut))
		answers = {}
		for active in (1, 0):
			with site_config(active):
				hooks = load_hooks(dormant.APP)
				frappe.set_user("Guest")
				answers[active] = (self.is_refused(hooks), self.is_taken(hooks, "/cart"))
		self.assertEqual(answers[1], (True, True), "awake, this website would shut the shop")
		self.assertEqual(answers[0], (False, False))

	def is_refused(self, hooks) -> bool:
		"""Whether what Frappe runs before a call refuses it (frappe.auth.validate_auth_via_hooks)."""
		try:
			for path in hooks.get("auth_hooks", []):
				frappe.get_attr(path)()
		except frappe.SessionStopped:
			return True
		return False

	def is_taken(self, hooks, path: str) -> bool:
		"""Whether a page of this app answers at an address before those of the other apps."""
		set_request(method="GET", path=path)
		found = [frappe.get_attr(name) for name in hooks.get("page_renderer", [])]
		return any(renderer(path.strip("/")).can_render() for renderer in found)

	def test_a_site_without_a_conf_hides_nothing(self):
		with patch.object(frappe.local, "conf", None):
			self.assertTrue(dormant.is_active())

	def test_every_name_of_the_hooks_module_is_hidden_unless_it_describes_the_app(self):
		with site_config(0):
			names = dormant.visible_names(
				["doc_events", "required_apps", "app_name", "__doc__", "scheduler_events"]
			)
		self.assertEqual(names, ["__doc__", "app_name", "required_apps"])

	@unittest.skipUnless(FRAPPE_15, "Frappe 16 does the same itself")
	def test_the_value_cache_keeps_its_entries_on_a_sleeping_site(self):
		cache = frappe.db.value_cache
		cache[("Item Group", "dormant-test")] = 1
		self.addCleanup(cache.pop, ("Item Group", "dormant-test"), None)
		with site_config(0):
			frappe.clear_document_cache("Item Group", "All Item Groups")
		self.assertIn(("Item Group", "dormant-test"), cache)
		with site_config(1):
			frappe.clear_document_cache("Item Group", "All Item Groups")
		self.assertNotIn(("Item Group", "dormant-test"), cache)

	@unittest.skipUnless(FRAPPE_15, "Frappe 16 does the same itself")
	def test_a_sleeping_site_keeps_the_cache_as_frappe_15_has_it(self):
		key = "commera_dormant_test"
		self.addCleanup(frappe.cache.delete_value, key)
		with site_config(0):
			frappe.local.cache.pop(frappe.cache.make_key(key), None)
			frappe.cache.set_value(key, "value", expires_in_sec=60)
			self.assertNotIn(frappe.cache.make_key(key), frappe.local.cache)
		with site_config(1):
			frappe.cache.set_value(key, "value", expires_in_sec=60)
			self.assertEqual(frappe.local.cache[frappe.cache.make_key(key)], "value")

	@unittest.skipUnless(FRAPPE_15, "Frappe 16 does the same itself")
	def test_a_sleeping_site_prices_a_discounted_row_as_erpnext_15_does(self):
		from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals

		def reprice():
			row = RecordingRow(rate=0, price_list_rate=10, discount_percentage=0, discount_amount=10)
			calculator = SimpleNamespace(doc=SimpleNamespace(items=[row]))
			try:
				calculate_taxes_and_totals.calculate_item_values(calculator)
			except Exception:
				pass  # ERPNext reads far more of a document than this stub holds
			return [write for write in row.writes if write[0] == "discount_percentage"]

		with site_config(0):
			self.assertEqual(reprice(), [])
		with site_config(1):
			self.assertEqual(reprice(), [("discount_percentage", 100), ("discount_percentage", 0)])

	def test_the_guard_is_the_one_the_patches_of_frappe_15_read(self):
		self.assertIs(frappe15.is_active, dormant.is_active)
