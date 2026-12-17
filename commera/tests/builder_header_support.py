# //// Neoffice — added file (no upstream equivalent)
"""The shop's own header and footer in a test: its pages wear the Builder's bar and footer when they are configured
(shop_chrome.py), so a test of the shop's header or footer stands in a Builder without one."""

from unittest.mock import patch

from frappe.utils.jinja import get_jenv


def without_builder_header():
	"""Theme environments are overlays of this jinja environment and share its globals."""
	return patch.dict(get_jenv().globals, {"render_site_header": lambda **kwargs: ""})


def without_builder_footer():
	"""The shop's own footer: the site's footer (the Builder's) takes its place wherever one is configured."""
	return patch.dict(get_jenv().globals, {"render_site_footer": lambda **kwargs: ""})


def without_builder_chrome():
	"""Both the shop's own header and the shop's own footer."""
	return patch.dict(
		get_jenv().globals,
		{"render_site_header": lambda **kwargs: "", "render_site_footer": lambda **kwargs: ""},
	)
