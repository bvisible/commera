# //// Neoffice — added file (no upstream equivalent)
"""The app that keeps a business's opening hours adds its store to the shop's structured data."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.discovery import seo

HOOK = "commera_store_json_ld"


def a_store(organization):
	return {"@type": "Store", "parentOrganization": {"@id": organization["@id"]}}


def no_store(organization):
	return None


def a_broken_store(organization):
	raise ValueError("zz no store today")


class IntegrationTestStoreJsonLd(IntegrationTestCase):
	def nodes(self, *providers):
		get_hooks = frappe.get_hooks

		def hooked(hook=None, *args, **kwargs):
			if hook == HOOK:
				return [f"{__name__}.{provider}" for provider in providers]
			return get_hooks(hook, *args, **kwargs)

		with patch.object(frappe, "get_hooks", hooked):
			return seo.org_website_json_ld()

	def types(self, *providers):
		return [node["@type"] for node in self.nodes(*providers)]

	def test_the_store_joins_the_organization_and_the_site(self):
		organization, _website, store = self.nodes("a_store")

		self.assertEqual(store["parentOrganization"]["@id"], organization["@id"])
		self.assertEqual(store["@context"], "https://schema.org")

	def test_no_provider_or_no_store_changes_nothing(self):
		self.assertEqual(self.types(), ["Organization", "WebSite"])
		self.assertEqual(self.types("no_store"), ["Organization", "WebSite"])

	def test_a_failing_provider_leaves_the_rest_of_the_data(self):
		self.assertEqual(self.types("a_broken_store", "a_store"), ["Organization", "WebSite", "Store"])
