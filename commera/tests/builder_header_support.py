# //// Neoffice — added file (no upstream equivalent)
"""The shop's own header and footer in a test: its pages wear the Builder's bar and footer when they are configured
(shop_chrome.py), so a test of the shop's header or footer stands in a Builder without one."""

from contextlib import contextmanager
from unittest.mock import patch

from frappe.utils import jinja

HEADER, FOOTER = "render_site_header", "render_site_footer"


@contextmanager
def _without(*parts):
	"""Theme environments are overlays of the jinja environment and share its globals. Frappe makes another one from the
	hooks when the user of the request changes, as for the picture of a theme: it has none of these parts either."""
	absent = {part: lambda **kwargs: "" for part in parts}
	get_hooks = jinja.get_jinja_hooks

	def get_hooks_without():
		methods, filters = get_hooks()
		return {**(methods or {}), **absent}, filters

	first = jinja.get_jenv().globals
	own = {part: first[part] for part in parts if part in first}
	with patch.object(jinja, "get_jinja_hooks", get_hooks_without), patch.dict(first, absent):
		try:
			yield
		finally:
			last = jinja.get_jenv().globals
			for part in parts:
				last.pop(part, None)
			last.update(own)


def without_builder_header():
	return _without(HEADER)


def without_builder_footer():
	"""The shop's own footer: the site's footer (the Builder's) takes its place wherever one is configured."""
	return _without(FOOTER)


def without_builder_chrome():
	"""Both the shop's own header and the shop's own footer."""
	return _without(HEADER, FOOTER)
