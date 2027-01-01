# //// Neoffice — added file (no upstream equivalent)
"""A Frappe that lists without `frappe.model.db_query.DatabaseQuery` keeps Commera importable.
The Frappe 15 list shims read that class; on a Frappe that no longer has it they have nothing to do."""

import sys
import types
import unittest
from unittest.mock import patch

from commera import frappe15
from commera.tests.stand_ins import stand_in


class TestFrappe15WithoutDatabaseQuery(unittest.TestCase):
	def test_the_list_shims_do_nothing_when_the_module_has_no_database_query(self):
		without_it = types.ModuleType("frappe.model.db_query")
		with (
			stand_in({"frappe.model.db_query": without_it}),
			patch.object(frappe15, "_lists_with_database_query", return_value=False),
		):
			frappe15._list_offset()
			frappe15._list_terms()


class TestOrderByTermAliases(unittest.TestCase):
	def test_the_engine_gets_every_argument_it_was_called_with(self):
		"""Frappe develop calls `apply_fields(fields, cast_json_columns=…)`: the wrapper hands it on."""
		from frappe.database.query import Engine

		received = []

		def apply_fields(self, fields, cast_json_columns=False):
			received.append((fields, cast_json_columns))

		with (
			patch.object(frappe15, "_lists_with_database_query", return_value=False),
			patch.object(Engine, "apply_fields", apply_fields, create=True),
		):
			frappe15._order_by_term_aliases()
			Engine.apply_fields(types.SimpleNamespace(), ["name"], cast_json_columns=True)

		self.assertEqual(received, [(["name"], True)])
