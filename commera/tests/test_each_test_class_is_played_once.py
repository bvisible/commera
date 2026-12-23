# //// Neoffice — added file (no upstream equivalent): two rules our own test files broke, and every suite paid for.
"""A test class takes its rows back when it ends, whatever ran before: Frappe 16 skips that rollback, with the rest of the class
setup, for a class already set up and for one that extends it, and the files after find its carts, markets and products."""

import importlib
import inspect
import unittest
from pathlib import Path

import commera

ROOT = Path(commera.__file__).parent
HOOKS = ("setUpClass", "tearDownClass", "setUp", "tearDown")


def our_test_files():
	for path in sorted(ROOT.rglob("test_*.py")):
		yield importlib.import_module(".".join(("commera", *path.relative_to(ROOT).with_suffix("").parts)))


def is_played(value) -> bool:
	"""A class the runner plays when it finds it in a file, under whatever name the file gives it."""
	return (
		isinstance(value, type)
		and issubclass(value, unittest.TestCase)
		and bool(unittest.TestLoader().getTestCaseNames(value))
	)


def takes_its_rows_back(test_class) -> bool:
	"""It, or a class of ours it extends, asks for the rollback itself rather than count on Frappe's."""
	return any(
		"frappe.db.rollback" in inspect.getsource(getattr(parent, hook))
		for parent in test_class.__mro__
		if parent.__module__.startswith("commera.")
		for hook in HOOKS
		if hook in vars(parent)
	)


class TestEachTestClassIsPlayedOnce(unittest.TestCase):
	def test_no_file_plays_the_tests_of_another(self):
		"""Name the file instead: `from commera.tests import test_x`, then `test_x.TestY.helper`."""
		borrowed = [
			f"{module.__name__}.{name} is {value.__module__}.{value.__name__}"
			for module in our_test_files()
			for name, value in vars(module).items()
			if is_played(value) and value.__module__ != module.__name__
		]
		self.assertEqual(borrowed, [])

	def test_a_class_that_extends_a_played_one_takes_its_own_rows_back(self):
		"""`cls.addClassCleanup(frappe.db.rollback)` after `super().setUpClass()`, as TestMarketTaxCheckout does."""
		forgotten = [
			f"{module.__name__}.{value.__name__}"
			for module in our_test_files()
			for value in vars(module).values()
			if is_played(value)
			and value.__module__ == module.__name__
			and any(is_played(parent) for parent in value.__mro__[1:])
			and not takes_its_rows_back(value)
		]
		self.assertEqual(forgotten, [])
