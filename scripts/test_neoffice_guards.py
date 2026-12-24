# //// Neoffice — added file (no upstream equivalent): the two guards of scripts/neoffice_guards.py, on a small fork.
import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import neoffice_guards as guards

REASON = "Nothing in the ERP holds the promises a shop shows under its buy button."
THEIRS = "commera/hooks.py"


def table(**reasons: str) -> str:
	rows = [f"| `{name.replace('_', ' ')}` | {reason} |" for name, reason in reasons.items()]
	return "\n".join(["| Doctype | Why the ERP has none |", "| --- | --- |", *rows, ""])


class TestNeofficeGuards(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		folder = tempfile.TemporaryDirectory()
		cls.addClassCleanup(folder.cleanup)
		cls.folder = Path(folder.name)
		small_fork = cls("start_fork")
		small_fork.repo = cls.folder / "fork"
		small_fork.repo.mkdir()
		small_fork.start_fork()

	def setUp(self):
		self.repo = self.folder / self._testMethodName
		shutil.copytree(self.folder / "fork", self.repo)

	def start_fork(self):
		self.git("init", "-q", "-b", "upstream")
		self.commit({THEIRS: "a\n" * 20, "commera/other.py": "b\n", "commera/tests/test_a.py": "c\n"})
		self.git("checkout", "-q", "-b", "ours")
		self.commit({guards.OURS_ONLY: "ours\n", THEIRS: "a\n" * 20 + "ours\n" * 10})
		self.take_upstream({"commera/theirs.py": "d\n"})
		self.commit({guards.REASONS: table(), "scripts/ours.py": "ours\n"})
		self.record()

	def git(self, *args):
		who = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
		return subprocess.run(
			["git", *who, *args], cwd=self.repo, check=True, capture_output=True, text=True
		).stdout.strip()

	def commit(self, files):
		for path, text in files.items():
			target = self.repo / path
			target.parent.mkdir(parents=True, exist_ok=True)
			target.write_text(text, encoding="utf-8")
		self.git("add", "-A")
		self.git("commit", "-q", "-m", "change")

	def take_upstream(self, files):
		self.git("checkout", "-q", "upstream")
		self.commit(files)
		self.git("checkout", "-q", "ours")
		self.git("merge", "-q", "--no-ff", "-m", "merge: upstream", "upstream")

	def ask(self, action, *args):
		with contextlib.redirect_stdout(io.StringIO()):
			return action(*args, repo=self.repo)

	def record(self):
		problems = self.ask(guards.write_record)
		if not problems:
			self.commit({})
		return problems

	def weight(self):
		return self.ask(guards.check_weight)

	def test_what_is_on_record_passes(self):
		self.assertEqual(self.weight(), [])

	def test_code_added_to_a_file_of_theirs_is_refused_by_name(self):
		self.commit({THEIRS: "a\n" * 20 + "ours\n" * 16})
		problems = self.weight()
		self.assertIn(f"{THEIRS}: 10 lines of ours on record, 16 now (+6)", problems[0])
		self.assertIn(guards.ADVICE, problems[0].lower())

	def test_a_file_of_theirs_we_never_touched_is_refused_too(self):
		self.commit({"commera/other.py": "b\n" + "ours\n" * 9})
		self.assertIn("commera/other.py: 0 lines of ours on record, 9 now", self.weight()[0])

	def test_a_calling_line_is_paid_for_by_lines_taken_out(self):
		self.commit({"commera/theirs.py": "d\nours\n"})
		self.assertIn("commera/theirs.py (+1)", self.weight()[0])
		self.commit({THEIRS: "a\n" * 20, "commera/ours.py": "ours\n" * 50})
		self.assertEqual(self.weight(), [])

	def test_our_files_tests_and_patches_weigh_nothing(self):
		self.commit({"commera/ours.py": "ours\n" * 90, "commera/tests/test_a.py": "c\n" + "ours\n" * 90})
		self.assertEqual(self.weight(), [])

	def test_a_higher_record_is_refused_by_the_command_and_by_the_check(self):
		self.commit({THEIRS: "a\n" * 20 + "ours\n" * 30})
		self.assertTrue(self.record())
		record = json.loads((self.repo / guards.RECORD).read_text())
		record["files"][THEIRS] = 30
		self.commit({guards.RECORD: json.dumps(record)})
		self.assertIn("The record itself was raised", self.weight()[0])

	def test_a_lighter_file_is_kept_by_the_record(self):
		self.commit({THEIRS: "a\n" * 20 + "ours\n"})
		self.assertEqual(self.record(), [])
		self.commit({THEIRS: "a\n" * 20 + "ours\n" * 10})
		self.assertIn("1 lines of ours on record, 10 now", self.weight()[0])

	def test_a_merge_of_upstream_asks_for_a_new_record_and_its_lines_are_not_ours(self):
		self.take_upstream({"commera/theirs.py": "d\n" * 500})
		self.assertIn("neoffice_guards.py record", self.weight()[0])
		self.assertEqual(self.record(), [])
		self.assertEqual(self.weight(), [])

	def test_a_doctype_of_ours_needs_its_reason(self):
		path = "commera/doctype/shop_promise/shop_promise.json"
		self.commit({path: json.dumps({"name": "Shop Promise"})})
		self.assertIn("Shop Promise: a doctype of ours with no line", self.ask(guards.check_doctypes)[0])
		self.commit({guards.REASONS: table(Shop_Promise="useful")})
		self.assertIn("says too little", self.ask(guards.check_doctypes)[0])
		self.commit({guards.REASONS: table(Shop_Promise=REASON)})
		self.assertEqual(self.ask(guards.check_doctypes), [])

	def test_a_doctype_of_theirs_needs_none_and_a_line_without_doctype_is_refused(self):
		self.take_upstream({"commera/doctype/their_cart/their_cart.json": json.dumps({"name": "Their Cart"})})
		self.assertEqual(self.ask(guards.check_doctypes), [])
		self.commit({guards.REASONS: table(Gone=REASON)})
		self.assertIn("Gone: a line in", self.ask(guards.check_doctypes)[0])


if __name__ == "__main__":
	unittest.main()
