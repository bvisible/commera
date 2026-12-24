#!/usr/bin/env python3
# //// Neoffice — added file (no upstream equivalent): two guards of the fork, run by .github/workflows/neoffice-guards.yml.
"""What we add to upstream's code only goes down (`record` after a merge of theirs, or once a file got lighter), and each
doctype of ours says why the ERP has none. A few calling lines are paid for by as many taken out elsewhere."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = "scripts/neoffice_upstream_weight.json"
REASONS = "NEOFFICE_OWN_DOCTYPES.md"
# Upstream has no such file: a merged parent without it is theirs.
OURS_ONLY = "NEOFFICE_FORK_MARKERS.md"
CALLING_LINES = 5
SHORTEST_REASON = 40
TO_SETTLE = "**To settle.**"
# patches.txt: a patch of ours has no other way in than a line there.
NOT_CODE = re.compile(
	r"(^|/)(tests?|__tests__|e2e|locale|translations|dist|docs)/|(^|/)test_[^/]*$|\.(test|spec)\.\w+$"
	r"|\.(md|lock)$|(^|/)package-lock\.json$|(^|/)patches\.txt$"
	r"|^commera/public/commera/|^commera/www/commera\.html$|(^|/)tailwind(\.output)?\.css$"
)
DOCTYPE = re.compile(r"/doctype/([^/]+)/\1\.json$")
ADVICE = "put this code in a file of ours, called by one line"


def git(*args: str, repo: Path = ROOT) -> str:
	return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def read_file(ref: str, path: str, repo: Path = ROOT) -> str | None:
	found = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, text=True)
	return found.stdout if found.returncode == 0 else None


def find_merged_upstream(ref: str = "HEAD", repo: Path = ROOT) -> str:
	"""The last commit of upstream our branch merged: the second parent, of the newest merge, that has no file of ours."""
	for row in git("log", "--first-parent", "--merges", "--format=%P", ref, repo=repo).splitlines():
		theirs = row.split()[1]
		if read_file(theirs, OURS_ONLY, repo) is None:
			return theirs
	raise SystemExit("No merge of upstream in this history: fetch all of it (fetch-depth: 0).")


def measure(upstream: str, ref: str = "HEAD", repo: Path = ROOT) -> dict:
	"""The lines we added to each code file of upstream's that we changed."""
	files = {}
	rows = git("diff", "--numstat", "-z", "--no-renames", "--diff-filter=M", upstream, ref, repo=repo)
	for row in filter(None, rows.split("\0")):
		added, _removed, path = row.split("\t", 2)
		if added != "-" and not NOT_CODE.search(path):
			files[path] = int(added)
	return {"upstream": upstream, "files": dict(sorted(files.items()))}


def total(weight: dict) -> int:
	return sum(weight["files"].values())


def describe(weight: dict) -> str:
	return f"{len(weight['files'])} files of upstream's changed, {total(weight)} lines added to them"


def weigh(before: dict, after: dict) -> list[str]:
	"""What `after` holds that `before` does not allow; both read against the same commit of upstream."""
	grown = {
		path: (before["files"].get(path, 0), added)
		for path, added in after["files"].items()
		if added > before["files"].get(path, 0)
	}
	problems = [
		f"{path}: {was} lines of ours on record, {now} now (+{now - was}). {ADVICE.capitalize()}."
		for path, (was, now) in grown.items()
		if now - was > CALLING_LINES
	]
	heavier = total(after) - total(before)
	more_files = len(after["files"]) - len(before["files"])
	if heavier > 0 or (more_files > 0 and grown):
		where = ", ".join(f"{path} (+{now - was})" for path, (was, now) in grown.items())
		problems.append(
			f"All files: {describe(before)} on record, {describe(after)} now. Grown: {where}. "
			f"These numbers only go down: {ADVICE}, and take out of their files as much as the calls add."
		)
	return problems


def read_previous_record(ref: str, repo: Path = ROOT) -> dict | None:
	"""The record before its last change, so that nobody makes room by writing a higher one."""
	changes = git("log", "-1", "--format=%H", ref, "--", RECORD, repo=repo).split()
	text = read_file(f"{changes[0]}^", RECORD, repo) if changes else None
	return json.loads(text) if text else None


def check_weight(ref: str = "HEAD", repo: Path = ROOT) -> list[str]:
	upstream = find_merged_upstream(ref, repo)
	text = read_file(ref, RECORD, repo)
	if text is None:
		return [f"{RECORD} is missing: python3 scripts/neoffice_guards.py record"]
	record = json.loads(text)
	if record["upstream"] != upstream:
		return [
			f"{RECORD} was read against {record['upstream'][:9]}, and upstream is merged up to {upstream[:9]}: "
			"python3 scripts/neoffice_guards.py record, then commit it."
		]
	previous = read_previous_record(ref, repo)
	if previous and previous["upstream"] == upstream and (raised := weigh(previous, record)):
		return [f"The record itself was raised. {problem}" for problem in raised]
	weight = measure(upstream, ref, repo)
	print(f"Weight on upstream {upstream[:9]}: {describe(weight)} (record: {describe(record)}).")
	return weigh(record, weight)


def write_record(ref: str = "HEAD", repo: Path = ROOT) -> list[str]:
	upstream = find_merged_upstream(ref, repo)
	weight = measure(upstream, ref, repo)
	path = repo / RECORD
	before = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
	if before and before["upstream"] == upstream and (problems := weigh(before, weight)):
		return problems
	if before:
		print(f"Before, against {before['upstream'][:9]}: {describe(before)}.")
	path.write_text(json.dumps(weight, indent="\t") + "\n", encoding="utf-8")
	print(f"Written, against {upstream[:9]}: {describe(weight)}.")
	return []


def list_doctypes(ref: str, repo: Path = ROOT) -> dict[str, str]:
	"""{path of its folder: name of the doctype}, the name as its JSON says it."""
	paths = [
		path
		for path in git("ls-tree", "-r", "--name-only", ref, repo=repo).splitlines()
		if DOCTYPE.search(path)
	]
	return {path: path.rsplit("/", 2)[1] for path in paths}


def read_reasons(text: str) -> tuple[dict[str, str], list[str]]:
	"""{doctype: why the ERP has none}, and the names written twice."""
	reasons, twice = {}, []
	for line in text.splitlines():
		cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
		if not line.startswith("| `") or len(cells) != 2:
			continue
		name = cells[0].strip("`")
		if name in reasons:
			twice.append(name)
		reasons[name] = cells[1]
	return reasons, twice


def judge_reasons(own: list[str], text: str) -> list[str]:
	reasons, twice = read_reasons(text)
	problems = [
		f"{name}: a doctype of ours with no line in {REASONS}. Say why the ERP, the theme and upstream have none that "
		"holds this, or keep the data in the one that does."
		for name in own
		if name not in reasons
	]
	problems += [
		f"{name}: its reason in {REASONS} says too little ({len(reasons[name])} characters)."
		for name in own
		if name in reasons and len(reasons[name].removeprefix(TO_SETTLE).strip()) < SHORTEST_REASON
	]
	problems += [
		f"{name}: a line in {REASONS}, and no such doctype of ours." for name in reasons if name not in own
	]
	return problems + [f"{name}: two lines in {REASONS}." for name in twice]


def check_doctypes(ref: str = "HEAD", repo: Path = ROOT) -> list[str]:
	upstream = find_merged_upstream(ref, repo)
	theirs = set(list_doctypes(upstream, repo).values())
	own = [
		json.loads(read_file(ref, path, repo))["name"]
		for path, folder in list_doctypes(ref, repo).items()
		if folder not in theirs
	]
	text = read_file(ref, REASONS, repo) or ""
	unsettled = [name for name, reason in read_reasons(text)[0].items() if reason.startswith(TO_SETTLE)]
	print(f"Doctypes of ours: {len(own)}. To settle: {', '.join(unsettled) or 'none'}.")
	return judge_reasons(own, text)


def main() -> int:
	parser = argparse.ArgumentParser(
		description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
	)
	parser.add_argument("action", choices=("check", "record"))
	parser.add_argument("--ref", default="HEAD")
	args = parser.parse_args()
	problems = (
		write_record(args.ref)
		if args.action == "record"
		else check_weight(args.ref) + check_doctypes(args.ref)
	)
	for problem in problems:
		print(f"REFUSED  {problem}", file=sys.stderr)
	return 1 if problems else 0


if __name__ == "__main__":
	raise SystemExit(main())
