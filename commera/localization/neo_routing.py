# //// Neoffice — added file (no upstream equivalent)
"""Which function a request of the API runs, by its own name. The doors of the shop (neo_storefront_access.py,
storefront_access.py) know a function by that name, and Frappe reaches it under others.
And the language of a page whose prefix the Neoffice theme read first: it takes "/de" off the path and keeps it in
frappe.local (language_prefix, content_language), so Commera sees an address without a language."""

import re

import frappe

RPC_PATH = re.compile(r"^/api/(v1/|v2/)?method/(.+)$")


def get_api_method() -> str:
	"""A `cmd` parameter wins over the address, as in frappe.app. "" for a request that runs no method."""
	if cmd := frappe.form_dict.cmd:
		return find_own_name(cmd) if isinstance(cmd, str) else ""
	request = getattr(frappe.local, "request", None)
	match = request and RPC_PATH.match(request.path)
	if not match:
		return ""
	version, (name, _slash, rest) = match.group(1), match.group(2).partition("/")
	if version == "v2/" and rest:  # /api/v2/method/<doctype>/<method>
		return find_own_name(rest.split("/")[0], doctype=name)
	return find_own_name(name)


def get_page_language(localized) -> str:
	"""Without what the theme read, Commera would put its default language back: a German page with French words, and a
	shop whose site speaks English in the words of the main one. An address that names a language still decides."""
	from commera import shop

	if read := getattr(frappe.local, "content_language", None):
		return read
	own = not localized.canonical_prefix and (shop.get_profile() or {}).get("language")
	return own or localized.localization.language.code


def keep_read_prefix(location: str) -> str:
	"""A redirect raised in before_request, under the prefix the theme read. The theme puts it back in after_request, which
	Frappe 15 does not run for such a redirect: /de/account led to the French account. Frappe 16 runs it, and finds it there."""
	from commera.localization.routing import is_page_path, keep_language_prefix

	prefix = getattr(frappe.local, "language_prefix", None)
	return keep_language_prefix(location, prefix) if prefix and is_page_path(location) else location


def find_own_name(name: str, doctype: str | None = None) -> str:
	"""The name as it is when it leads to no function of an app: a method of Frappe's own (login, ping), a server
	script, or nothing, which Frappe tells the caller."""
	try:
		if doctype:
			from frappe.modules.utils import load_doctype_module

			name = f"{load_doctype_module(doctype).__name__}.{name}"
		name = frappe.override_whitelisted_method(name)
		if "." not in name or name.split(".")[0] not in frappe.get_installed_apps():
			return name
		function = frappe.get_attr(name)
	except Exception:
		return name
	return f"{function.__module__}.{function.__qualname__}" if callable(function) else name
