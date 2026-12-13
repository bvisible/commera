# //// Neoffice — added file (no upstream equivalent)
import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import frappe15

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16


class GraftedClientCache:
	"""What another app grafts on Frappe 15: it forgets cached keys and does nothing else."""

	def delete_value(self, keys):
		pass


@unittest.skipUnless(FRAPPE_15, "Frappe 16 has its own client cache, which Frappe itself reads")
class TestClientCacheShim(IntegrationTestCase):
	def test_a_client_cache_grafted_without_get_doc_gains_it(self):
		with patch.object(frappe, "client_cache", GraftedClientCache(), create=True):
			frappe15._client_cache()

			self.assertEqual(frappe.client_cache.get_doc("Website Settings").doctype, "Website Settings")

	def test_a_client_cache_that_has_get_doc_is_left_alone(self):
		class CompleteClientCache(GraftedClientCache):
			def get_doc(self, doctype, name=None):
				return "its own"

		with patch.object(frappe, "client_cache", CompleteClientCache(), create=True):
			frappe15._client_cache()

			self.assertEqual(frappe.client_cache.get_doc("Website Settings"), "its own")
