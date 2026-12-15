# //// Neoffice — added file (no upstream equivalent)
"""The shop's own header in a test: its pages wear the Builder's bar when one is configured (shop_chrome.py), so a
test of the shop's header stands in a Builder without one."""

from unittest.mock import patch

from frappe.utils.jinja import get_jenv


def without_builder_header():
	"""Theme environments are overlays of this jinja environment and share its globals."""
	return patch.dict(get_jenv().globals, {"render_site_header": lambda **kwargs: ""})
