# //// Neoffice — added file (no upstream equivalent)
"""A question about a product: asked by a visitor on its page, answered by who runs the shop, shown on the page when the
merchant says so. The questions are kept by the Neoffice theme, which the bench may not have: a stand-in holds them here,
and the last class plays the whole of it where the theme is."""

import unittest
from contextlib import contextmanager
from email import message_from_string
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import UnitTestCase

from commera import customer_language, guest_forms, product_questions
from commera.api.admin import questions as admin
from commera.api.storefront.questions import ask
from commera.emails import notifications
from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
from commera.shop_themes.tests import test_commera_standard_catalog as theme_pages
from commera.tests.test_customer_language import ProfileTheme
from commera.tests.test_dashboard_refuses_the_others import acting_as
from commera.tests.test_product_details import ProductDetailPriceTestCase

SHOP_OWNER = "questions-shop-owner@example.com"
SHOP_STAFF = "questions-shop-staff@example.com"
BUYER = "questions-buyer@example.com"
ANSWERS = {"question": "Does it go in the dishwasher?", "full_name": "Alex Morand", "email": BUYER}
READ = {
	"name": "Q1",
	"tab": "to_answer",
	"text": "Hello. Does it go in the dishwasher?",
	"site_profile": "",
	"person": {"name": "Alex Morand", "email": BUYER, "phone": "", "customer": ""},
	"exchange": [],
}


def make_theme(**functions):
	return SimpleNamespace(
		is_ready=lambda: True,
		plain=str,
		file_question=Mock(),
		shown_for=Mock(return_value=[]),
		**functions,
	)


@contextmanager
def questions_kept_by(theme, *, repeated=False, reasons=()):
	seen = frappe._dict(repeated=repeated, reasons=list(reasons))
	with (
		patch.object(product_questions, "theme", return_value=theme),
		patch.object(guest_forms, "are_offered", return_value=True),
		patch.object(guest_forms, "check", return_value=seen) as check,
	):
		yield check


class ProductQuestionCase(ProductDetailPriceTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.theme = make_theme()
		self.route = self.make_priced_variant("ASKED", default_rate=24)
		self.page = frappe.db.get_value("Style Attribute Variant", {"route": self.route})
		(self.item_code,) = product_questions.get_sizes(
			[self.page]
		)  # the only one there is: the question is about it

	def make_people(self):
		create_user(SHOP_OWNER, COMMERA_ADMIN)
		create_user(SHOP_STAFF, COMMERA_USER)
		create_user(BUYER, "Customer")
		for user in (SHOP_OWNER, SHOP_STAFF, BUYER):
			frappe.clear_cache(user=user)

	def ask(self, **values):
		with self.set_user("Guest"):
			ask(**{"product": self.page, **ANSWERS, **values})


class TestAVisitorAsks(ProductQuestionCase):
	def test_the_question_is_filed_under_the_product_with_who_asks(self):
		with questions_kept_by(self.theme) as check:
			self.ask(phone="079 000 00 00", token="T1", elapsed="9000", captcha="c")

		sent = check.call_args.kwargs
		self.assertEqual(check.call_args.args, (guest_forms.QUESTION,))
		self.assertEqual((sent["token"], sent["elapsed"], sent["captcha"]), ("T1", "9000", "c"))
		filed = self.theme.file_question.call_args.kwargs
		self.assertEqual((filed["item_code"], filed["text"]), (self.item_code, ANSWERS["question"]))
		self.assertEqual(
			(filed["email"], filed["full_name"], filed["phone"]), (BUYER, "Alex Morand", "079 000 00 00")
		)
		self.assertEqual((filed["language"], filed["reasons"]), ("en", []))
		self.assertIn(f"Display {self.route}", filed["subject"])

	def test_it_is_kept_in_the_language_of_its_page(self):
		# Italian is a language of the website profile: the shop does not list it, only the call's `_lang` says it.
		profile = patch("commera.localization.theme_content.get_engine", return_value=ProfileTheme())
		with questions_kept_by(self.theme), profile, self.set_user("Guest"):
			frappe.local.form_dict = frappe._dict(_lang="it")
			ask(product=self.page, **ANSWERS)
		filed = self.theme.file_question.call_args.kwargs
		self.assertEqual((frappe.local.lang, filed["language"]), ("en", "it"))

	def test_a_doubtful_one_is_filed_with_its_reasons_and_a_repeated_one_is_not(self):
		with questions_kept_by(self.theme, reasons=["token missing"]):
			self.ask()
		self.assertEqual(self.theme.file_question.call_args.kwargs["reasons"], ["token missing"])

		self.theme.file_question.reset_mock()
		with questions_kept_by(self.theme, repeated=True):
			self.assertIsNone(self.ask())
		self.theme.file_question.assert_not_called()

	def test_what_is_missing_is_said_and_nothing_is_kept(self):
		wrong = (
			{"question": "  "},
			{"question": "x" * (product_questions.QUESTION_MAX + 1)},
			{"full_name": ""},
			{"email": ""},
			{"email": "alex"},
			{"phone": "12ab"},
		)
		with questions_kept_by(self.theme) as check:
			for values in wrong:
				with self.subTest(values=str(values)[:40]), self.assertRaises(frappe.ValidationError):
					self.ask(**values)
			check.assert_not_called()
		self.theme.file_question.assert_not_called()

	def test_a_product_the_shop_does_not_show_is_not_asked_about(self):
		with questions_kept_by(self.theme):
			self.assertRaises(frappe.DoesNotExistError, self.ask, product="nothing")
			with patch.object(product_questions.shop, "sells_page", return_value=False):
				self.assertRaises(frappe.DoesNotExistError, self.ask)
			frappe.db.set_value("Style Attribute Variant", self.page, "is_published", 0)
			self.assertRaises(frappe.DoesNotExistError, self.ask)
		self.theme.file_question.assert_not_called()

	def test_an_item_of_another_product_is_not_taken_for_a_size(self):
		page = frappe._dict(sizes=["S", "M"], item_style="STYLE")
		self.assertEqual(product_questions.get_asked_item(page, "M"), "M")
		self.assertEqual(product_questions.get_asked_item(page, "SECRET-ITEM"), "STYLE")
		self.assertEqual(product_questions.get_asked_item(page, ""), "STYLE")

	def test_without_the_theme_the_form_is_not_there(self):
		with patch.object(guest_forms, "theme_installed", return_value=False):
			self.assertRaises(frappe.DoesNotExistError, self.ask)
			self.assertEqual(
				product_questions.get_product_questions({"id": self.page}), {"offered": False, "shown": []}
			)


class TestThePageOfTheProduct(ProductQuestionCase):
	render_page = theme_pages.IntegrationTestCommeraStandardCatalog.render
	restore_locals = theme_pages.IntegrationTestCommeraStandardCatalog.restore_locals

	def setUp(self):
		super().setUp()
		self.saved_request = getattr(frappe.local, "request", None)
		self.saved_form_dict = frappe.local.form_dict
		self.saved_lang = frappe.local.lang
		self.addCleanup(self.restore_locals)
		self.theme_context = {
			"theme_name": theme_pages.STARTER,
			"theme_type": "Sections",
			"names": [theme_pages.STARTER],
			"dirs": [theme_pages.STARTER_DIR],
			"apps": {theme_pages.STARTER: "commera"},
			"settings_doctype": None,
		}
		frappe.db.delete("Theme Layout", {"theme": theme_pages.STARTER})
		frappe.set_user("Guest")

	def read_page(self):
		status, html = self.render_page(
			"pages/products/details.html", f"/en/products/{self.route}", route=self.route
		)
		self.assertEqual(status, 200)
		return html

	def test_a_visitor_is_offered_to_ask_and_reads_no_empty_section(self):
		with questions_kept_by(self.theme):
			html = self.read_page()

		self.assertIn("A question about this product?", html)
		self.assertIn("product_question(", html)
		self.assertNotIn('id="questions"', html)

	def test_a_question_shown_by_the_merchant_is_read_with_its_answer_as_plain_words(self):
		shown = {
			"question": "Does it <b>float</b>?",
			"answer": "Yes & no.",
			"on": frappe.utils.now_datetime(),
		}
		self.theme.shown_for.return_value = [shown]
		with questions_kept_by(self.theme):
			html = self.read_page()

		self.assertIn('id="questions"', html)
		self.assertIn("Does it &lt;b&gt;float&lt;/b&gt;?", html)
		self.assertIn("Yes &amp; no.", html)
		self.assertIn("Ask a question", html)
		self.assertIn(self.item_code, self.theme.shown_for.call_args.args[0])

	def test_without_the_theme_the_page_is_as_before(self):
		with patch.object(guest_forms, "theme_installed", return_value=False):
			html = self.read_page()

		self.assertNotIn("A question about this product?", html)
		self.assertNotIn("product_question(", html)

	def test_the_merchant_switches_the_offer_off_and_what_is_shown_stays(self):
		self.theme.shown_for.return_value = [
			{"question": "Does it float?", "answer": "Yes.", "on": frappe.utils.now_datetime()}
		]
		main = {"id": "main", "type": "main_product", "blocks": [], "settings": {"show_question": False}}
		frappe.get_doc(
			{
				"doctype": "Theme Layout",
				"name": f"{theme_pages.STARTER}-product",
				"theme": theme_pages.STARTER,
				"page": "product",
				"published_layout": frappe.as_json({"sections": [main]}),
			}
		).db_insert()
		frappe.local.commera_published_layouts_cache = {}
		self.addCleanup(setattr, frappe.local, "commera_published_layouts_cache", {})
		with questions_kept_by(self.theme):
			html = self.read_page()

		self.assertNotIn("A question about this product?", html)
		self.assertNotIn("product_question(", html)
		self.assertIn("Does it float?", html)


class TestTheShopAnswers(ProductQuestionCase):
	def setUp(self):
		super().setUp()
		self.make_people()

	def test_only_who_runs_the_shop_reads_or_answers(self):
		calls = (
			lambda: admin.get_questions(),
			lambda: admin.get_question("Q1"),
			lambda: admin.answer_question("Q1", "Yes"),
			lambda: admin.set_on_product_page("Q1", 1),
			lambda: admin.make_ticket("Q1"),
			lambda: admin.release_question("Q1"),
			lambda: admin.close_question("Q1"),
		)
		with patch.object(product_questions, "theme") as theme:
			for user in (SHOP_STAFF, BUYER, "Guest"):
				for index, call in enumerate(calls):
					with self.subTest(user=user, call=index), acting_as(user):
						self.assertRaises(frappe.PermissionError, call)
			theme.assert_not_called()

	def test_the_list_says_the_product_and_what_is_asked(self):
		row = {
			"name": "Q1",
			"subject": "Question about it",
			"text": "Hello.\nI look for a carafe. Does it go in the dishwasher?",
			"item_code": self.item_code,
			"person": "Alex Morand",
			"creation": frappe.utils.now_datetime(),
			"on_product_page": False,
			"can_publish": False,
		}
		self.theme.list_questions = Mock(
			return_value={"counts": {"to_answer": 1, "answered": 0, "held": 0}, "rows": [row]}
		)
		with questions_kept_by(self.theme), acting_as(SHOP_OWNER):
			listed = admin.get_questions(
				conditions=[["creation", "=", "2026-12-22"], ["on_product_page", "=", 1]]
			)

		(question,) = listed["questions"]
		self.assertEqual(question["headline"], "Does it go in the dishwasher?")
		self.assertEqual(question["product"]["title"], f"Display {self.route}")
		self.assertEqual((listed["total"], listed["tab_counts"]["held"]), (1, 0))
		self.assertEqual(len(self.theme.list_questions.call_args.kwargs["filters"]), 2)

	def test_the_window_reads_the_price_and_the_stock_a_visitor_sees(self):
		self.theme.read_question = Mock(return_value={**READ, "item_code": self.item_code})
		with questions_kept_by(self.theme), acting_as(SHOP_OWNER):
			question = admin.get_question("Q1")

		self.assertEqual(question["product"]["price"]["amount"], 24)
		self.assertEqual(question["product"]["quantity"], 0)
		self.assertIsNone(question["person"]["summary"])

	def test_the_answer_goes_with_the_choice_to_show_it(self):
		self.theme.answer = Mock()
		self.theme.read_question = Mock(return_value={**READ, "item_code": self.item_code})
		with questions_kept_by(self.theme), acting_as(SHOP_OWNER):
			admin.answer_question("Q1", "Yes.", on_product_page="1")
			admin.answer_question("Q1", "Yes.")

		shown = [call.kwargs["on_product_page"] for call in self.theme.answer.call_args_list]
		self.assertEqual(shown, [True, False])

	def test_the_bell_opens_the_question_in_the_shop_for_who_runs_it(self):
		self.assertEqual(
			product_questions.get_question_page(SHOP_OWNER, "Q1"), "/commera/questions?question=Q1"
		)
		self.assertIsNone(product_questions.get_question_page(SHOP_STAFF, "Q1"))


class TestTheEmailOfTheAnswer(ProductQuestionCase):
	def send(self, **message):
		message = frappe._dict(
			doctype="Website Message",
			name="Q1",
			item_code=self.item_code,
			email=BUYER,
			subject="Question about it",
			message="Does it go in the <dishwasher>?",
			language="en",
			site_profile=None,
			**message,
		)
		mail = {"recipients": [BUYER], "subject": "Re: Question [MSG-Q1]", "reply_to": "shop@example.com"}
		with (
			questions_kept_by(self.theme),
			patch.object(product_questions, "deliver_customer_email") as deliver,
		):
			self.assertTrue(product_questions.send_answer(message, "Hello Alex,\n\nYes, it does.", mail))
		return deliver.call_args

	def test_it_carries_the_answer_the_question_and_the_product(self):
		sent = self.send()

		self.assertEqual(sent.args[0], product_questions.ANSWER_EMAIL)
		self.assertEqual(sent.args[1], [BUYER])
		self.assertEqual(
			(sent.kwargs["subject"], sent.kwargs["reply_to"]), ("Re: Question [MSG-Q1]", "shop@example.com")
		)
		html = frappe.render_template(
			"commera/templates/emails/commera_question_answered.html", {**sent.args[2], "language": "en"}
		)
		self.assertIn("The answer to your question", html)
		self.assertIn("Yes, it does.", html)
		self.assertIn("Does it go in the &lt;dishwasher&gt;?", html)
		self.assertIn(f"Display {self.route}", html)
		self.assertIn(self.route, sent.args[2]["product_url"])
		self.assertEqual(sent.args[2]["product"]["price"], 24)

	def test_the_link_opens_the_page_in_the_language_of_the_question(self):
		shops_own = f"/{customer_language.StorefrontLanguages.load().default.code.lower()}"
		for offered, prefix in ((True, "/it"), (False, shops_own)):
			with (
				self.subTest(offered=offered),
				patch.object(customer_language.shop, "get_default_name", return_value="Site"),
				patch.object(customer_language.frappe.db, "exists", return_value=offered) as exists,
			):
				self.assertEqual(customer_language.get_page_prefix("it", None), prefix)
				self.assertEqual(exists.call_args.args[1]["parent"], "Site")
		asked_in = customer_language.get_page_prefix("en", None)  # the language of the message send() makes
		self.assertIn(f"{asked_in}/products/{self.route}", self.send().args[2]["product_url"])

	def test_who_reads_no_price_on_the_page_reads_none_in_the_email(self):
		with patch.object(product_questions.guest_gates, "hides_public_prices", return_value=True):
			self.assertIsNone(self.send().args[2]["product"]["price"])
		with patch.object(product_questions, "get_on_request_item_codes", return_value={self.item_code}):
			self.assertIsNone(self.send().args[2]["product"]["price"])

	def test_the_merchant_cannot_switch_it_off(self):
		self.assertIn(product_questions.ANSWER_EMAIL, notifications.ALWAYS_ON_EMAILS)
		self.assertIn(product_questions.ANSWER_EMAIL, notifications.EMAIL_SUBJECTS)


class TestTheHeadline(UnitTestCase):
	def test_a_question_is_named_by_what_it_asks(self):
		headlines = {
			"Hello.\nDoes it float?": "Does it float?",
			"Hello,\nI would like the blue one": "I would like the blue one",
			"Dishwasher": "Dishwasher",
			"Hi. Bonjour. Je cherche une carafe. Merci": "Je cherche une carafe.",
			"هل يناسب غسالة الصحون؟ شكرا": "هل يناسب غسالة الصحون؟",
		}
		for text, headline in headlines.items():
			with self.subTest(text=text):
				self.assertEqual(product_questions.get_headline(text), headline)

	def test_a_long_one_is_cut(self):
		self.assertEqual(
			len(product_questions.get_headline("why " * 200 + "?")), product_questions.HEADLINE_MAX
		)


@unittest.skipUnless(guest_forms.theme_installed(), "the Neoffice theme keeps the questions")
class TestFromTheVisitorToThePage(ProductQuestionCase):
	def test_asked_answered_and_shown_without_the_person(self):
		self.make_people()
		seen = frappe._dict(repeated=False, reasons=[])
		with patch.object(guest_forms, "check", return_value=seen), patch.object(frappe, "enqueue"):
			self.ask(question="Hello, does it go in the dishwasher?\nAlex Morand")
		name = frappe.db.get_value("Website Message", {"email": BUYER, "item_code": self.item_code})

		with acting_as(SHOP_OWNER):
			self.assertIn(name, [row["name"] for row in admin.get_questions()["questions"]])
			opened = admin.get_question(name)
			text = f"{opened['greeting']}\n\nYes, it does.\n\n{opened['close']}"
			with patch.object(notifications.frappe, "sendmail") as sendmail:
				answered = admin.answer_question(name, text, on_product_page=1)
			self.assertEqual((answered["tab"], answered["on_product_page"]), ("answered", True))
			self.assertNotIn(name, [row["name"] for row in admin.get_questions()["questions"]])
		sent = sendmail.call_args.kwargs
		self.assertEqual((sent["recipients"], sent["template"]), ([BUYER], "commera_question_answered"))
		self.assertIn(f"[MSG-{name}]", sent["subject"], "the next words of the person find it again")
		self.assertIn("Yes, it does.", sent["args"]["answer"])

		with self.set_user("Guest"):
			(shown,) = product_questions.get_product_questions({"id": self.page})["shown"]
		self.assertEqual(shown["answer"], "Yes, it does.")
		self.assertNotIn("Morand", shown["question"])

		with acting_as(BUYER):
			self.assertRaises(frappe.PermissionError, frappe.get_list, "Website Message")
