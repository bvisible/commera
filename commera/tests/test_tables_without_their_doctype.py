# //// Neoffice — added file (no upstream equivalent)
"""An app taken off a site leaves its tables without their DocTypes: no reader of Commera asks for the definition."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import doctype_owner
from commera.commera_b2b.partner_api import quantity
from commera.localization import theme_store


@contextmanager
def left_as_a_table(doctype):
	"""The site as it is once `doctype` is gone and its table stays."""
	exists, get_meta, is_loadable = frappe.db.exists, frappe.get_meta, doctype_owner.is_doctype_loadable

	def no_doctype(dt, dn=None, *args, **kwargs):
		return None if (dt, dn) == ("DocType", doctype) else exists(dt, dn, *args, **kwargs)

	def no_meta(name, *args, **kwargs):
		if name == doctype:
			raise frappe.DoesNotExistError(f"DocType {doctype} not found")
		return get_meta(name, *args, **kwargs)

	def not_loadable(name):
		return name != doctype and is_loadable(name)

	with (
		patch.object(frappe.db, "exists", no_doctype),
		patch.object(frappe, "get_meta", no_meta),
		patch.object(doctype_owner, "is_doctype_loadable", not_loadable),
	):
		yield


class TestTablesWithoutTheirDoctype(IntegrationTestCase):
	def test_a_translated_name_of_the_old_webshop_finds_no_product(self):
		with left_as_a_table("Website Item"), patch.object(frappe, "get_all") as read:
			self.assertEqual(theme_store.get_products_of_website_items(["ZZ-OLD-ITEM"]), [])
		read.assert_not_called()

	def test_the_reject_warehouses_are_read_from_the_doctypes_that_are_there(self):
		quantity.get_reject_warehouses.clear_cache()
		self.addCleanup(quantity.get_reject_warehouses.clear_cache)

		with left_as_a_table("Subcontracting Receipt"):
			self.assertIsInstance(quantity.get_reject_warehouses(), list)
