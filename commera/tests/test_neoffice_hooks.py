# //// Neoffice — added file (no upstream equivalent)
"""hooks.py is upstream's: ours are in neoffice_hooks.py, set beside upstream's by the last lines of hooks.py."""

import re
import unittest
from pathlib import Path

import frappe

from commera import hooks, neoffice_hooks
from commera.api.storefront import cart
from commera.catalog import bulk_prices, bulk_products, variant_jobs
from commera.importers import erpnext_items as erpnext_import
from commera.localization import exchange_job
from commera.storefront import cache as storefront_cache
from commera.webshop_catalog import follow


class TestNeofficeHooks(unittest.TestCase):
	def test_every_name_our_hooks_count_on_is_still_upstreams(self):
		"""A handler upstream renamed or moved: ours would run last, or upstream's would run again."""
		self.assertEqual(hooks._misplaced, [])

	def test_a_name_upstream_no_longer_has_is_said_and_ours_still_run(self):
		there = {"before_request": ["a", "b"], "on_login": "a"}
		lost = []

		neoffice_hooks._put_between(there, {"before_request": {"gone": ["ours"], "b": "early"}}, "", lost)
		neoffice_hooks._take_out(there, {"on_logout": None, "before_request": ["gone"]}, "", lost)

		self.assertEqual(there["before_request"], ["a", "early", "b", "ours"])
		self.assertEqual(lost, ["before_request.gone", "on_logout", "before_request.gone"])

	def test_ours_run_after_or_before_upstreams_and_never_reorder_them(self):
		there = {"doc_events": {"Item": {"on_update": "a"}}, "jinja": {"methods": ["m"]}}

		neoffice_hooks._add(there, {"doc_events": {"Item": {"on_update": ["ours"]}, "Bin": {}}}, last=True)
		neoffice_hooks._add(there, {"doc_events": {"Item": {"on_update": "first"}}}, last=False)

		self.assertEqual(there["doc_events"], {"Item": {"on_update": ["first", "a", "ours"]}, "Bin": {}})
		self.assertEqual(there["jinja"], {"methods": ["m"]})

	def test_what_upstream_declares_and_this_shop_refuses_is_gone(self):
		self.assertFalse(hasattr(hooks, "before_install"), "installing Commera switches Webshop off")
		self.assertFalse(hasattr(hooks, "builder_agent_tools"))
		self.assertNotIn("Razorpay Gateway Settings", hooks.commera_hooks["payment_connectors"])
		self.assertNotIn("Commera Discount", hooks.doc_events)
		names = [path for path in hooks.jinja["methods"] if path.endswith(".get_shop_details")]
		self.assertEqual(names, ["commera.shop_name.get_shop_details"])

	def test_no_hook_of_upstreams_gift_card_runs(self):
		"""Its doctypes are not installed: one job or one handler left, and a sale or a scheduled run stops on it."""
		tables = (
			hooks.doc_events,
			hooks.scheduler_events,
			hooks.extend_doctype_class,
			hooks.automation_actions,
		)
		named = set().union(*(_dotted_paths(table) for table in (*tables, hooks.commera_order_confirmed)))
		self.assertEqual({path for path in named if path.startswith("commera.gift_cards.")}, set())
		self.assertNotIn("commera.automation.actions.IssueGiftCard", named)
		self.assertNotIn("Gift Cards", frappe.get_module_list("commera"))

	def test_no_hook_is_declared_twice(self):
		"""The second one replaces the first, and what the first named no longer runs."""
		declared = re.findall(r"^([a-z_]+) = ", Path(neoffice_hooks.__file__).read_text(), re.M)
		self.assertEqual([name for name in set(declared) if declared.count(name) > 1], [])

	def test_every_hook_of_ours_names_something_that_exists(self):
		for path in _dotted_paths(
			[neoffice_hooks._own_hooks(), neoffice_hooks.RUN_FIRST, neoffice_hooks.RUN_BEFORE]
		):
			with self.subTest(path=path):
				self.assertTrue(_exists(path))

	def test_the_keys_that_outlive_a_clearing_are_the_ones_the_shop_writes(self):
		kept = [key.rstrip("*") for key in neoffice_hooks.persistent_cache_keys]
		written = [
			bulk_prices.PLAN_KEY,
			bulk_prices.TAKEN_KEY,
			bulk_products.STATUS_KEY,
			bulk_products.ASKED_KEY,
			bulk_products.RESUMED_KEY,
			variant_jobs.status_key(""),
			variant_jobs.payload_key(""),
			variant_jobs.active_job_key(""),
			exchange_job.status_key(""),
			erpnext_import.status_key(""),
			cart.CHECKOUT_CODE_PREFIX,
			storefront_cache.EPOCHS_HASH_KEY,
			follow.LEFT_TO_THE_TAKEOVER,
		]
		for name in written:
			with self.subTest(key=name):
				self.assertTrue(name.startswith(tuple(kept)))
		for prefix in kept:
			with self.subTest(prefix=prefix):
				self.assertTrue(
					any(name.startswith(prefix) for name in written), "nothing writes it any more"
				)

	def test_the_report_of_an_import_outlives_a_clearing_of_the_cache(self):
		"""Once the job has ended nothing writes it again: the window would wait for it until it gave up."""
		job_id = f"zz-{frappe.generate_hash(length=8)}"
		self.addCleanup(frappe.cache.delete_value, erpnext_import.status_key(job_id))
		erpnext_import.set_status(job_id, erpnext_import.get_new_progress("done", "LOG"))

		frappe.clear_cache()

		self.assertEqual(erpnext_import.get_status(job_id)["status"], "done")

	def test_hooks_py_holds_nothing_of_ours_above_its_last_lines(self):
		text = Path(hooks.__file__).read_text(encoding="utf-8")
		self.assertNotIn("Neoffice", text.partition("# //// Neoffice — our hooks")[0])

	def test_the_icons_of_the_desk_are_read_where_this_frappe_looks(self):
		prefix = "" if int(frappe.__version__.split(".")[0]) < 16 else "/assets/"
		self.assertEqual(hooks.app_include_icons, [f"{prefix}commera/icons/module-icons.svg"])


def _exists(path: str) -> bool:
	"""Read in the source: what a hook names may import an app this site does not have (Builder's agent)."""
	root = Path(hooks.__file__).parents[1]
	if (root / path.replace(".", "/")).with_suffix(".py").exists():
		return True  # the hook names a module
	module, _, name = path.rpartition(".")
	folder = root / module.replace(".", "/")
	source = folder / "__init__.py" if folder.is_dir() else folder.with_suffix(".py")
	named = rf"^((def|class) {name}\b|{name} =|from \S+ import .*\b{name}\b|\t{name},$)"
	return source.exists() and bool(re.search(named, source.read_text(encoding="utf-8"), re.M))


def _dotted_paths(value) -> set[str]:
	"""The functions and classes of commera that a table of hooks names, keys included."""
	if isinstance(value, dict):
		return _dotted_paths([*value.keys(), *value.values()])
	if isinstance(value, list | tuple):
		return set().union(*(_dotted_paths(item) for item in value))
	named = isinstance(value, str) and value.startswith("commera.") and "/" not in value and " " not in value
	return {value} if named else set()
