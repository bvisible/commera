# //// Neoffice — added file (no upstream equivalent): a role never decides who receives an e-mail of the shop.
"""Writing to every holder of a role sent the shop's notices to a dozen people, some of them outside the business. A function
that reads who holds a role never sends an e-mail, itself or through a function of ours: commera/shop_notices.py does."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
MAILER = "frappe.sendmail"
ROLE_READERS = {
	"Has Role",  # the table itself
	"frappe.utils.user.get_users_with_role",
	"frappe.utils.user.get_system_managers",
	"frappe.email.doctype.notification.notification.get_info_based_on_role",
}


def our_code() -> dict[str, str]:
	"""{module: its text}, without the tests."""
	return {
		".".join(path.relative_to(ROOT.parent).with_suffix("").parts): path.read_text()
		for path in sorted(ROOT.rglob("*.py"))
		if "tests" not in path.parts and not path.name.startswith("test_")
	}


def read_functions(module: str, text: str) -> dict[str, tuple[set, bool]]:
	"""{function: (what it names in full, whether it answers something)}. A function put in a queue is named by its path."""
	tree = ast.parse(text)
	own = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
	full = {node.name: f"{module}.{node.name}" for node in own}
	for node in ast.walk(tree):
		if isinstance(node, ast.ImportFrom):
			full |= {alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names}

	found = {}
	for function in own:
		named, answers = set(), False
		for node in ast.walk(function):
			if isinstance(node, ast.Name):
				named.add(full.get(node.id, node.id))
			elif isinstance(node, ast.Attribute):
				base = ast.unparse(node.value)
				named.add(f"{full.get(base, base)}.{node.attr}")
			elif isinstance(node, ast.Constant) and isinstance(node.value, str):
				named.add(node.value)
			elif isinstance(node, ast.Return):
				answers = answers or node.value is not None
		found[f"{module}.{function.name}"] = (named, answers)
	return found


def emails_by_role(code: dict[str, str]) -> list[str]:
	functions = {}
	for module, text in code.items():
		functions |= read_functions(module, text)
	readers, mailers = set(ROLE_READERS), {MAILER}
	known = 0
	while known != len(readers) + len(mailers):
		known = len(readers) + len(mailers)
		readers |= {name for name, (named, answers) in functions.items() if answers and named & readers}
		mailers |= {name for name, (named, _) in functions.items() if named & mailers}
	return sorted(name for name, (named, _) in functions.items() if named & readers and named & mailers)


class TestNoEmailByRole(unittest.TestCase):
	def test_no_email_of_the_shop_goes_to_the_holders_of_a_role(self):
		self.assertEqual(emails_by_role(our_code()), [])

	def test_the_check_sees_the_ways_it_was_done(self):
		reader = "from frappe.utils.user import get_users_with_role\ndef owners():\n\treturn get_users_with_role('A')\n"
		writer = "def write(to):\n\tfrappe.sendmail(recipients=to)\n"
		for text in (
			"def tell():\n\tfrappe.sendmail(recipients=frappe.get_all('Has Role'))",
			reader + "def tell():\n\tfrappe.sendmail(recipients=get_users_with_role('A'))",
			reader + "def tell():\n\tfrappe.sendmail(recipients=owners())",
			reader + writer + "def tell():\n\twrite(owners())",
			reader + writer + "def tell():\n\tfrappe.enqueue('commera.told.write', to=owners())",
		):
			self.assertEqual(emails_by_role({"commera.told": text}), ["commera.told.tell"], text)
		apart = {
			"commera.people": reader,
			"commera.told": "from commera import people\ndef tell():\n\tfrappe.sendmail(recipients=people.owners())",
		}
		self.assertEqual(emails_by_role(apart), ["commera.told.tell"])

	def test_a_bell_beside_an_email_is_no_email_by_role(self):
		text = (
			"from frappe.utils.user import get_users_with_role\n"
			"def ring():\n\tnotify(get_users_with_role('A'))\n"
			"def send():\n\tfrappe.sendmail(recipients=get_addresses())\n"
			"def tell():\n\tring()\n\tsend()"
		)
		self.assertEqual(emails_by_role({"commera.told": text}), [])
