# //// Neoffice — added file (no upstream equivalent)
"""Every app shares one catalogue: beside the address already typed, the checkout said « Rendu », the money a till gives back."""

import re
from pathlib import Path
from unittest.mock import patch

import frappe
from babel.messages.pofile import read_po
from frappe.tests import IntegrationTestCase

from commera.localization.neo_untranslated import get_drawn

APP = Path(frappe.get_app_path("commera"))
WORDS = {"fr": "Modifier", "de": "Ändern", "it": "Modifica"}
OF_THE_TILL = "WORD OF THE TILL"
CONTEXT = "Edit a choice"
BARE = re.compile(r"""\b_{1,2}\(\s*["']Change["']\s*\)""")


class TestAWordAnotherAppOwns(IntegrationTestCase):
	def test_the_checkout_offers_to_edit_the_address_in_the_buyers_language(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for language, word in WORDS.items():
			with self.subTest(language):
				self.assertEqual(self.read_button(language), word)

	def read_button(self, language: str) -> str:
		"""The checkout's button, on a site where another app gave « Change » alone a word of its own."""
		frappe.local.lang = language
		with open(APP / "locale" / f"{language}.po", "rb") as catalogue:
			ours = read_po(catalogue).get("Change", context=CONTEXT)
		served = {"Change": OF_THE_TILL, f"Change:{CONTEXT}": ours and ours.string}
		with patch("frappe.translate.get_all_translations", return_value=served):
			page = frappe.render_template(self.find_button(), {})
		return re.sub(r"<[^>]*>", "", page).strip()

	def find_button(self) -> str:
		source = (APP / "themes/commera_standard/pages/cart/checkout.html").read_text()
		return re.search(r'<button[^>]*@click="editing_address = true".*?</button>', source, re.S).group()

	def test_no_screen_of_the_shop_says_the_word_alone(self):
		files = [*get_drawn(APP.glob("themes/**/*.html")), *APP.glob("templates/**/*.html")]
		self.assertGreater(len(files), 50)
		self.assertEqual([str(f.relative_to(APP)) for f in files if BARE.search(f.read_text())], [])
