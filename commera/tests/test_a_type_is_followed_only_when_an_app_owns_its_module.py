# //// Neoffice — added file (no upstream equivalent)

# The follow of the Website Items asks whether the type loads (an app owns its module), not for the webshop's name:
# Commera will own the type (R14).

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import doctype_owner, listed_addresses
from commera.webshop_catalog import follow, preflight, website_items


def without_the_owner_of(doctype):
	"""The site's module map as it is when no app of the bench carries the module of this doctype."""
	module = frappe.scrub(frappe.db.get_value("DocType", doctype, "module"))
	return patch.object(
		frappe.local,
		"module_app",
		{name: app for name, app in frappe.local.module_app.items() if name != module},
	)


class TestATypeIsLoadableOnlyWhenAnAppOwnsItsModule(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		if not frappe.db.exists("DocType", "Website Item"):
			self.skipTest("this site has no Website Item")

	def test_a_type_of_the_site_is_loadable(self):
		self.assertTrue(doctype_owner.is_doctype_loadable("Website Item"))
		self.assertTrue(doctype_owner.is_doctype_loadable("Item"))

	def test_a_type_the_site_does_not_have_is_not_loadable(self):
		self.assertFalse(doctype_owner.is_doctype_loadable("Zz Type Nobody Made"))

	def test_a_type_whose_module_no_app_carries_is_not_loadable(self):
		with without_the_owner_of("Website Item"):
			self.assertFalse(doctype_owner.is_doctype_loadable("Website Item"))
			self.assertFalse(website_items.has_website_items())
			self.assertFalse(preflight.is_webshop_installed())
		self.assertTrue(website_items.has_website_items())

	def test_the_follow_writes_nothing_when_no_app_carries_the_website_item(self):
		with without_the_owner_of("Website Item"):
			self.assertEqual(follow.sync_product("ZZ-NO-SUCH-PRODUCT"), {})

	def test_the_follow_goes_on_without_the_webshop_app_while_the_type_loads(self):
		# Commera owns the type after R14: the webshop's name in the installed apps no longer decides.
		with patch.object(listed_addresses, "is_webshop_installed", return_value=False):
			self.assertEqual(follow.sync_product("ZZ-NO-SUCH-PRODUCT"), {"withdrawn": 0})
