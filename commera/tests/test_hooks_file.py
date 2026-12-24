# //// Neoffice — added file (no upstream equivalent)
"""hooks.py is read as module variables: a name assigned twice keeps only its second value, silently."""

import ast
import unittest
from collections import Counter
from pathlib import Path

from commera import hooks, neoffice_hooks

# Upstream's own: neoffice_hooks.py puts back the handler its second list drops (the test below).
UPSTREAMS_OWN = ["after_request"]


class TestHooksFile(unittest.TestCase):
	def test_no_hook_is_assigned_twice(self):
		self.assertEqual(self._assigned_twice(hooks), UPSTREAMS_OWN)
		self.assertEqual(self._assigned_twice(neoffice_hooks), [])

	def _assigned_twice(self, module) -> list[str]:
		tree = ast.parse(Path(module.__file__).read_text())
		names = [
			target.id
			for node in tree.body
			if isinstance(node, ast.Assign)
			for target in node.targets
			if isinstance(target, ast.Name)
		]
		return [name for name, count in Counter(names).items() if count > 1]

	def test_every_request_closes_the_search_engine(self):
		self.assertIn("commera.search.engine_cache.close_search_engine", hooks.after_request)
