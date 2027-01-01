#!/usr/bin/env python3
# //// Neoffice — added file (no upstream equivalent): three guards of the fork, run by .github/workflows/neoffice-guards.yml.
"""What we add to upstream's files only goes down, each doctype of ours says why the ERP has none, and each template of
ours drawn in place of upstream's names the text of theirs it was compared with (`record` and `read` write it down)."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = "scripts/neoffice_upstream_weight.json"
REASONS = "NEOFFICE_OWN_DOCTYPES.md"
TEMPLATES_READ = "scripts/neoffice_templates_read.json"
OVERLAY, THEMES = "commera/theme_overlay/", "commera/themes/"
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
# What a template draws from: a whole file, or the macros it names.
PIECES = re.compile(r"""{%[-+]?\s*(?:include|import|from)\s*["']([^"']+)["'](?:\s*import\s([^%]*))?""")
ADVICE = "put this code in a file of ours, called by one line"


def git(*args: str, repo: Path = ROOT) -> str:
	return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def read_file(ref: str, path: str, repo: Path = ROOT) -> str | None:
	found = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, text=True)
	return found.stdout if found.returncode == 0 else None


def holds(ref: str, path: str, repo: Path = ROOT) -> bool:
	return bool(git("ls-tree", "--name-only", ref, "--", path, repo=repo))


def find_merged_upstream(ref: str = "HEAD", repo: Path = ROOT) -> str:
	"""The last commit of upstream we merged, here or in the branch this one was carried from: of the newest merge that joins
	our files and a history without them, the second parent."""
	for row in git("log", "--date-order", "--merges", "--format=%P", ref, repo=repo).splitlines():
		ours, theirs = row.split()[:2]
		if holds(ours, OURS_ONLY, repo) and not holds(theirs, OURS_ONLY, repo):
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
	theirs, held = list_doctypes(upstream, repo), list_doctypes(ref, repo)
	# A name upstream gives one of theirs is ours too when this tree holds both (ours is the one installed: modules.txt).
	moved = {folder for path, folder in theirs.items() if path not in held}
	own = [
		json.loads(read_file(ref, path, repo))["name"]
		for path, folder in held.items()
		if path not in theirs and folder not in moved
	]
	text = read_file(ref, REASONS, repo) or ""
	unsettled = [name for name, reason in read_reasons(text)[0].items() if reason.startswith(TO_SETTLE)]
	print(f"Doctypes of ours: {len(own)}. To settle: {', '.join(unsettled) or 'none'}.")
	return judge_reasons(own, text)


def list_blobs(ref: str, folder: str, repo: Path = ROOT) -> dict[str, str]:
	"""{path inside the folder: the hash of its text}."""
	rows = git("ls-tree", "-r", "-z", ref, "--", folder, repo=repo).split("\0")
	pairs = (row.split("\t", 1) for row in filter(None, rows))
	return {path.removeprefix(folder): facts.split()[2] for facts, path in pairs}


def list_pieces(source: str | None) -> set[tuple[str, str]]:
	"""(file, macro) of all a template draws from, no macro for a whole file; what the page it extends draws is its own."""
	return {
		(file, re.split(r"\s(?:as|with)\s", name)[0].strip(" -\n\t"))
		for file, macros in PIECES.findall(source or "")
		for name in macros.rstrip("+- \n").split(",")
	}


def list_all_pieces(page: str, read) -> set[tuple[str, str]]:
	"""(file, macro) of all a page draws from, down to the pieces of its pieces."""
	theme = page.split("/")[0]
	found, opened, to_open = set(), set(), {page}
	while to_open:
		opened |= to_open
		pieces = {(f"{theme}/{file}", macro) for path in to_open for file, macro in list_pieces(read(path))}
		found |= pieces
		to_open = {file for file, _macro in pieces} - opened
	return found


def list_watched(ref: str, upstream: str, repo: Path = ROOT) -> dict[str, list[str]]:
	"""{a file of theirs whose change does not reach our pages by itself: the pages of ours to carry it to}. Beside each
	page we replace: a piece it draws from and ours does not."""

	def read_ours(path):
		return read_file(ref, f"{OVERLAY}{path}", repo) or read_file(ref, f"{THEMES}{path}", repo)

	def read_theirs(path):
		return read_file(upstream, f"{THEMES}{path}", repo)

	watched = {}
	for page in list_blobs(ref, OVERLAY, repo):
		left = list_all_pieces(page, read_theirs) - list_all_pieces(page, read_ours)
		for path in {page} | {file for file, _macro in left}:
			watched.setdefault(path, []).append(page)
	return watched


def check_templates(ref: str = "HEAD", repo: Path = ROOT) -> list[str]:
	upstream = find_merged_upstream(ref, repo)
	ours, watched = list_blobs(ref, OVERLAY, repo), list_watched(ref, upstream, repo)
	theirs, here = list_blobs(upstream, THEMES, repo), list_blobs(ref, THEMES, repo)
	read = json.loads(read_file(ref, TEMPLATES_READ, repo) or "{}")
	print(
		f"Templates of ours drawn in place of upstream's: {len(ours)}; files of theirs to read: {len(watched)}."
	)
	problems = []
	for path in ours:
		if path not in theirs:
			problems.append(
				f"{OVERLAY}{path}: upstream has no {THEMES}{path} for it to replace. A page of ours alone is added to {THEMES}."
			)
		elif here.get(path) != theirs[path]:
			problems.append(
				f"{THEMES}{path}: nobody is shown this file, {OVERLAY}{path} is, and it is not upstream's text of "
				f"{upstream[:9]}. A change of ours goes into our file, and theirs takes its text back. A change of upstream's "
				f"that came another way than a merge (a cherry-pick, a squash) is never undone: merge it."
			)
	for path, pages in watched.items():
		if path in theirs and read.get(path) != theirs[path]:
			seen = f"git diff {read[path][:12]} {theirs[path][:12]}" if path in read else "read it whole"
			problems.append(
				f"{THEMES}{path}: upstream's text is not the one we read, and ours is drawn without it ({seen}). Carry "
				f"what we lack to {', '.join(OVERLAY + page for page in pages)}, then: python3 scripts/neoffice_guards.py read {path}"
			)
	return problems + [
		f"{TEMPLATES_READ}: {path} is no longer a file to read: take its line out."
		for path in read
		if path not in watched
	]


def write_templates_read(paths: list[str], ref: str = "HEAD", repo: Path = ROOT) -> list[str]:
	"""Each file is named by the person who read it, and what upstream changed in it is shown again."""
	upstream = find_merged_upstream(ref, repo)
	watched, theirs = list_watched(ref, upstream, repo), list_blobs(upstream, THEMES, repo)
	paths = [path.removeprefix(OVERLAY).removeprefix(THEMES) for path in paths]
	if not paths:
		return ["Name the templates of upstream's you read."]
	if unknown := [path for path in paths if path not in watched or path not in theirs]:
		return [f"{path}: no page of ours is drawn in place of this file of upstream's." for path in unknown]
	file = repo / TEMPLATES_READ
	read = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
	for path in paths:
		if read.get(path, theirs[path]) != theirs[path]:
			print(git("diff", read[path], theirs[path], repo=repo))
	read = {path: text for path, text in read.items() if path in watched} | {
		path: theirs[path] for path in paths
	}
	file.write_text(json.dumps(dict(sorted(read.items())), indent="\t") + "\n", encoding="utf-8")
	return []


def main() -> int:
	parser = argparse.ArgumentParser(
		description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
	)
	parser.add_argument("action", choices=("check", "record", "read"))
	parser.add_argument("templates", nargs="*", help="read: the templates of upstream's that were read")
	parser.add_argument("--ref", default="HEAD")
	args = parser.parse_args()
	if args.ref == "HEAD" and (Path(git("rev-parse", "--absolute-git-dir").strip()) / "MERGE_HEAD").exists():
		parser.error(
			"a merge is under way, and this reads commits: commit it first, then run this before the push. "
			"The merge of somebody else in this folder: add --ref <commit>."
		)
	if args.action == "read":
		problems = write_templates_read(args.templates, args.ref)
	elif args.action == "record":
		problems = write_record(args.ref)
	else:
		problems = check_weight(args.ref) + check_doctypes(args.ref) + check_templates(args.ref)
	for problem in problems:
		print(f"REFUSED  {problem}", file=sys.stderr)
	return 1 if problems else 0


if __name__ == "__main__":
	raise SystemExit(main())
