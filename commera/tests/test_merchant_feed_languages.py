# //// Neoffice — added file (no upstream equivalent): the feed of a language of the website profile (`/de/feeds/…`).
from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.utils import get_url

from commera import merchant_feed_languages as languages
from commera.api.admin.google_feed import get_feed_report
from commera.merchant_feed import FEED_PATH, GOOGLE_NAMESPACE
from commera.merchant_feed_languages import Text
from commera.tests import test_merchant_feed, webshop_stand_ins
from commera.tests.test_merchant_feed_rules import FeedRulesCase, settings
from commera.tests.test_theme_content import FakeTheme, theme_installed
from commera.webshop_catalog.fields import install_fields

G = f"{{{GOOGLE_NAMESPACE}}}"
NAME, LONG, SHORT = "web_item_name", "web_long_description", "short_description"
SOURCES = {NAME: "Encre", LONG: "<p>Une encre noire</p>", SHORT: "Noire"}
PERSON = {NAME: Text("Tinte", True), LONG: Text("<p>Eine Tinte</p>", True), SHORT: Text("Schwarz", True)}


class FeedTheme(FakeTheme):
	"""The theme's content translations of a site that also speaks German."""

	DOCTYPE = "Content Translation"
	PUBLISH_AT_ONCE = "Publish at once"
	HUMAN_STATUSES = ("Reviewed", "Edited")
	MACHINE_STATUSES = ("Machine", "Stale", "Failed")

	def __init__(self, language, texts, publication=PUBLISH_AT_ONCE):
		super().__init__(language, {key: text.text for key, text in texts.items()})
		self.texts = texts
		self.publication = publication

	def content_language(self):
		return getattr(frappe.local, "content_language", None) or self.language

	def site_languages(self):
		return {"de": {"publication": self.publication}}

	def translated_documents(self, doctype, names):
		"""The theme's rule: every main text that has a source has its translation."""
		if doctype != "Website Item":
			return {"de": set()}
		done = set()
		for name in names:
			row = frappe.db.get_value(doctype, name, [NAME, LONG, SHORT], as_dict=True)
			if all((doctype, name, field) in self.texts for field, source in row.items() if source):
				done.add(name)
		return {"de": done}


class TestTheFeedOfALanguage(FeedRulesCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		created = webshop_stand_ins.ensure()
		cls.addClassCleanup(webshop_stand_ins.drop, created)
		install_fields("descriptions")

	def setUp(self):
		super().setUp()
		self.texts = {}
		self.addCleanup(
			lambda: hasattr(frappe.local, "content_language") and delattr(frappe.local, "content_language")
		)

	def make_german_product(self, label, translated=None, **item):
		"""A product with French texts, on the shop and on its Website Item, and what is translated of them."""
		name, codes = self.make_product(label, {"M": (80, None), "L": (90, None)})
		style = test_merchant_feed.TestMerchantFeed.use_own_style(self, name, f"{label}-STYLE")
		frappe.db.set_value("Item", style, {"custom_long_description": SOURCES[LONG], **item})
		website_item = frappe.get_doc(
			{"doctype": "Website Item", "item_code": style, "route": f"zz-{style}".lower(), **SOURCES}
		).insert(ignore_permissions=True)
		# What the feed reads, whatever the webshop's own hooks made of the page.
		frappe.db.set_value("Website Item", website_item.name, {"published": 1, **SOURCES})
		frappe.db.set_value("Style Attribute Variant", name, "is_published", 1)
		for field, text in (PERSON if translated is None else translated).items():
			self.texts[("Website Item", website_item.name, field)] = text
		return name, codes, style, website_item.name

	@contextmanager
	def theme(self, language="de"):
		def read(doctype, names, fieldnames, _language):
			return {
				(name, field): self.texts[(doctype, name, field)]
				for name in names
				for field in fieldnames
				if (doctype, name, field) in self.texts
			}

		with (
			theme_installed(FeedTheme(language, self.texts)),
			patch.object(languages, "read_public", side_effect=read),
		):
			yield

	def german(self, name):
		with self.theme():
			return self.items_of(name)

	def german_report(self):
		with self.theme():
			return self.report()

	def test_it_says_the_product_in_german_and_links_the_german_page(self):
		name, codes, _style, _website_item = self.make_german_product("DE-ALL")

		items = self.german(name)

		self.assertEqual(set(items), set(codes.values()))
		item = items[codes["M"]]
		self.assertEqual(item.findtext("title"), "Tinte")
		self.assertEqual(item.findtext("description"), "Eine Tinte")
		self.assertEqual(item.findtext(f"{G}item_group_title"), "Tinte")
		self.assertTrue(item.findtext("link").startswith(get_url("/de/products/")))

	def test_a_product_with_one_text_missing_is_left_out_and_counted(self):
		before = self.german_report()
		for label, field in (("NAME", NAME), ("LONG", LONG), ("SHORT", SHORT)):
			with self.subTest(field):
				partly = {other: text for other, text in PERSON.items() if other != field}
				name, *_rest = self.make_german_product(f"DE-NO-{label}", partly)
				self.assertEqual(self.german(name), {})

		after = self.german_report()

		self.assertEqual(self.left_out(after, "not_translated") - self.left_out(before, "not_translated"), 6)
		self.assertEqual(after["sent"], before["sent"])

	def test_a_product_with_no_website_item_is_left_out(self):
		name, _codes = self.make_product("DE-NONE", {"M": (80, None)})

		self.assertEqual(self.german(name), {})

	def test_what_an_earlier_reason_leaves_out_is_not_counted_as_untranslated(self):
		before = self.german_report()
		_name, codes, *_rest = self.make_german_product("DE-OUT", {})
		for code in codes.values():
			self.exclude_item(code)

		after = self.german_report()

		self.assertEqual(self.left_out(after, "excluded") - self.left_out(before, "excluded"), 2)
		self.assertEqual(self.left_out(after, "not_translated"), self.left_out(before, "not_translated"))

	def test_the_items_own_description_must_be_translated_when_the_page_shows_it(self):
		name, codes, style, _website_item = self.make_german_product(
			"DE-OWN", custom_long_description="", description="<p>Une encre pour imprimante</p>"
		)
		self.assertEqual(self.german(name), {})

		self.texts[("Item", style, "description")] = Text("<p>Druckertinte</p>", True)

		self.assertEqual(self.german(name)[codes["M"]].findtext("description"), "Druckertinte")

	def test_a_text_no_person_read_is_declared_as_made_by_a_model(self):
		machine = {**PERSON, NAME: Text("Tinte", False), LONG: Text("<p>Eine Tinte</p>", False)}
		name, codes, *_rest = self.make_german_product("DE-MACHINE", machine)

		item = self.german(name)[codes["M"]]

		for tag, content in (("structured_title", "Tinte"), ("structured_description", "Eine Tinte")):
			with self.subTest(tag):
				made = item.find(f"{G}{tag}")
				self.assertEqual(made.findtext(f"{G}digital_source_type"), "trained_algorithmic_media")
				self.assertEqual(made.findtext(f"{G}content"), content)

	def test_a_text_a_person_read_is_not(self):
		name, codes, *_rest = self.make_german_product("DE-PERSON", {**PERSON, NAME: Text("Tinte", False)})

		item = self.german(name)[codes["M"]]

		self.assertIsNotNone(item.find(f"{G}structured_title"))
		self.assertIsNone(item.find(f"{G}structured_description"))

	def test_the_feed_of_the_shops_own_language_sends_them_all_as_before(self):
		name, codes, *_rest = self.make_german_product("FR", {})

		with self.theme(None):
			item = self.items_of(name)[codes["M"]]

		self.assertEqual(item.findtext("description"), "Une encre noire")
		self.assertNotIn("/de/", item.findtext("link"))
		self.assertIsNone(item.find(f"{G}structured_title"))

	def test_the_report_of_a_language_says_what_is_missing_in_it(self):
		self.use_settings(settings())
		self.make_german_product("DE-REPORT", {})
		with (
			self.theme(None),
			patch.object(languages, "get_untranslated_legal_pages", return_value=["privacy-policy"]),
		):
			plain = get_feed_report()
			german = get_feed_report("de")

		self.assertEqual(plain["languages"], ["de"])
		self.assertNotIn("missing", plain)
		self.assertTrue(german["address"].endswith(f"/de{FEED_PATH}"))
		self.assertGreaterEqual(german["missing"]["products"], 2)
		self.assertEqual(german["missing"]["legal_pages"], ["privacy-policy"])
		# The shop's own texts are translated in German: nothing is said of them.
		self.assertNotIn("shop_texts", german["missing"])
		self.assertFalse(
			hasattr(frappe.local, "content_language"), "the request speaks its own language again"
		)

	def test_a_language_the_site_does_not_speak_has_no_report(self):
		with self.theme(None):
			self.assertRaises(frappe.DoesNotExistError, get_feed_report, "it")

	def test_a_failure_of_the_theme_does_not_empty_the_feed(self):
		self.make_german_product("DE-DOWN")
		with self.theme(), patch.object(FeedTheme, "translated_documents", side_effect=RuntimeError):
			self.assertRaises(RuntimeError, self.report)


class TestWhatAVisitorMayRead(FeedRulesCase):
	"""On a site that has the theme: its own rows, whoever asks for the feed."""

	def test_a_text_waiting_for_its_review_is_not_read_even_for_an_administrator(self):
		try:
			from neoffice_theme import localized
		except ImportError:
			self.skipTest("this site has no Neoffice theme")
		style = self.make_item("DE-REVIEW")
		for field, status, origin in (
			("description", "Machine", "Machine"),
			("item_name", "Reviewed", "Machine"),
		):
			row = frappe.new_doc(localized.DOCTYPE)
			row.update({"ref_doctype": "Item", "ref_name": style, "row_name": "", "fieldname": field})
			row.update({"language": "de", "text": "Tinte", "status": status, "origin": origin})
			row.name = frappe.generate_hash(length=12)
			row.db_insert()

		read = {}
		for publication in (localized.REVIEW_FIRST, localized.PUBLISH_AT_ONCE):
			with patch.object(localized, "site_languages", return_value={"de": {"publication": publication}}):
				read[publication] = languages.read_public("Item", [style], ("description", "item_name"), "de")

		self.assertEqual(read[localized.REVIEW_FIRST], {(style, "item_name"): Text("Tinte", True)})
		self.assertEqual(
			read[localized.PUBLISH_AT_ONCE],
			{(style, "item_name"): Text("Tinte", True), (style, "description"): Text("Tinte", False)},
		)
