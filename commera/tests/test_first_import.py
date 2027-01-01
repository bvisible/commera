# //// Neoffice — added file (no upstream equivalent)
import json
import subprocess
import sys

from frappe.tests import UnitTestCase

# Loads each module the hooks name as a worker does: first. Emptying the app from memory between two stands for a new
# process, at a hundredth of its price.
LOAD_EACH_FIRST = """
import importlib, json, pathlib, sys
import commera.hooks

root = pathlib.Path(commera.hooks.__file__).parents[1]

def names(value):
	if isinstance(value, str):
		if value.startswith("commera.") and " " not in value and "/" not in value:
			yield value
	elif isinstance(value, dict):
		for key, item in value.items():
			yield from names(key)
			yield from names(item)
	elif isinstance(value, list | tuple | set):
		for item in value:
			yield from names(item)

def forget():
	for name in [name for name in sys.modules if name.split(".")[0] == "commera"]:
		del sys.modules[name]

def module_of(path):
	while "." in path:
		file = root.joinpath(*path.split("."))
		if file.with_suffix(".py").exists() or (file / "__init__.py").exists():
			return path
		path = path.rpartition(".")[0]

paths = {path for value in list(vars(commera.hooks).values()) for path in names(value)}
modules = sorted({module_of(path) for path in paths} - {None} | {"commera.checkout.jobs", "commera.storefront.cache"})
broken = {}
for name in modules:
	forget()
	try:
		importlib.import_module(name)
	except ImportError as e:
		# a part of Frappe this version does not have: its hook is never called there
		if not (isinstance(e, ModuleNotFoundError) and e.name.startswith("frappe.")):
			broken[name] = str(e)
print("RESULT" + json.dumps({"modules": len(modules), "broken": broken}))
"""


class TestEachHookLoadsFirst(UnitTestCase):
	def test_a_worker_may_load_any_of_them_first(self):
		done = subprocess.run(
			[sys.executable, "-c", LOAD_EACH_FIRST], capture_output=True, text=True, timeout=300
		)
		self.assertIn("RESULT", done.stdout, done.stderr[-2000:])
		result = json.loads(done.stdout.split("RESULT")[1])
		self.assertGreater(result["modules"], 40)
		self.assertEqual(result["broken"], {})
