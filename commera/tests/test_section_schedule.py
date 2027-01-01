# //// Neoffice — added file (no upstream equivalent)
"""The announcement bar shows between two dates, and no page kept in the cache shows it past the last one."""

import time
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime, now_datetime
from frappe.website.serve import get_response
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.api.admin import theme_layout
from commera.api.admin.theme import activate_theme
from commera.localization.routing import localize_request
from commera.platform.roles import COMMERA_ADMIN
from commera.shop_themes import schedule
from commera.storefront import cache as storefront_cache
from commera.tests.builder_header_support import without_builder_chrome
from commera.tests.shop_support import open_on_the_shop
from commera.www import theme_editor_preview

THEME = "Commera Standard"
PAGE = "header_group"
BAR = "ZZ Closed on Thursday"


def bar_layout(**dates):
	settings = {"text": BAR, **dates}
	return {"sections": [{"id": "announcement", "type": "announcement_bar", "settings": settings}]}


class TestSectionSchedule(IntegrationTestCase):
	def setUp(self):
		self.enterContext(without_builder_chrome())
		self.enterContext(patch("commera.storefront.access.is_storefront_published", return_value=True))
		# The home of the shop, whatever website of its own the site has.
		open_on_the_shop(self)
		self.enterContext(patch("frappe.website.path_resolver.get_home_page", return_value="index"))
		self.addCleanup(frappe.clear_cache)
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		frappe.db.delete("Theme Layout", {"theme": THEME})
		activate_theme(THEME)
		email = f"bar-{frappe.generate_hash(length=6)}@example.com"
		keeper = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Keeper", "send_welcome_email": 0}
		)
		keeper.append("roles", {"role": COMMERA_ADMIN})
		self.keeper = keeper.insert(ignore_permissions=True).name

	def publish(self, page=PAGE, layout=None, **dates):
		"""As the merchant does it in the theme editor."""
		with self.set_user(self.keeper):
			revision = theme_layout.get_editor(THEME, page)["revision"]
			theme_layout.publish(THEME, page, layout or bar_layout(**dates), revision)

	def visit(self):
		frappe.local.request = Request(EnvironBuilder(path="/").get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		# A visitor has no token of its own, unlike the session of a test: the cache keeps none of those.
		frappe.session.data["csrf_token"] = None
		frappe.local.form_dict = frappe._dict()
		try:
			localize_request()
			response = get_response()
		except storefront_cache.CachedStorefrontResponse as hit:
			response = hit.get_response()
		self.assertEqual(response.status_code, 200)
		return response

	def shows_at(self, moment):
		with patch.object(schedule, "now_datetime", return_value=get_datetime(moment)):
			return BAR in self.visit().get_data(as_text=True)

	def test_a_bar_without_dates_shows_as_ever(self):
		self.publish()
		self.assertTrue(self.shows_at("2026-12-24 10:00:00"))
		self.publish(shows_from="", shows_until="")
		self.assertTrue(self.shows_at("2026-12-24 10:00:00"))

	def test_days_without_an_hour_are_whole(self):
		self.publish(shows_from="2026-12-24", shows_until="2026-12-26")

		self.assertFalse(self.shows_at("2026-12-23 23:59:59"))
		self.assertTrue(self.shows_at("2026-12-24 00:00:00"))
		self.assertTrue(self.shows_at("2026-12-26 23:59:59"))
		self.assertFalse(self.shows_at("2026-12-27 00:00:00"))

	def test_an_hour_is_kept_to(self):
		self.publish(shows_from="2026-12-24 08:00:00", shows_until="2026-12-24 18:00:00")

		self.assertFalse(self.shows_at("2026-12-24 07:59:59"))
		self.assertTrue(self.shows_at("2026-12-24 08:00:00"))
		self.assertTrue(self.shows_at("2026-12-24 17:59:59"))
		self.assertFalse(self.shows_at("2026-12-24 18:00:00"))

	def test_what_is_no_date_or_ends_before_it_starts_is_refused(self):
		for wrong in ("tomorrow", "24.12.2026", 20261224, "2026-13-01"):
			with self.assertRaises(frappe.ValidationError, msg=wrong):
				self.publish(shows_from=wrong)
		with self.assertRaisesRegex(
			frappe.ValidationError, "Announcement bar: the end comes before the start"
		):
			self.publish(shows_from="2026-12-24", shows_until="2026-12-23")
		self.publish(shows_from="2026-12-24", shows_until="2026-12-24")

	def test_the_editor_shows_a_bar_that_has_ended(self):
		with self.set_user(self.keeper):
			frappe.local.form_dict = frappe._dict(
				lang="en",
				theme=THEME,
				header_group_layout=frappe.as_json(bar_layout(shows_until="2020-01-01")),
			)
			context = frappe._dict()
			theme_editor_preview.get_context(context)

		self.assertIn(BAR, context.rendered_html)

	def use_the_cache(self):
		frappe.flags.enable_storefront_cache_in_test = True
		self.addCleanup(frappe.flags.pop, "enable_storefront_cache_in_test", None)
		self.addCleanup(storefront_cache.clear_all_storefront_caches)
		self.enterContext(patch.object(storefront_cache, "is_domain_dirty", return_value=False))
		# A page that lists products is not kept while the shop has none.
		self.publish("index", {"sections": []})
		storefront_cache.clear_all_storefront_caches()

	def served(self):
		response = self.visit()
		return BAR in response.get_data(as_text=True), response.headers.get("X-Commera-Cache", "")[:3]

	def soon(self):
		"""A moment ahead by more than a publish and three visits take on this machine, which may be busy."""
		started = time.monotonic()
		self.publish(shows_from="2020-01-01")
		self.visit()
		took = time.monotonic() - started
		storefront_cache.clear_all_storefront_caches()
		return now_datetime().replace(microsecond=0) + timedelta(seconds=min(50, 5 + int(3 * took)))

	def test_a_page_in_the_cache_does_not_outlive_the_bar(self):
		self.use_the_cache()
		ends = self.soon()
		self.publish(shows_until=ends.strftime(schedule.MOMENT))

		self.assertEqual(self.served(), (True, "MIS"))
		self.assertEqual(self.served(), (True, "HIT"))
		# As another web process does: it takes the page from Redis, and keeps its own copy.
		storefront_cache._l1_ssr.clear()
		self.assertEqual(self.served(), (True, "HIT"))

		time.sleep(max(0, (ends - now_datetime()).total_seconds()) + 0.05)
		self.assertEqual(self.served(), (False, "MIS"))

	def test_a_page_in_the_cache_does_not_hold_back_a_bar_that_starts(self):
		self.use_the_cache()
		starts = self.soon()
		self.publish(shows_from=starts.strftime(schedule.MOMENT))

		self.assertEqual(self.served(), (False, "MIS"))
		time.sleep(max(0, (starts - now_datetime()).total_seconds()) + 0.05)
		self.assertEqual(self.served(), (True, "MIS"))

	def test_a_page_without_dates_is_kept_as_long_as_ever(self):
		schedule.forget_page()
		self.assertEqual(schedule.get_page_ttl(60), 60)
