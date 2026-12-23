# //// Neoffice — added file (no upstream equivalent)
"""The steps of the storefront funnel (analytics/queries.py): a step never holds fewer visits than the one after it."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import getdate

from commera.analytics.queries import get_funnel
from commera.api.admin.analytics import read_storefront_metrics_single_pass

EVENT = "Storefront Analytics Event"
# A year no real visit is in: the clone holds a real shop.
DAY = getdate("2041-02-10")
BEFORE = getdate("2041-01-20")


class TestStorefrontFunnel(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)

	def visit(self, day, *events):
		session = frappe.generate_hash(length=32)
		for event in events:
			row = frappe.get_doc({"doctype": EVENT, "event": event, "session_id": session})
			row.insert(ignore_permissions=True)
			row.db_set("creation", f"{day} 10:00:00", update_modified=False)

	def test_a_purchase_whose_checkout_page_said_nothing_went_through_the_checkout(self):
		for day in (DAY, BEFORE):
			self.visit(day, "page_view", "begin_checkout", "purchase")
			self.visit(day, "page_view", "purchase")
			self.visit(day, "page_view", "begin_checkout")

		month = ("2041-02-01", "2041-02-28")
		funnel, previous, *_rest = read_storefront_metrics_single_pass(
			getdate(month[0]), getdate(month[1]), *month, "2041-01-04", "2041-01-31"
		)

		for stages in (funnel, previous, get_funnel(*month)["stages"]):
			counts = {stage["key"]: stage["count"] for stage in stages}
			self.assertEqual((counts["sessions"], counts["reached_checkout"], counts["purchased"]), (3, 3, 2))
