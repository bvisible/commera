# //// Neoffice — added file (no upstream equivalent): the storefront is light only (2026-12-15). Our Builder pages have no dark
# //// mode, so a shop that turned dark on a visitor's device sat next to light pages of the same site. Dark comes back as one
# //// decision, for the shop and the Builder together.
import json
import os

import frappe
from frappe.tests import IntegrationTestCase

APP_ROOT = frappe.get_app_path("commera")
BASE = "themes/commera_standard/components/base.html"
PRIVATE_PAGE = "templates/storefront_private.html"
SETTINGS = "shop_themes/doctype/commera_standard_settings/commera_standard_settings.json"


def read(relative_path):
	with open(os.path.join(APP_ROOT, relative_path)) as source_file:
		return source_file.read()


def render_head(color_scheme):
	"""The base template up to the end of its first script, as the theme with `color_scheme` would render it."""
	source = read(BASE)
	head = source[: source.index("</script>") + len("</script>")]
	localization = frappe._dict(language=frappe._dict(code="fr", direction="ltr"))
	return frappe.render_template(  # nosemgrep: frappe-ssti
		head, {"localization": localization, "theme": {"color_scheme": color_scheme}}
	)


class TestTheStorefrontStaysLight(IntegrationTestCase):
	def test_every_choice_of_the_colour_scheme_gives_a_light_page(self):
		for color_scheme in ("System", "Light", "Dark", None):
			with self.subTest(color_scheme=color_scheme):
				self.assertIn('data-color-scheme="Light"', render_head(color_scheme))

	def test_the_page_never_reads_the_device_for_a_dark_mode(self):
		for color_scheme in ("System", "Dark"):
			with self.subTest(color_scheme=color_scheme):
				head = render_head(color_scheme)

				self.assertNotIn("prefers-color-scheme", head)
				self.assertNotIn("matchMedia", head)
				self.assertIn("dataset.theme = 'light'", head)

	def test_the_closed_shop_page_stays_light_on_a_dark_device(self):
		page = read(PRIVATE_PAGE)

		self.assertNotIn("prefers-color-scheme", page)
		self.assertIn("color-scheme: light;", page)
		self.assertNotIn("color-scheme: light dark", page)

	def test_the_merchant_is_not_offered_a_choice_that_does_nothing(self):
		fields = {field["fieldname"]: field for field in json.loads(read(SETTINGS))["fields"]}

		self.assertEqual(fields["color_scheme"].get("hidden"), 1)
