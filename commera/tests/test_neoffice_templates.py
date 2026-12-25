# //// Neoffice — added file (no upstream equivalent)
"""What the loaders of Commera's templates change on the way (neoffice_templates.py), upstream's own files left as they are."""

import os
from unittest.mock import patch

import frappe
from babel.messages.pofile import read_po
from frappe.tests import IntegrationTestCase
from jinja2 import Environment, TemplateNotFound

from commera.shop_themes import theme_resolver

COMMERA = f"{os.sep}commera{os.sep}templates{os.sep}"


def load(name):
	"""The source of a template and the file it came from, by the loaders a request uses."""
	frappe.local.jloader = None
	loader = frappe.get_jloader()
	return loader.get_source(Environment(loader=loader), name)[:2]


class TestNeofficeTemplates(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(setattr, frappe.local, "jloader", None)

	# Frappe's sign-in e-mails, in our fork of `suite`, import "templates/emails/macros.html" without saying whose it is.
	def test_the_email_macros_of_another_app_are_never_answered_with_commeras(self):
		try:
			_source, path = load("templates/emails/macros.html")
		except TemplateNotFound:
			return
		self.assertNotIn(COMMERA, path)

	# The webshop's product page includes these two by the same bare name, and would draw Commera's with its own products.
	def test_the_carousels_of_the_webshop_are_never_answered_with_commeras(self):
		for name in ("product_carousel.html", "brand_carousel.html"):
			with self.subTest(name):
				try:
					_source, path = load(f"templates/includes/{name}")
				except TemplateNotFound:
					pass
				else:
					self.assertNotIn(COMMERA, path)
				self.assertIn(COMMERA, load(f"commera/templates/includes/{name}")[1])

	def test_commeras_own_emails_find_their_macros_by_their_full_name(self):
		source, path = load("commera/templates/emails/macros.html")
		self.assertIn(COMMERA, path)
		self.assertIn("macro layout", source)

	def test_the_other_emails_of_commera_are_still_found_by_their_bare_name(self):
		self.assertIn(COMMERA, load("templates/emails/commera_order_shipped.html")[1])

	def test_a_theme_file_kept_in_desk_asks_for_the_folder_our_servers_serve(self):
		kept = frappe._dict(content='<script src="/assets/commera/js/vendor/alpine.min.js"></script>')
		with patch.object(theme_resolver, "get_record", return_value=kept):
			source = theme_resolver.read_template_source("record://A Theme/pages/index.html")[0]

		self.assertIn("/assets/commera/js/lib/alpine.min.js", source)
		self.assertNotIn("/vendor/", source)

	def test_a_reduced_price_has_its_own_word(self):
		"""Every app shares one catalogue: a bare « Sale » said « Vente », the sales transaction of another app."""
		source, _path = load("commera/templates/emails/macros.html")
		self.assertNotIn('_("Sale")', source)
		self.assertIn('_("Sale", context="Price tag")', source)
		for language, word in {"fr": "Soldé", "de": "Aktion", "it": "In saldo"}.items():
			with open(frappe.get_app_path("commera", "locale", f"{language}.po"), "rb") as catalogue:
				self.assertEqual(read_po(catalogue).get("Sale", context="Price tag").string, word)
