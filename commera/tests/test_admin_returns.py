# //// Neoffice — added file (no upstream equivalent)
"""The store reads what its buyers ask to send back, answers, and decides whether they may ask at all. Every act is made by
the shop's own admin, never by Administrator."""

from io import BytesIO
from unittest.mock import patch

import frappe
from PIL import Image
from pypdf import PdfWriter

from commera.api.admin.orders import ORDER_TABS, get_order, get_orders
from commera.api.admin.return_requests import (
	answer_return_request,
	get_return_settings,
	save_return_settings,
)
from commera.api.admin.settings import get_advanced_settings
from commera.api.admin.swiss_post import save_return_licence
from commera.orders import return_papers, return_requests, return_sheet, store_returns
from commera.orders.packages import format_amount
from commera.orders.return_requests import ACCEPTED, DEFAULT_REASONS, DOCTYPE, REFUSED, REQUESTED
from commera.patches import give_the_reasons_their_rules, offer_first_reasons
from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
from commera.sdk import account
from commera.shipping.swiss_post import use_swiss_post
from commera.tests.test_account_papers import bill, pay
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_return_papers import FakeReturns
from commera.tests.test_return_requests import REASONS, ReturnCase, keep_in_stock, make_photo


def as_rows(*labels) -> list[dict]:
	"""Reasons as the settings page sends new ones."""
	return [{"name": None, "label": label, "offers": "refund", "paid_by": "customer"} for label in labels]


def make_pdf() -> bytes:
	"""One blank page: the ERP opens a PDF before it keeps it."""
	pages, out = PdfWriter(), BytesIO()
	pages.add_blank_page(width=300, height=420)
	pages.write(out)
	return out.getvalue()


def make_picture() -> bytes:
	out = BytesIO()
	Image.new("RGB", (8, 8)).save(out, "PNG")
	return out.getvalue()


class StoreCase(ReturnCase):
	def setUp(self):
		super().setUp()
		self.order.db_set("contact_email", self.shopper)
		self.admin = make_staff_user(COMMERA_ADMIN)

	def as_the_store(self, function, *args, **kwargs):
		frappe.set_user(self.admin)
		return function(*args, **kwargs)

	def list_orders(self, **narrowed):
		conditions = [["customer", "=", self.order.customer]]
		return self.as_the_store(get_orders, conditions=conditions, **narrowed)

	def open_request(self):
		[request] = self.as_the_store(get_order, self.order.name)["return_requests"]
		return request


class TestTheListOfOrders(StoreCase):
	def test_the_tab_holds_the_orders_with_a_return_to_answer_or_to_receive(self):
		self.assertEqual(self.list_orders()["tab_counts"]["returns"], 0)
		self.ask()
		page = self.list_orders(status="returns")
		self.assertEqual((page["total"], page["tab_counts"]["returns"]), (1, 1))
		[row] = page["orders"]
		self.assertEqual((row["name"], row["return_state"]["key"]), (self.order.name, "return_requested"))
		self.assertEqual(sum(page["tab_counts"][tab] for tab in ORDER_TABS), 1, "it stays in its own tab too")

		self.as_the_store(answer_return_request, self.get_request().name, 1)
		[row] = self.list_orders(status="returns")["orders"]
		self.assertEqual(row["return_state"]["key"], "return_accepted")

		self.bring_back()
		page = self.list_orders(status="returns")
		self.assertEqual((page["orders"], page["total"]), ([], 0))

	def test_an_order_nobody_asks_about_says_nothing(self):
		[row] = self.list_orders()["orders"]
		self.assertIsNone(row["return_state"])


class TestTheOrderOfTheStore(StoreCase):
	def test_the_order_shows_who_asks_what_and_until_when(self):
		self.ask(word="The handle is broken", photos=[make_photo()])
		request = self.open_request()
		self.assertEqual((request["status"], request["word"]), ("requested", "The handle is broken"))
		self.assertEqual(request["person"], self.order.customer_name)
		[line] = request["lines"]
		self.assertEqual((line["qty"], line["reason"]), (1, REASONS[0]))
		self.assertEqual(line["so_detail"], self.order.items[0].name)
		self.assertEqual((request["last_return_date"] - request["delivered_on"].date()).days, 30)
		self.assertTrue(request["may_answer"])

	def test_the_store_opens_the_photo_and_another_buyer_does_not(self):
		self.ask(photos=[make_photo()])
		[url] = self.open_request()["photos"]
		photo = frappe.get_doc("File", {"file_url": url})
		# The rule that serves a private file: a site may have settled its own rights on the File records.
		for user, may in ((self.admin, True), (self.shopper, True), (self.other, False)):
			frappe.set_user(user)
			self.assertEqual(bool(photo.is_downloadable()), may, user)

	def test_the_timeline_tells_the_whole_story(self):
		self.ask()
		self.as_the_store(answer_return_request, self.get_request().name, 1)
		self.bring_back()
		events = self.as_the_store(get_order, self.order.name)["fulfilment_events"]
		keys = [event["id"].rsplit(":", 1)[1] for event in events if event["id"].startswith("return:")]
		self.assertEqual(keys, ["asked", "answered", "received"])

	def test_the_timeline_says_the_money_still_to_give_back(self):
		def said():
			events = self.as_the_store(get_order, self.order.name)["fulfilment_events"]
			frappe.set_user("Administrator")
			[event] = [event for event in events if event["id"].endswith(":received")]
			return event["detail"]

		pay(bill(self.order))
		self.ask()
		self.as_the_store(answer_return_request, self.get_request().name, 1)
		self.bring_back()
		credit = frappe.get_doc("Sales Invoice", self.get_request().credit_note)
		owed = format_amount(-credit.outstanding_amount, credit.currency)
		self.assertEqual(said(), f"To be refunded · {owed}", "written like the other amounts of the timeline")
		with patch.object(return_requests, "read_kept_credit", side_effect=set):
			self.assertEqual(said(), f"Kept as credit · {owed}")
		pay(credit)
		self.assertIsNone(said())


class TestTheAnswer(StoreCase):
	def test_an_accepted_return_goes_on_in_the_erps_window_and_writes_nothing_here(self):
		keep_in_stock(self.order)
		self.ask()
		with patch.object(store_returns, "has_desk_window", return_value=True):
			answer = self.as_the_store(answer_return_request, self.get_request().name, 1)
		self.assertEqual(
			answer, {"status": "accepted", "in_desk": True, "exchange_order": None, "label_error": None}
		)
		request = self.get_request()
		self.assertEqual((request.status, request.answered_by), (ACCEPTED, self.admin))
		self.assertFalse(frappe.db.exists("Delivery Note", {"return_against": self.note.name}))
		self.assertEqual(self.mails.call_args.args[0], "return_accepted")

	def test_without_that_window_the_draft_return_note_is_written_once(self):
		self.ask()
		with patch.object(store_returns, "has_desk_window", return_value=False):
			answer = self.as_the_store(answer_return_request, self.get_request().name, 1)
		self.assertFalse(answer["in_desk"])
		[name] = frappe.get_all("Delivery Note", {"return_against": self.note.name}, pluck="name")
		note = frappe.get_doc("Delivery Note", name)
		self.assertEqual((note.docstatus, [row.qty for row in note.items]), (0, [-1]))
		self.assertEqual(note.items[0].custom_reason_for_return, REASONS[0])

	def test_what_the_stock_does_not_keep_by_the_piece_never_goes_to_the_window(self):
		"""An article made to order, or followed by batch: the window would refuse it."""
		keep_in_stock(self.order)
		with patch.object(store_returns, "has_desk_window", return_value=True):
			for field, value in (("is_stock_item", 0), ("has_batch_no", 1), ("has_serial_no", 1)):
				kept = {"is_stock_item": 1, "has_batch_no": 0, "has_serial_no": 0}
				self.assertTrue(store_returns.goes_to_the_window([self.item_code]))
				frappe.db.set_value("Item", self.item_code, {**kept, field: value})
				self.assertFalse(store_returns.goes_to_the_window([self.item_code]), field)
				frappe.db.set_value("Item", self.item_code, kept)

	def test_who_may_not_deliver_is_not_sent_to_the_window(self):
		keep_in_stock(self.order)
		with patch.object(store_returns, "has_desk_window", return_value=True):
			self.assertTrue(self.as_the_store(store_returns.may_receive, [self.item_code]))
			frappe.set_user(make_staff_user("Accounts User"))
			self.assertFalse(store_returns.may_receive([self.item_code]))

	def test_a_refusal_carries_the_word_of_the_store(self):
		self.ask()
		self.as_the_store(answer_return_request, self.get_request().name, 0, "It was used")
		request = self.get_request()
		self.assertEqual((request.status, request.answer), (REFUSED, "It was used"))
		self.assertEqual(self.mails.call_args.args[0], "return_refused")
		self.assertEqual(self.as_the_store(get_order, self.order.name)["return_requests"], [])

	def test_a_request_is_answered_once(self):
		self.ask()
		name = self.get_request().name
		self.as_the_store(answer_return_request, name, 0)
		with self.assertRaisesRegex(frappe.ValidationError, "already been answered"):
			self.as_the_store(answer_return_request, name, 1)

	def test_an_accepted_return_whose_goods_never_come_is_closed_by_a_refusal(self):
		self.ask()
		name = self.get_request().name
		self.as_the_store(answer_return_request, name, 1)
		with self.assertRaisesRegex(frappe.ValidationError, "already been answered"):
			self.as_the_store(answer_return_request, name, 1)
		self.as_the_store(answer_return_request, name, 0, "Nothing came back")
		self.assertEqual(self.list_orders(status="returns")["orders"], [])

	def test_nobody_else_answers(self):
		self.ask()
		name = self.get_request().name
		for user in (self.shopper, self.other, "Guest", make_staff_user(COMMERA_USER)):
			frappe.set_user(user)
			with self.assertRaises(frappe.PermissionError, msg=user):
				answer_return_request(name, 1)
			frappe.set_user("Administrator")
		self.assertEqual(self.get_request().status, REQUESTED)


class TestTheSettings(StoreCase):
	def setUp(self):
		super().setUp()
		self.set_store(return_period=0, custom_online_returns_off=0)
		self.set_reasons(())

	def test_nothing_is_offered_before_the_store_chooses_its_delay(self):
		read = self.as_the_store(get_return_settings)
		self.assertEqual((read["accepts"], read["days"], read["reasons"]), (False, 0, []))
		self.assertEqual((read["label"]["kind"], read["label"]["file"]), ("none", None))
		self.assertEqual((read["exchange_leaves"], read["in_store"]["on"]), ("after", True))
		with self.assertRaisesRegex(frappe.ValidationError, "how many days"):
			self.as_the_store(save_return_settings, accepts=1)
		self.assertFalse(self.as_the_store(get_return_settings)["accepts"])

	def test_the_delay_turns_the_button_on_with_the_first_reasons(self):
		saved = self.as_the_store(save_return_settings, accepts=1, days=14)
		self.assertEqual((saved["accepts"], saved["days"]), (True, 14))
		self.assertEqual(
			[row["label"] for row in saved["reasons"]],
			["Damaged on arrival", "Wrong size", "Not as described", "Changed my mind"],
		)
		frappe.set_user(self.shopper)
		self.assertTrue(account.get_return_options(self.order.name)["can_return"])

	def test_a_delay_typed_elsewhere_brings_the_first_reasons_once(self):
		def store_the_promise(days):
			settings = frappe.get_doc("Commera Settings")
			settings.custom_return_days = days
			settings.save()
			return [row["label"] for row in get_return_settings()["reasons"]]

		first = [reason.msg for reason in DEFAULT_REASONS]
		self.assertEqual(self.as_the_store(store_the_promise, 14), first)
		self.as_the_store(save_return_settings, reasons=[])
		self.assertEqual(self.as_the_store(store_the_promise, 30), [], "the store wants none")

	def test_a_store_taken_over_before_gets_the_reasons_it_never_saw(self):
		for days, reasons, wanted in ((0, (), 0), (30, ("Too heavy",), 1), (30, (), len(DEFAULT_REASONS))):
			self.set_store(return_period=days)
			self.set_reasons(reasons)
			offer_first_reasons.execute()
			offer_first_reasons.execute()
			self.assertEqual(len(return_requests.get_reasons()), wanted, (days, reasons))

	def test_the_switch_keeps_the_delay_and_a_store_that_had_one_keeps_its_own(self):
		self.set_store(return_period=60)
		self.set_reasons(("Too heavy",))
		self.assertTrue(self.as_the_store(get_return_settings)["accepts"])
		off = self.as_the_store(save_return_settings, accepts=0)
		self.assertEqual((off["accepts"], off["days"]), (False, 60))
		frappe.set_user(self.shopper)
		self.assertFalse(account.get_return_options(self.order.name)["can_return"])
		on = self.as_the_store(save_return_settings, accepts=1)
		self.assertEqual((on["accepts"], on["days"]), (True, 60))
		self.assertEqual([row["label"] for row in on["reasons"]], ["Too heavy"])

	def test_the_reasons_are_written_in_the_order_given_without_twice_the_same(self):
		self.as_the_store(save_return_settings, accepts=1, days=14)
		saved = self.as_the_store(
			save_return_settings, reasons=as_rows("Wrong size", "  Too   heavy ", "Wrong size", "")
		)
		self.assertEqual([row["label"] for row in saved["reasons"]], ["Wrong size", "Too heavy"])
		self.assertEqual(self.as_the_store(save_return_settings, reasons=[])["reasons"], [])

	def test_what_is_no_reason_is_refused(self):
		for given in (
			"Wrong size",
			["Wrong size"],
			{"label": "Wrong size"},
			[{**as_rows("x")[0], "offers": "gift"}],
		):
			with self.subTest(given=given), self.assertRaises(frappe.ValidationError):
				self.as_the_store(save_return_settings, reasons=frappe.as_json(given))

	def test_two_spellings_of_a_reason_are_one_and_an_empty_one_is_left_out(self):
		self.as_the_store(save_return_settings, accepts=1, days=14)
		saved = self.as_the_store(save_return_settings, reasons=as_rows("Too heavy", "TOO HEAVY", None))
		self.assertEqual([row["label"] for row in saved["reasons"]], ["Too heavy"])

	def test_a_reason_written_with_tags_is_kept_in_plain_words(self):
		"""« Too <b>small</b> & tight » was read « Too small &amp; tight » by every buyer."""
		self.as_the_store(save_return_settings, accepts=1, days=14)
		saved = self.as_the_store(
			save_return_settings, reasons=as_rows("Too <b>small</b> & tight", "Too small & tight", "<br>")
		)
		self.assertEqual([row["label"] for row in saved["reasons"]], ["Too small & tight"])
		settings = frappe.get_doc("Commera Settings")
		settings.reason_for_return[0].display_name = "Worn <i>out</i> & faded"
		settings.save()
		self.assertEqual(
			frappe.get_doc("Commera Settings").reason_for_return[0].display_name, "Worn out & faded"
		)

	def test_a_reason_read_in_french_keeps_its_english_words(self):
		self.as_the_store(save_return_settings, accepts=1, days=14)
		french = {"Wrong size": "Mauvaise taille"}
		with patch("commera.api.admin.return_requests._", side_effect=lambda text: french.get(text, text)):
			self.as_the_store(save_return_settings, reasons=as_rows("Mauvaise taille"))
		settings = frappe.get_doc("Commera Settings")
		self.assertEqual([row.display_name for row in settings.reason_for_return], ["Wrong size"])

	def test_the_first_reasons_say_what_they_offer_and_who_pays(self):
		saved = self.as_the_store(save_return_settings, accepts=1, days=14)
		self.assertEqual(
			[(row["offers"], row["paid_by"]) for row in saved["reasons"]],
			[("both", "shop"), ("both", "customer"), ("both", "shop"), ("refund", "customer")],
		)

	def test_a_rule_the_merchant_changes_stays_and_the_others_do_not_move(self):
		first = self.as_the_store(save_return_settings, accepts=1, days=14)["reasons"]
		changed = [
			{**first[1], "paid_by": "shop"},
			{**first[3], "label": "It is not for me"},
			*as_rows("Too heavy"),
		]
		saved = self.as_the_store(save_return_settings, reasons=changed)["reasons"]
		self.assertEqual(
			[(row["label"], row["offers"], row["paid_by"]) for row in saved],
			[
				("Wrong size", "both", "shop"),
				("It is not for me", "refund", "customer"),
				("Too heavy", "refund", "customer"),
			],
		)

	def test_the_way_back_and_the_label(self):
		saved = self.as_the_store(save_return_settings, exchange_leaves="at_once", in_store=0)
		self.assertEqual((saved["exchange_leaves"], saved["in_store"]["on"]), ("at_once", False))
		with self.assertRaisesRegex(frappe.ValidationError, "Add the PDF"):
			self.as_the_store(save_return_settings, label_kind="own")
		label = self.as_the_store(self.upload, make_pdf())
		saved = self.as_the_store(save_return_settings, label_kind="own", label_file={"name": label.name})
		self.assertEqual(saved["label"]["kind"], "own")
		self.assertEqual(saved["label"]["file"]["url"], label.file_url)

	def test_the_label_the_buyers_pay_takes_the_licence_of_the_store(self):
		self.link_swiss_post()
		with self.assertRaisesRegex(frappe.ValidationError, "licence for paid returns"):
			self.as_the_store(save_return_settings, buyer_label_kind="swiss_post")
		self.assertEqual(self.as_the_store(save_return_licence, "99.01.000567"), {"licence": "99.01.000567"})
		saved = self.as_the_store(save_return_settings, buyer_label_kind="swiss_post")
		self.assertEqual(saved["buyer_label"], {"kind": "swiss_post", "licence": "99.01.000567"})
		self.assertEqual(saved["label"]["kind"], "none", "the two sides are two choices")
		frappe.set_user(self.shopper)
		self.assertRaises(frappe.PermissionError, save_return_licence, "99.01.000999")

	def test_the_sheet_bears_only_a_label_the_store_gives(self):
		self.link_swiss_post("01000567")
		first = self.as_the_store(get_return_settings)["sheet"]
		self.assertEqual((first["on"], first["label"], first["paper"]), (False, "none", "plain"))
		self.assertEqual(first["tips"][0]["title"], "Try it at home")
		with self.assertRaisesRegex(frappe.ValidationError, "Choose this return label first"):
			self.as_the_store(save_return_settings, sheet={"on": 1, "label": "customer"})
		chosen = {"on": 1, "label": "customer", "paper": "peel_off"}
		saved = self.as_the_store(save_return_settings, buyer_label_kind="swiss_post", sheet=chosen)["sheet"]
		self.assertEqual((saved["on"], saved["label"], saved["paper"]), (True, "customer", "peel_off"))
		self.assertEqual(saved["labels"], ["customer"])
		saved = self.as_the_store(save_return_settings, buyer_label_kind="none")["sheet"]
		self.assertEqual((saved["on"], saved["label"], saved["labels"]), (True, "none", []))

	def test_the_tips_are_kept_as_typed_and_one_left_alone_stays_translated(self):
		tips = self.as_the_store(get_return_settings)["sheet"]["tips"]
		tips[1] = {"title": "  Keep the <b>seal</b> ", "text": "It proves the item is new."}
		saved = self.as_the_store(save_return_settings, sheet=frappe.as_json({"tips": tips}))["sheet"]["tips"]
		self.assertEqual(saved[1], {"title": "Keep the seal", "text": "It proves the item is new."})
		with patch.object(return_sheet, "_", side_effect=lambda text, *_: f"fr:{text}"):
			self.assertEqual(
				[tip["title"] for tip in return_sheet.read_tips()],
				["fr:Try it at home", "Keep the seal", "fr:Keep the box"],
			)
		tips[1] = {"title": "", "text": ""}
		saved = self.as_the_store(save_return_settings, sheet={"tips": tips})["sheet"]["tips"]
		self.assertEqual(saved[1]["title"], "Leave the tags on", "an empty one is the one given")
		for wrong in ([], "a tip", tips[:2]):
			with self.subTest(wrong), self.assertRaises(frappe.ValidationError):
				self.as_the_store(save_return_settings, sheet={"tips": wrong})

	def link_swiss_post(self, licence=None):
		"""A store in Switzerland, with an account whose labels it pays."""
		post = FakeReturns()
		post.accounts["parcel"][0]["return_licence"] = licence
		self.enterContext(use_swiss_post(post))
		self.enterContext(patch.object(return_papers, "is_swiss_post_offered", return_value=True))
		return post

	def test_a_label_is_a_private_pdf_of_who_sends_it(self):
		theirs = self.upload(make_pdf())
		picture = self.as_the_store(self.upload, make_picture(), kind="png")
		public = self.as_the_store(self.upload, make_pdf(), is_private=0)
		for file in (theirs, picture, public):
			with self.subTest(file=file.file_url):
				with self.assertRaises((frappe.ValidationError, frappe.PermissionError)):
					self.as_the_store(save_return_settings, label_kind="own", label_file={"name": file.name})

	def upload(self, content, is_private=1, kind="pdf"):
		name = f"label-{frappe.generate_hash(length=6)}.{kind}"
		file = {"doctype": "File", "file_name": name, "is_private": is_private, "content": content}
		return frappe.get_doc(file).insert(ignore_permissions=True)

	def test_a_store_that_had_its_reasons_gets_the_rules_of_the_first_ones(self):
		self.set_store(return_period=30)
		self.set_reasons(("Wrong size", "Too heavy"))
		give_the_reasons_their_rules.execute()
		self.assertEqual(
			[(row["label"], row["offers"], row["paid_by"]) for row in return_requests.get_reasons()],
			[("Wrong size", ["exchange", "refund"], "customer"), ("Too heavy", ["refund"], "customer")],
		)

	def test_a_delay_out_of_reason_is_refused(self):
		for days in (0, -3, 99999):
			with self.assertRaises(frappe.ValidationError, msg=days):
				self.as_the_store(save_return_settings, days=days)

	def test_the_advanced_page_does_not_show_the_switch_twice(self):
		self.assertNotIn("custom_online_returns_off", str(self.as_the_store(get_advanced_settings)))

	def test_only_the_shops_admin_writes_them(self):
		for user in (self.shopper, make_staff_user(COMMERA_USER), "Guest"):
			frappe.set_user(user)
			with self.assertRaises(frappe.PermissionError, msg=user):
				save_return_settings(accepts=1, days=14)
			frappe.set_user("Administrator")
