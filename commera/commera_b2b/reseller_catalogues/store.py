# //// Neoffice — added file (no upstream equivalent). Where the files of catalogues and feeds are kept.
"""A private folder of the site, under a name that says nothing. No `File` document: it would give the file an address that
outlives the access. A backup does not need them, they are made again."""

import hashlib
import os
import re
import secrets
import time

import frappe

FOLDER = "reseller_catalogues"
KEY = re.compile(r"[a-z]{3,7}")


def get_path(kind: str, name: str, extension: str) -> str:
	"""`kind`: "book", "feed" or "sheet". The name is hashed: nothing a person wrote reaches a path."""
	if not KEY.fullmatch(kind) or not re.fullmatch(r"[a-z0-9]{2,5}", extension):
		raise ValueError("not a file of ours")
	digest = hashlib.sha256(f"{kind}:{name}".encode()).hexdigest()[:40]
	return frappe.get_site_path("private", FOLDER, kind, f"{digest}.{extension}")


def write(kind: str, name: str, extension: str, content: bytes) -> None:
	"""Written beside its place, then moved over it: a reader gets the old file or the new one, never half of one."""
	path = get_path(kind, name, extension)
	os.makedirs(os.path.dirname(path), exist_ok=True)
	temporary = f"{path}.{secrets.token_hex(4)}.tmp"
	try:
		with open(temporary, "wb") as handle:
			handle.write(content)
		os.replace(temporary, path)
	finally:
		if os.path.exists(temporary):
			os.remove(temporary)


def read(kind: str, name: str, extension: str) -> bytes | None:
	path = get_path(kind, name, extension)
	if not os.path.isfile(path):
		return None
	with open(path, "rb") as handle:
		return handle.read()


def exists(kind: str, name: str, extension: str) -> bool:
	return os.path.isfile(get_path(kind, name, extension))


def remove(kind: str, name: str) -> None:
	stem = os.path.splitext(get_path(kind, name, "bin"))[0]
	folder = os.path.dirname(stem)
	if not os.path.isdir(folder):
		return
	for entry in os.listdir(folder):
		if entry.startswith(os.path.basename(stem) + "."):
			os.remove(os.path.join(folder, entry))


def remove_old(kind: str, days: int) -> None:
	folder = os.path.dirname(get_path(kind, "", "bin"))
	oldest = time.time() - days * 86400
	for entry in os.scandir(folder) if os.path.isdir(folder) else ():
		if entry.is_file() and entry.stat().st_mtime < oldest:
			os.remove(entry.path)
