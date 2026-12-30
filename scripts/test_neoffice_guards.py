# //// Neoffice — added file (no upstream equivalent): the three guards of scripts/neoffice_guards.py, on a small fork.
import contextlib
import io
import json
import re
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

	def test_a_merge_of_upstream_is_found_through_the_branch_it_came_by(self):
		"""version-16 receives what version-15 merged, its merges first-hand are not upstream's."""
		self.git("branch", "next", "ours~1")
		self.take_upstream({"commera/later.py": "d\n"})
		upstream = self.git("rev-parse", "upstream")
		self.git("checkout", "-q", "next")
		self.git("merge", "-q", "--no-ff", "-m", "chore: merge ours into next", "ours")
		self.assertEqual(guards.find_merged_upstream(repo=self.repo), upstream)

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

	def replace_their_page(self):
		"""A page of theirs, drawn by a template of ours, and read."""
		self.take_upstream(
			{f"{guards.THEMES}shop/page.html": "their page\n", f"{guards.THEMES}shop/b.html": "b\n"}
		)
		self.commit({f"{guards.OVERLAY}shop/page.html": "our page\n"})
		self.assertIn("read it whole", self.ask(guards.check_templates)[0])
		self.assertEqual(self.ask(guards.write_templates_read, ["shop/page.html"]), [])
		self.commit({})
		self.assertEqual(self.ask(guards.check_templates), [])

	def test_a_page_upstream_changed_is_refused_until_its_change_was_read(self):
		self.replace_their_page()
		self.take_upstream({f"{guards.THEMES}shop/b.html": "bb\n"})
		self.assertEqual(self.ask(guards.check_templates), [], "a page we do not replace asks for nothing")

		self.take_upstream({f"{guards.THEMES}shop/page.html": "their page, corrected\n"})
		[problem] = self.ask(guards.check_templates)
		self.assertIn("shop/page.html: upstream's text is not the one we read", problem)
		shown = re.search(r"git diff (\w+) (\w+)", problem)
		self.assertIn("+their page, corrected", self.git("diff", *shown.groups()))

		self.assertEqual(self.ask(guards.write_templates_read, [f"{guards.THEMES}shop/page.html"]), [])
		self.commit({})
		self.assertEqual(self.ask(guards.check_templates), [])

	def test_a_change_of_ours_in_the_page_nobody_is_shown_is_refused(self):
		self.replace_their_page()
		self.commit({f"{guards.THEMES}shop/page.html": "their page\nours\n"})
		self.assertIn("nobody is shown this file", self.ask(guards.check_templates)[0])

	def test_a_template_with_nothing_of_theirs_to_replace_is_refused(self):
		self.replace_their_page()
		self.commit({f"{guards.OVERLAY}shop/ours_alone.html": "ours\n"})
		self.assertIn("has no commera/themes/shop/ours_alone.html", self.ask(guards.check_templates)[0])
		self.assertTrue(self.ask(guards.write_templates_read, ["shop/ours_alone.html"]))
		self.assertTrue(self.ask(guards.write_templates_read, []), "each template read is named")

	def test_the_record_of_a_template_taken_out_is_refused(self):
		self.replace_their_page()
		(self.repo / guards.OVERLAY / "shop/page.html").unlink()
		self.commit({})
		self.assertIn("shop/page.html is no longer a file to read", self.ask(guards.check_templates)[0])

	def test_a_piece_only_their_page_draws_from_is_read_too(self):
		pieces = {
			"page.html": '{% extends "base.html" %}{% from "fields.html" import name, city as town with context %}',
			"base.html": '{% from "fields.html" import city %}',
			"fields.html": '{% include "label.html" %}',
			"label.html": "label\n",
		}
		self.take_upstream({f"{guards.THEMES}shop/{path}": text for path, text in pieces.items()})
		ours = '{% extends "base.html" %}{% include "neo.html" %}'
		neo = '{%- from "other_fields.html" import name -%}'
		self.commit({f"{guards.OVERLAY}shop/page.html": ours, f"{guards.THEMES}shop/neo.html": neo})
		read = ["shop/fields.html", "shop/label.html", "shop/page.html"]
		self.assertEqual(sorted(guards.list_watched("ours", "upstream", self.repo)), read)
		self.assertEqual(self.ask(guards.write_templates_read, read), [])
		self.commit({})
		self.assertEqual(self.ask(guards.check_templates), [])

		self.take_upstream({f"{guards.THEMES}shop/label.html": "label, corrected\n"})
		[problem] = self.ask(guards.check_templates)
		self.assertIn("shop/label.html: upstream's text is not the one we read", problem)
		self.assertIn(f"{guards.OVERLAY}shop/page.html", problem)

	def test_a_piece_two_pages_left_names_both_and_a_macro_we_draw_too_is_not_to_read(self):
		theirs = '{% include "piece.html" %}{%- from "fields.html" import name -%}'
		files = {"a.html": theirs, "b.html": theirs, "piece.html": "piece\n", "fields.html": "fields\n"}
		self.take_upstream({f"{guards.THEMES}shop/{path}": text for path, text in files.items()})
		ours = 'ours {% from "fields.html" import name %}'
		self.commit({f"{guards.OVERLAY}shop/{path}": ours for path in ("a.html", "b.html")})
		watched = guards.list_watched("ours", "upstream", self.repo)
		self.assertEqual(watched["shop/piece.html"], ["shop/a.html", "shop/b.html"])
		self.assertEqual(sorted(watched), ["shop/a.html", "shop/b.html", "shop/piece.html"])

	def run_script(self, *args):
		return subprocess.run(
			["python3", "scripts/neoffice_guards.py", *args], cwd=self.repo, capture_output=True, text=True
		)

	def test_the_command_refuses_a_page_changed_and_not_read_then_shows_the_change_as_it_is_read(self):
		self.replace_their_page()
		self.commit({"scripts/neoffice_guards.py": Path(guards.__file__).read_text(encoding="utf-8")})
		self.assertEqual(self.run_script("record").returncode, 0)
		self.commit({})
		self.assertEqual(self.run_script("check").returncode, 0)

		self.git("checkout", "-q", "upstream")
		self.commit({f"{guards.THEMES}shop/page.html": "their page, corrected\n"})
		self.git("checkout", "-q", "ours")
		self.git("merge", "-q", "--no-commit", "--no-ff", "upstream")
		under_way = self.run_script("check")
		self.assertIn("a merge is under way", under_way.stderr)
		self.assertTrue(under_way.returncode)
		self.git("commit", "-q", "-m", "merge")
		self.assertEqual(self.run_script("record").returncode, 0)
		self.commit({})
		refused = self.run_script("check")
		self.assertEqual(refused.returncode, 1)
		self.assertIn("shop/page.html: upstream's text is not the one we read", refused.stderr)

		self.assertIn("+their page, corrected", self.run_script("read", "shop/page.html").stdout)
		self.commit({})
		self.assertEqual(self.run_script("check").returncode, 0)


if __name__ == "__main__":
	unittest.main()
