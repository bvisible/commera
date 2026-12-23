# //// Neoffice — added file (no upstream equivalent). The modules of the points and the gift cards.
"""Hooks load them one at a time, in no fixed order: a circle between two of them breaks only the request that starts
at the wrong one."""

import importlib
import pkgutil
import sys

from frappe.tests import IntegrationTestCase

import commera
from commera import commera_loyalty

PACKAGE = commera_loyalty.__name__


class TestLoyaltyModules(IntegrationTestCase):
	def forget(self) -> dict:
		names = [name for name in sys.modules if name == PACKAGE or name.startswith(f"{PACKAGE}.")]
		return {name: sys.modules.pop(name) for name in names}

	def restore(self, loaded: dict):
		self.forget()
		sys.modules.update(loaded)
		commera.commera_loyalty = commera_loyalty

	def test_each_module_can_be_the_first_one_loaded(self):
		self.addCleanup(self.restore, self.forget())
		for module in pkgutil.iter_modules(commera_loyalty.__path__):
			if module.ispkg:
				continue
			with self.subTest(module.name):
				self.forget()
				importlib.import_module(f"{PACKAGE}.{module.name}")
