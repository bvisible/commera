# //// Neoffice — added file (no upstream equivalent)
"""The sheet slipped into a parcel (orders/return_sheet.py): its label is made once and stays that parcel's own, the buyer reads
who pays, and the store finds the order of a parcel that comes back without a word. Swiss Post is a fake: no label is ordered."""

from contextlib import contextmanager
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.utils import add_days, getdate, now_datetime
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject

from commera.api.admin.orders import get_order, get_orders
from commera.api.admin.return_sheets import (
	forget_parcel_back,
	note_parcel_back,
	prepare_sheets,
	preview_sheet,
	print_papers,
)
from commera.orders import exchanges, return_requests, return_sheet
from commera.orders.access import set_order_access_key
from commera.orders.return_requests import DOCTYPE
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.compat import make_delivery_note_return
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import account
from commera.shop_themes.theme_resolver import load_page_controller
from commera.tests.test_account_menu import use_request
from commera.tests.test_account_papers import ship
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_return_papers import PLACE, STORE_PLACE, STORE_STREET, STREET, PaperCase
from commera.tests.test_swiss_post_label import IDENT_CODE, PRINTED_CODE

NUMBER, PAID_BY = return_sheet.NUMBER, return_sheet.PAID_BY


class SheetCase(PaperCase):
	"""A store that slips a sheet into each parcel, with a label its buyer pays at the counter."""

	def setUp(self):
		super().setUp()
		self.post.save_return_licence("Shop", "99.01.000567")
		self.set_store(
			custom_return_label="Swiss Post",
			custom_buyer_return_label="Swiss Post",
			custom_return_sheet=1,
			custom_return_sheet_label="Customer",
			custom_return_sheet_paper="Peel-off label",
			custom_return_sheet_tips=None,
		)
		self.order.db_set("language", "en")  # a trial site may speak French
		frappe.db.set_value("Return Reason", self.reasons[0], return_requests.PAID_BY_FIELD, "Shop")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.admin = make_staff_user(COMMERA_ADMIN)

	def as_the_store(self, function, *args, **kwargs):
		frappe.set_user(self.admin)
		return function(*args, **kwargs)

	def prepare(self, *names):
		return self.as_the_store(prepare_sheets, list(names) or [self.note.name])["refusals"]

	def print(self, *names, papers="both"):
		"""Its pages, as the browser opens them."""
		self.enterContext(patch.object(frappe.local, "response", frappe._dict()))
		self.as_the_store(print_papers, list(names) or [self.note.name], papers)
		return PdfReader(BytesIO(frappe.local.response.filecontent)).pages

	def read_sheet(self, *names):
		[page] = self.print(*names, papers="sheet")
		return "".join(page.extract_text().split())

	def assert_says(self, text, *expected, absent=()):
		for words in expected:
			with self.subTest(words):
				self.assertIn("".join(words.split()), text)
		for words in absent:
			with self.subTest(absent=words):
				self.assertNotIn("".join(words.split()), text)

	def read_note(self, *fields):
		return frappe.db.get_value("Delivery Note", self.note.name, fields or [NUMBER, PAID_BY])

	def read_page(self):
		return self.as_the_store(get_order, self.order.name)


def read_places(page) -> list[tuple[str, float]]:
	"""(words, how high they stand on the page, in points) of all that is written on it."""
	places = []

	def note(words, cm, tm, _font, _size):
		if words.strip():
			places.append((words.strip(), tm[4] * cm[1] + tm[5] * cm[3] + cm[5]))

	page.extract_text(visitor_text=note)
	return places


class TestTheLabelOfAParcel(SheetCase):
	def test_it_is_made_once_and_stays_the_parcels_own(self):
		self.assertEqual(self.prepare(), [])
		self.assertEqual(self.prepare(), [])

		[asked] = self.post.returns
		self.assertEqual((asked["reference"], asked["buyer_pays"]), (self.note.name, True))
		self.assertEqual((asked["buyer"]["city"], asked["store"]["city"]), (PLACE[5:], STORE_PLACE[5:]))
		self.assertEqual(self.read_note(), (IDENT_CODE, "Customer"))
		told = self.read_page()
		self.assertTrue(told["return_sheet"])
		label = {"number": PRINTED_CODE, "paid_by": "customer"}
		self.assertEqual(told["return_labels"], {self.note.name: label})

	def test_a_parcel_that_left_keeps_its_label_and_one_still_here_follows_the_store(self):
		here = ship(self.make_order(), submit=False)
		self.prepare(self.note.name, here.name)
		self.set_store(custom_return_sheet_label="Shop")
		self.prepare(self.note.name, here.name)

		self.assertEqual([asked["buyer_pays"] for asked in self.post.returns], [True, True, False])
		paid_by = [
			frappe.db.get_value("Delivery Note", name, PAID_BY) for name in (self.note.name, here.name)
		]
		self.assertEqual(paid_by, ["Customer", "Shop"])
		labels = frappe.get_all("File", return_sheet.get_label_filters(here.name), ["is_private"])
		self.assertEqual([file.is_private for file in labels], [1], "the label it had is gone")

	def make_order(self):
		order = frappe.copy_doc(self.order)
		order.insert(ignore_permissions=True)
		order.submit()
		return order

	def test_a_refusal_says_why_and_the_sheet_bears_the_address(self):
		self.post.refusal = {"success": False, "reason": "The franking licence is not authorised"}
		[refusal] = self.prepare()
		self.assertIn("The franking licence is not authorised", refusal)
		self.assertFalse(any(self.read_note()))
		self.assert_says(
			self.read_sheet(),
			*("Sender", STREET, PLACE, "Recipient", STORE_STREET, STORE_PLACE),
			"Scan the code before you post it",
			absent=("at the counter",),
		)

	def test_a_parcel_still_here_loses_the_label_its_store_no_longer_gives(self):
		"""Else its sheet would go on saying « free », and the store would pay."""
		here = ship(self.make_order(), submit=False)
		for change in ({"custom_return_sheet_label": "None"}, {"custom_return_label": "None"}, "refused"):
			self.set_store(custom_return_sheet_label="Shop", custom_return_label="Swiss Post")
			self.post.refusal = None
			self.prepare(here.name)
			self.assertIn("Sendingitbackisfree", self.read_sheet(here.name))
			if change == "refused":
				self.set_store(custom_return_sheet_label="Customer")
				self.post.refusal = {"success": False, "reason": "No"}
			else:
				self.set_store(**change)
			self.prepare(here.name)
			with self.subTest(change):
				self.assertNotIn("Sendingitbackisfree", self.read_sheet(here.name))
				self.assertFalse(any(frappe.db.get_value("Delivery Note", here.name, [NUMBER, PAID_BY])))
				self.assertEqual(frappe.get_all("File", return_sheet.get_label_filters(here.name)), [])

	def test_who_may_order_no_label_never_prints_one_of_before(self):
		"""A draft whose free label the store no longer gives: a packer prints the address, not « free »."""
		here = ship(self.make_order(), submit=False)
		self.set_store(custom_return_sheet_label="Shop")
		self.prepare(here.name)
		self.set_store(custom_return_sheet_label="Customer")
		with patch("commera.api.admin.return_sheets.may_order_labels", return_value=False):
			[refusal] = self.prepare(here.name)
		self.assertIn("may not", refusal)
		self.assert_says(self.read_sheet(here.name), STORE_STREET, absent=("Sending it back is free",))
		frappe.set_user("Administrator")
		frappe.get_doc("Delivery Note", here.name).submit()
		page = self.as_the_store(get_order, here.items[0].against_sales_order)
		self.assertEqual(page["return_labels"], {}, "nor is it good again once the parcel has left")

	def test_a_store_that_pays_every_return_gives_no_label_to_pay(self):
		"""Else a buyer who follows the steps pays a postage the store says is its own."""
		for reason in self.reasons:
			frappe.db.set_value("Return Reason", reason, return_requests.PAID_BY_FIELD, "Shop")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		for kind, answer in (
			("Swiss Post", "we send you a free label"),
			("None", "we pay the postage back to you"),
		):
			self.set_store(custom_return_label=kind)
			with self.subTest(kind):
				self.assertEqual(self.prepare(), [], "nothing was refused")
				self.assertEqual((self.post.returns, any(self.read_note())), ([], False))
				self.assert_says(
					self.read_sheet(),
					*("Sending it back is free", answer, STORE_STREET),
					absent=("at the counter", "who pays the postage"),
				)

	def test_a_free_label_is_promised_only_where_one_can_be_made(self):
		"""Every reason is the store's to pay, but Swiss Post makes no label abroad, and may have refused this very one."""
		for reason in self.reasons:
			frappe.db.set_value("Return Reason", reason, return_requests.PAID_BY_FIELD, "Shop")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		promise, answer = "we send you a free label", "who pays the postage"
		self.set_store(custom_return_sheet_label="Shop")
		self.post.refusal = {"success": False, "reason": "No"}
		self.assertTrue(self.prepare())
		self.assert_says(self.read_sheet(), answer, absent=(promise,))
		self.set_store(custom_return_sheet_label="None")
		self.assert_says(self.read_sheet(), promise)
		frappe.db.set_value("Address", self.note.shipping_address_name, "country", "France")
		self.assert_says(self.read_sheet(), answer, absent=(promise,))

	def test_the_stores_own_label_goes_on_the_sheet(self):
		"""Of any carrier: nothing sends its buyer to Swiss Post."""
		self.attach_own_label(make_label("OUR OWN LABEL"))
		self.set_store(custom_return_label="Own label", custom_return_sheet_label="Shop")
		self.assertEqual(self.prepare(), [])
		self.assertEqual(self.post.returns, [])
		self.assertEqual([value or None for value in self.read_note()], [None, "Shop"])
		self.assert_says(
			self.read_sheet(), "OUR OWN LABEL", "Sending it back is free", absent=("Swiss Post",)
		)

	def test_no_sheet_goes_with_what_its_buyer_collects_nor_with_a_store_that_takes_nothing_back(self):
		for field, value in (("custom_online_returns_off", 1), ("custom_return_sheet", 0)):
			kept = frappe.db.get_single_value("Commera Settings", field)
			self.set_store(**{field: value})
			with self.subTest(field):
				self.assertEqual(self.prepare(), [])
				self.assertFalse(self.read_page()["return_sheet"])
			self.set_store(**{field: kept})
		self.order.db_set("custom_is_store_pickup", 1)
		self.assertEqual(self.prepare(), [])
		self.assertFalse(self.read_page()["return_sheet"])
		self.assertEqual(self.post.returns, [])
		with self.assertRaisesRegex(frappe.ValidationError, "No return sheet"):
			self.print(papers="sheet")
		self.assertEqual(len(self.print(papers="both")), len(self.print(papers="slip")))


class TestThePage(SheetCase):
	def test_it_says_how_to_send_back_who_pays_and_how_long(self):
		self.prepare()
		text = self.read_sheet()
		self.assert_says(
			text,
			f"Order {self.order.name}",
			"You have 30 days from the day it arrived.",
			*("Try it at home", "Leave the tags on", "Keep the box"),
			*("Scan the code above", "Put the item back in its box", "Peel off the label"),
			"Drop the parcel off at Swiss Post",
			"You pay the postage at the counter",
			"CHF 1.50 less than the usual price",
			*("Damaged item, or our mistake?", "we send you a free label"),
			absent=("Cut out the label", "Recipient"),
		)

	def test_it_follows_the_paper_and_who_pays(self):
		self.set_store(custom_return_sheet_paper="Plain paper", custom_return_sheet_label="Shop")
		self.prepare()
		self.assert_says(
			self.read_sheet(),
			*("Cut out the label", "Sending it back is free", "You pay nothing at Swiss Post."),
			absent=("Peel off the label", "Damaged item"),
		)

	def test_the_promise_of_a_free_label_is_made_only_by_a_store_that_has_one(self):
		self.set_store(custom_return_label="None")
		self.prepare()
		self.assert_says(
			self.read_sheet(), "we pay the postage back to you", absent=("we send you a free label",)
		)

	def test_it_never_says_who_pays_against_the_reasons_of_the_store(self):
		def say(**payers):
			for name, payer in payers.items():
				row = self.reasons[int(name[1:])]
				frappe.db.set_value("Return Reason", row, return_requests.PAID_BY_FIELD, payer)
			frappe.clear_document_cache("Commera Settings", "Commera Settings")
			return self.read_sheet()

		self.prepare()
		promise, counter, answer = (
			"Damageditem,orourmistake?",
			"atthecounter",
			"Ouranswersayswhopaysthepostage",
		)
		frappe.db.set_value("Return Reason", self.reasons[0], "display_name", "Damaged on arrival")
		frappe.db.set_value("Return Reason", self.reasons[1], "display_name", "Too small")
		for said, expected in (
			(say(r0="Shop", r1="Customer"), (True, True, False)),
			(say(r0="Customer", r1="Shop"), (False, True, True)),
			(say(r0="Shop", r1="Shop"), (False, False, True)),
			(say(r0="Customer", r1="Customer"), (False, True, False)),
		):
			with self.subTest(expected):
				self.assertEqual(tuple(words in said for words in (promise, counter, answer)), expected)

	def test_one_day_is_not_said_as_several(self):
		self.set_store(return_period=1)
		self.assert_says(self.read_sheet(), "You have one day from the day it arrived.", absent=("1 day",))

	def test_the_longest_advice_a_store_may_write_stays_above_what_follows(self):
		def write(title, text):
			tips = [{"title": title[:40], "text": text[:120]}] * 3
			self.set_store(custom_return_sheet_tips=frappe.as_json(tips))
			[page] = self.print(papers="sheet")
			return read_places(page)

		sentence = (
			"Take the time you need, on a clean floor, with the socks you will wear, and keep every tag on."
		)
		for title, text in (("W" * 40, "W" * 120), ("Donaudampfschiff " * 3, "Rücksendeetikett " * 8)):
			with self.subTest(title):
				places = write(title, text)
				last = min(y for words, y in places if words[:4] in ("WWWW", "Dona", "Rück"))
				self.assertGreater(last, return_sheet.LABEL_BOX[1] + 4, "over the line to cut along")
		said = "".join(words for words, _y in write("Take your time, at home, in peace", sentence))
		self.assertIn("".join(sentence.split()), "".join(said.split()), "nothing of a plain one is cut")

	def test_it_offers_no_exchange_of_an_order_that_takes_none(self):
		frappe.db.set_value(
			"Return Reason", self.reasons[0], return_requests.OFFERS_FIELD, return_requests.BOTH
		)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.prepare()
		self.assert_says(self.read_sheet(), "an exchange or a refund")
		self.order.db_set("custom_ecommerce_payment_mode", exchanges.GIFT_CARD)
		self.assert_says(self.read_sheet(), "tell us what comes back", absent=("an exchange or a refund",))

	def test_the_code_opens_the_request_on_the_order(self):
		"""And shows nothing of it to who holds the sheet: a parcel may be a present, and a sheet is thrown away. Without the
		key of the order, its buyer signs in first, then finds the request open."""
		key = set_order_access_key(self.order)
		self.prepare()
		with patch.object(return_sheet, "render", return_value=make_label("A sheet")) as render:
			self.print(papers="sheet")
		link = render.call_args.kwargs["link"]
		self.assertRegex(
			link, rf"^https?://[^/]+/[a-z-]+/account/orders/detail\?order_id={self.order.name}&return=1$"
		)
		self.assertNotIn(key, link)

	def test_it_is_one_a4_page_with_the_label_on_its_bottom_right_quarter(self):
		"""Swiss Post's label lies down, A6; another may stand, be larger, or start elsewhere than at zero."""
		sheet = make_label("THE SHEET", 210, 297)
		for given in ((148, 105), (105, 148), (210, 297), (62, 100)):
			for origin in (0, 40):
				with self.subTest(given=given, origin=origin):
					[page] = PdfReader(
						BytesIO(return_sheet.lay_label(sheet, make_label("MARK", *given, origin=origin)))
					).pages
					x, y = find(page, "MARK")
					self.assertGreaterEqual(x, 105)
					self.assertLessEqual(y, 148)
					self.assertEqual(round(float(page.mediabox.width) / return_sheet.MM), 210)

	def test_the_slip_comes_first_then_the_sheet_of_the_same_parcel(self):
		self.prepare()
		both, slip = self.print(), self.print(papers="slip")
		self.assertEqual(len(both), len(slip) + 1)
		self.assertIn("Scanthecodeabove", "".join(both[-1].extract_text().split()))
		self.assertNotIn("Scanthecodeabove", "".join(slip[-1].extract_text().split()))
		self.assertEqual(frappe.local.response.display_content_as, "inline")

	def test_a_paper_of_the_shop_keeps_its_margins_whatever_the_print_style_of_the_site(self):
		from bs4 import BeautifulSoup
		from frappe.utils.pdf import get_print_format_styles

		bare = {
			"doctype": "Print Style",
			"print_style_name": "ZZ Bare",
			"css": ".print-format { margin-left: 0 !important; }",
		}
		style = frappe.get_doc(bare).insert(ignore_permissions=True).name
		for doctype, name, paper in (
			("Delivery Note", self.note.name, "Commera Packing Slip"),
			("Sales Order", self.order.name, "Commera Order Confirmation"),
		):
			with self.subTest(paper):
				page = BeautifulSoup(frappe.get_print(doctype, name, paper, style=style), "html5lib")
				margins = {rule.name: rule.value for rule in get_print_format_styles(page)}
				self.assertEqual(
					[margins.get(f"margin-{side}") for side in ("left", "right")], ["14mm", "14mm"]
				)

	def test_the_store_looks_at_it_before_any_order(self):
		self.enterContext(patch.object(frappe.local, "response", frappe._dict()))
		for trial, expected in ((0, "printed here"), (1, "This frame falls on the label")):
			with self.subTest(trial):
				self.as_the_store(preview_sheet, trial)
				[page] = PdfReader(BytesIO(frappe.local.response.filecontent)).pages
				self.assertIn("".join(expected.split()), "".join(page.extract_text().split()))
		self.assertEqual(self.post.returns, [])

	def test_what_a_store_typed_is_text(self):
		self.set_store(
			custom_return_sheet_tips=frappe.as_json([{"title": "<b>A</b> & B", "text": ""}, None, None])
		)
		self.prepare()
		self.assert_says(self.read_sheet(), "<b>A</b> & B", "Leave the tags on")


class TestTheBuyer(SheetCase):
	def test_a_request_goes_back_with_the_label_that_came_with_the_parcel(self):
		self.prepare()
		request = self.accept(paid_by="Customer", label_kind="Swiss Post")
		self.prepare_request(request)
		self.assertEqual(len(self.post.returns), 1, "no second label")
		self.assertEqual(request.label_number, IDENT_CODE)

	def test_a_free_return_never_goes_back_with_the_label_to_pay(self):
		self.prepare()
		request = self.accept(paid_by="Shop", label_kind="Swiss Post")
		self.prepare_request(request)
		self.assertEqual([asked["buyer_pays"] for asked in self.post.returns], [True, False])
		self.assertNotEqual(request.label_number, IDENT_CODE)

	def test_the_label_in_the_parcel_goes_first_whatever_the_settings_became(self):
		self.set_store(custom_return_sheet_label="Shop")
		self.prepare()
		self.set_store(custom_return_label="None", custom_return_sheet_label="None")
		self.ask()
		[card] = self.read_page()["return_requests"]
		self.assertEqual((card["label_kind"], card["label_choices"][0]), ("swiss_post", "swiss_post"))
		request = self.answer_yes()
		self.assertEqual((request.paid_by, request.label_number), ("Shop", IDENT_CODE))
		self.assertEqual(len(self.post.returns), 1)

	def test_a_label_that_has_travelled_is_never_given_again(self):
		self.prepare()
		request = frappe._dict(name="RET", delivery_note=self.note.name, paid_by="Customer")
		self.assertEqual(return_sheet.find_packed_label(request, "Swiss Post")[1], IDENT_CODE)
		self.assertIsNone(return_sheet.find_packed_label(request, "Own label"))
		self.bring_back()  # a part of it, received without a scan
		self.assertIsNone(return_sheet.find_packed_label(request, "Swiss Post"))

	def test_the_stores_own_label_in_the_parcel_is_not_forgotten_either(self):
		"""The store gives none any more: its buyer still holds the one that came with the parcel, and pays nothing."""
		self.attach_own_label(make_label("OUR OWN LABEL"))
		self.set_store(custom_return_label="Own label", custom_return_sheet_label="Shop")
		self.prepare()
		self.set_store(
			custom_return_label="None", custom_return_label_file=None, custom_return_sheet_label="None"
		)
		self.assertEqual(self.read_prepaid(), [self.item_code])
		self.ask()
		[card] = self.read_page()["return_requests"]
		self.assertEqual((card["label_kind"], card["label_choices"][0]), ("own", "own"))
		request = self.answer_yes()
		self.assertEqual(
			(request.paid_by, request.label_kind, request.label_error), ("Shop", "Own label", None)
		)
		self.assertTrue(request.label_url)

	def test_a_label_of_the_store_makes_one_return_free(self):
		self.set_store(custom_return_sheet_label="Shop")
		self.prepare()
		self.assertEqual(self.read_prepaid(), [self.item_code])
		self.bring_back()
		self.assertEqual(self.read_prepaid(), [], "what comes back next follows the reasons of the store")

	def answer_yes(self):
		from commera.api.admin.return_requests import answer_return_request

		self.as_the_store(answer_return_request, self.get_request().name, accepted=1)
		return self.get_request()

	def prepare_request(self, request):
		from commera.orders import return_papers

		return_papers.prepare(request)

	def test_a_prepaid_label_in_the_parcel_makes_every_return_of_it_free(self):
		self.assertEqual(self.read_prepaid(), [])
		self.set_store(custom_return_sheet_label="Shop")
		self.prepare()
		self.assertEqual(self.read_prepaid(), [self.item_code])
		self.assertEqual(self.ask_for_a_change_of_mind(1), ["Shop"])

	def read_prepaid(self):
		frappe.set_user(self.shopper)
		told = account.get_return_options(self.order.name)
		self.assertEqual([reason["paid_by"] for reason in told["reasons"]], ["shop", "customer"])
		return told["prepaid"]

	def ask_for_a_change_of_mind(self, qty):
		from commera.api.storefront.orders import request_return

		frappe.set_user(self.shopper)
		request_return(
			self.order.name, [{"item_code": self.item_code, "qty": qty, "reason": self.reasons[1]}]
		)
		requests = frappe.get_all(DOCTYPE, {"sales_order": self.order.name}, ["delivery_note", "paid_by"])
		return [request.paid_by for request in sorted(requests, key=lambda one: one.delivery_note)]

	def test_the_other_parcel_of_that_order_is_not_free_for_all_that(self):
		note = make_two_parcels(self)
		self.set_store(custom_return_sheet_label="Shop")
		self.prepare()
		self.assertFalse(any(frappe.db.get_value("Delivery Note", note.name, [NUMBER, PAID_BY])))
		self.assertEqual(self.read_prepaid(), [], "one of its two parcels only")
		self.assertEqual(self.ask_for_a_change_of_mind(2), ["Shop", "Customer"])

	def test_who_scans_before_anybody_said_delivered_may_ask(self):
		"""The sheet was in the parcel: its buyer holds it. Its delay starts then, and does not last for ever."""
		left = {"custom_fulfilment_status": "Fulfilled", "custom_delivered_at": None}
		self.note.db_set({**left, "custom_fulfilled_at": now_datetime()})
		self.assertTrue(self.view()["can_return"])
		self.ask()
		self.assertEqual(self.get_request().delivery_note, self.note.name)

		self.get_request().db_set("status", return_requests.CANCELLED)
		self.note.db_set("custom_fulfilled_at", add_days(now_datetime(), -60))
		self.assertFalse(self.view()["can_return"])
		self.note.db_set("custom_fulfilled_at", now_datetime())
		self.set_store(custom_return_sheet=0)
		self.assertFalse(self.view()["can_return"], "no sheet, no code: the shop says when it is delivered")

	def test_nobody_holds_a_parcel_its_carrier_lost_or_brings_back(self):
		self.note.db_set({"custom_fulfilment_status": "Fulfilled", "custom_delivered_at": None})
		for said, may_return in (
			("Lost", False),
			("RTO", False),
			("Undelivered", False),
			("In Transit", True),
		):
			shipment = frappe._dict(custom_shipment_status=said)
			with patch.object(
				return_sheet, "read_package_shipments", return_value={self.note.name: shipment}
			):
				with self.subTest(said):
					self.assertEqual(self.view()["can_return"], may_return)

	def test_the_answer_gives_the_days_the_page_gave(self):
		"""Never said delivered: the thirty days run from the scan, not two weeks from the answer."""
		left = {"custom_fulfilment_status": "Fulfilled", "custom_delivered_at": None}
		self.note.db_set({**left, "custom_fulfilled_at": now_datetime()})
		self.ask()
		self.assertEqual(self.answer_yes().send_back_by, getdate(add_days(now_datetime(), 30)))

	def test_who_scans_the_sheet_signs_in_and_comes_back_to_the_request(self):
		link = urlsplit(return_sheet.get_return_link(self.order))
		page = load_page_controller(
			[frappe.get_app_path("commera", "themes", "commera_standard")], "pages/account/orders/detail.html"
		)
		use_request(self, f"{link.path}?{link.query}")
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)

		def read_page(user, order_name=self.order.name):
			frappe.set_user(user)
			frappe.local.form_dict = frappe._dict(order_id=order_name)
			return page.get_context(frappe._dict())

		for order_name in (self.order.name, "NO-SUCH-ORDER"):
			with self.assertRaises(frappe.Redirect):
				read_page("Guest", order_name)
		login = urlsplit(frappe.flags.redirect_location)
		self.assertTrue(login.path.endswith("/account/login"))
		[back] = parse_qs(login.query)["redirect-to"]
		self.assertIn(f"/account/orders/detail?order_id={self.order.name}&return=1", back)
		refused = read_page(self.other)
		self.assertEqual((refused.http_status_code, refused.order_view), (403, None))
		self.assertTrue(read_page(self.shopper).order_view["can_return"])

	def test_who_scans_without_being_signed_in_is_led_to_the_request(self):
		key = set_order_access_key(self.order)
		frappe.set_user("Guest")
		url = build_order_detail_view(self.order.name, key)["return_sign_in_url"]
		self.assertIn("/account/login?redirect-to=", url)
		self.assertIn("return%3D1", url)
		self.assertIn(key, url)
		self.assertIsNone(self.view()["return_sign_in_url"], "its buyer has the button")
		self.set_store(custom_online_returns_off=1)
		frappe.set_user("Guest")
		self.assertIsNone(build_order_detail_view(self.order.name, key)["return_sign_in_url"])


class TestAParcelThatComesBackWithoutAWord(SheetCase):
	def setUp(self):
		super().setUp()
		self.prepare()

	def find(self, typed):
		return [row["name"] for row in self.as_the_store(get_orders, search=typed)["orders"]]

	def note_back(self, number=IDENT_CODE):
		return self.as_the_store(note_parcel_back, self.order.name, number)["delivery_note"]

	def count_returns(self):
		conditions = [["customer", "=", self.order.customer]]
		page = self.as_the_store(get_orders, conditions=conditions, status="returns")
		return [(row["name"], row["return_state"]["key"]) for row in page["orders"]]

	def test_its_label_finds_the_order_scanned_or_typed(self):
		for typed in (IDENT_CODE, PRINTED_CODE, f" {PRINTED_CODE.replace('.', ' ')} "):
			with self.subTest(typed):
				self.assertEqual(self.find(typed), [self.order.name])
		self.assertEqual(self.find("990012345699999999"), [])
		self.assertEqual(self.find(self.order.name), [self.order.name])

	def test_the_label_of_a_request_finds_its_order_too(self):
		request = self.accept(paid_by="Shop", label_kind="Swiss Post")
		request.db_set("label_number", "990099999900000001")
		self.assertEqual(self.find("990099999900000001"), [self.order.name])

	def test_it_waits_for_the_store_until_the_goods_are_received(self):
		self.assertEqual(self.count_returns(), [])
		self.assertEqual(self.note_back(), self.note.name)
		self.assertIsNone(self.note_back(), "said once")

		[parcel] = self.read_page()["returned_parcels"]
		self.assertEqual((parcel["delivery_note"], parcel["number"]), (self.note.name, PRINTED_CODE))
		self.assertTrue(parcel["back_on"] and parcel["printed_on"] and parcel["delivered_on"])
		self.assertEqual((parcel["last_return_date"] - parcel["delivered_on"].date()).days, 30)
		self.assertEqual(self.count_returns(), [(self.order.name, "parcel_back")])

		self.bring_back()
		self.assertEqual((self.read_page()["returned_parcels"], self.count_returns()), ([], []))

	def test_a_return_note_begun_before_the_scan_receives_it_too(self):
		frappe.set_user("Administrator")
		note = make_delivery_note_return(self.note.name)
		note.insert(ignore_permissions=True)
		self.assertEqual(self.note_back(), self.note.name)
		self.assertEqual(len(self.read_page()["returned_parcels"]), 1, "a draft receives nothing")
		frappe.set_user("Administrator")
		note.submit()
		self.assertEqual((self.read_page()["returned_parcels"], self.count_returns()), ([], []))

	def test_looking_a_label_up_after_a_return_brings_nothing_back(self):
		request = self.accept(paid_by="Customer", label_kind="Swiss Post", label_number=IDENT_CODE)
		request.db_set("status", return_requests.RECEIVED)
		self.assertIsNone(self.note_back(), "the return of a request came by this label")
		request.db_set("status", return_requests.CANCELLED)
		self.note.db_set("per_returned", 100)
		self.assertIsNone(self.note_back(), "all of it is back")

	def test_a_label_looked_up_again_says_that_its_parcel_was_received(self):
		"""Else nothing answers, and what was left in the box has no way in."""

		def look_up(**again):
			answer = self.as_the_store(note_parcel_back, self.order.name, IDENT_CODE, **again)
			return tuple(answer[key] for key in ("delivery_note", "is_received", "is_left"))

		self.assertEqual(look_up(), (self.note.name, False, False))
		self.assertEqual(look_up(), (None, False, False), "its card is on the page")
		self.bring_back()
		self.assertEqual(look_up(), (None, True, True))
		self.assertEqual(self.read_page()["returned_parcels"], [], "looked up, not given back")
		self.assertEqual(look_up(again=1), (self.note.name, False, False))
		self.assertEqual(len(self.read_page()["returned_parcels"]), 1)
		self.as_the_store(forget_parcel_back, self.order.name, self.note.name)
		self.assertEqual(self.read_page()["returned_parcels"], [])
		self.assertEqual(look_up(), (None, True, True), "undone: what was received stays so")

		frappe.set_user("Administrator")
		make_delivery_note_return(self.note.name).insert(ignore_permissions=True).submit()
		for again in ({}, {"again": 1}):
			self.assertEqual(look_up(**again), (None, True, False))
		self.assertEqual(self.read_page()["returned_parcels"], [])

	def test_the_label_of_a_request_says_it_too_once_the_goods_are_in(self):
		request = self.accept(paid_by="Shop", label_kind="Swiss Post")
		request.db_set("label_number", "990099999900000001")
		for status, is_received in ((return_requests.ACCEPTED, False), (return_requests.RECEIVED, True)):
			request.db_set("status", status)
			answer = self.as_the_store(note_parcel_back, self.order.name, "990099999900000001")
			self.assertEqual((answer["delivery_note"], answer["is_received"]), (None, is_received))

	def test_the_rest_of_a_parcel_comes_back_after_a_part_of_it(self):
		"""One item was given back over the counter, the others come by the label: they are not forgotten."""
		self.bring_back()
		self.assertLess(frappe.db.get_value("Delivery Note", self.note.name, "per_returned"), 100)
		self.assertEqual(self.note_back(), self.note.name)
		self.assertEqual(len(self.read_page()["returned_parcels"]), 1)

	def test_a_parcel_given_back_is_no_longer_on_its_way_though_nobody_said_delivered(self):
		def read_state():
			page = self.read_page()
			[package] = page["packages"]
			return page["state"]["key"], package["per_returned"]

		self.note.db_set("custom_fulfilment_status", "Fulfilled")
		self.assertEqual(read_state(), ("fulfilled", 0))
		self.bring_back()
		state, share = read_state()
		self.assertEqual((state, 0 < share < 100), ("partially_returned", True))
		frappe.set_user("Administrator")
		make_delivery_note_return(self.note.name).insert(ignore_permissions=True).submit()
		self.assertEqual(read_state(), ("returned", 100))

	def test_a_parcel_noted_by_mistake_is_taken_back(self):
		self.note_back()
		self.as_the_store(forget_parcel_back, self.order.name, self.note.name)
		self.assertEqual(self.read_page()["returned_parcels"], [])
		self.assertEqual(self.note_back(), self.note.name)

	def test_one_a_request_waits_for_has_its_own_card(self):
		self.ask()
		self.assertIsNone(self.note_back())
		self.get_request().db_set("status", return_requests.CANCELLED)
		self.assertEqual(self.note_back(), self.note.name)

	def test_nothing_is_written_of_another_order_nor_of_a_wrong_number(self):
		self.assertIsNone(self.note_back("990012345699999999"))
		self.assertIsNone(self.note_back("not a number"))
		other = frappe.copy_doc(self.order)
		other.insert(ignore_permissions=True)
		self.assertIsNone(self.as_the_store(note_parcel_back, other.name, IDENT_CODE)["delivery_note"])
		self.assertIsNone(self.read_note(return_sheet.BACK_AT))

	def test_the_request_made_afterwards_gets_a_label_of_its_own(self):
		"""The label came back with the parcel: it does not travel twice."""
		self.note_back()
		request = frappe._dict(name="RET", delivery_note=self.note.name, paid_by="Customer")
		self.assertIsNone(return_sheet.find_packed_label(request, "Swiss Post"))


class TestWhoMay(SheetCase):
	def test_who_may_order_no_label_prints_all_the_same(self):
		"""A packer, or a mixed selection: the slips come out, and the sheet bears the address."""
		packer = make_staff_user("Stock User")
		frappe.set_user(packer)
		with patch("commera.api.admin.return_sheets.may_order_labels", return_value=False):
			[refusal] = prepare_sheets([self.note.name])["refusals"]
		self.assertIn("may not", refusal)
		self.assertEqual(self.post.returns, [])
		self.assertEqual(len(return_sheet.draw([self.note.name], True, True)) > 0, True)

	def test_a_refusal_names_the_orders_when_several_parcels_are_printed(self):
		here = ship(TestTheLabelOfAParcel.make_order(self), submit=False)
		self.post.refusal = {"success": False, "reason": "No"}
		[refusal] = self.prepare(self.note.name, here.name)
		for name in (self.order.name, here.items[0].against_sales_order):
			self.assertIn(name, refusal)

	def test_a_shopper_and_a_visitor_reach_none_of_it(self):
		self.prepare()
		for user in (self.shopper, "Guest"):
			frappe.set_user(user)
			for call in (
				lambda: prepare_sheets([self.note.name]),
				lambda: print_papers([self.note.name]),
				preview_sheet,
				lambda: note_parcel_back(self.order.name, IDENT_CODE),
				lambda: forget_parcel_back(self.order.name, self.note.name),
			):
				with self.subTest(user=user), self.assertRaises(frappe.PermissionError):
					call()

	def test_what_is_asked_is_a_list_of_parcels(self):
		for wrong in ([], "{}", [str(n) for n in range(101)]):
			with self.subTest(wrong), self.assertRaises(frappe.ValidationError):
				self.as_the_store(prepare_sheets, wrong)
		with self.assertRaises(frappe.ValidationError):
			self.as_the_store(print_papers, [self.note.name], "everything")


def make_two_parcels(case):
	"""Another order: its two pieces travelled apart, and both have arrived."""
	frappe.set_user("Administrator")
	case.order = make_test_sales_order("Shopping Cart")
	case.order.db_set("owner", case.shopper)
	case.item_code = case.order.items[0].item_code
	case.note, other = (case.deliver(case.order, qty=1) for _parcel in range(2))
	for note in (case.note, other):
		note.db_set("shipping_address_name", case.home)
	return other


def make_label(words, width=148, height=105, origin=0) -> bytes:
	"""A page of that size, in millimetres, with its words in the middle."""
	from weasyprint import HTML

	html = f"<style>@page {{ size: {width}mm {height}mm; margin: 0 }} p {{ margin: {height / 2 - 4}mm 0 0 {width / 2 - 10}mm; font: 10px sans-serif }}</style><p>{words}</p>"
	content = HTML(string=html).write_pdf()
	if not origin:
		return content
	from pypdf import Transformation

	pages, out = PdfWriter(), BytesIO()
	page = pages.add_page(PdfReader(BytesIO(content)).pages[0])
	page.add_transformation(Transformation().translate(origin, origin))
	right, top = float(page.mediabox.width) + origin, float(page.mediabox.height) + origin
	page.mediabox = page.cropbox = page.trimbox = page.bleedbox = page.artbox = RectangleObject(
		(origin, origin, right, top)
	)
	pages.write(out)
	return out.getvalue()


def find(page, words) -> tuple[float, float]:
	"""Where these words are, in millimetres from the bottom left corner."""
	places = []

	def look(text, matrix, text_matrix, *_font):
		if words in text:
			a, b, c, d, e, f = matrix
			x, y = text_matrix[4], text_matrix[5]
			places.append((a * x + c * y + e, b * x + d * y + f))

	page.extract_text(visitor_text=look)
	return tuple(side / return_sheet.MM for side in places[0])
