# //// Neoffice — added file (no upstream equivalent): the card of a return or an exchange on the order's page.
"""The words and the steps of the card, from the request as `read_requests` reads it: no order is made here."""

import datetime
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from commera.shop_themes import returns_view
from commera.shop_themes.returns_view import describe_request, say_day, say_moment

ASKED, ANSWERED, BACK = (
	datetime.datetime(2026, 12, 22, 18, 20),
	datetime.datetime(2026, 12, 23, 9, 10),
	datetime.datetime(2026, 12, 28, 11, 35),
)
LAST_DAY = datetime.date(2027, 1, 17)
TITLES = {"APRON-M": "Linen apron", "MUG": "Stoneware mug"}
LABEL = {
	"kind": "label",
	"title": "Your return label",
	"detail": "Swiss Post, paid by the shop",
	"url": "/label.pdf",
	"address": [],
}


def make_line(item_code="MUG", qty=1, reason="Damaged on arrival"):
	return frappe._dict(item_code=item_code, item_name=item_code, qty=qty, reason=reason)


def make_money(**changes):
	money = {
		"credit_note": None,
		"amount": 45.0,
		"refunded": 0.0,
		"owed": 0.0,
		"kept": False,
		"refunded_on": None,
		"method": None,
	}
	return {**money, **changes}


def make_request(status="Requested", **fields):
	values = {
		"name": "RET-1",
		"status": status,
		"creation": ASKED,
		"answered_on": None if status == "Requested" else ANSWERED,
		"received_on": BACK if status == "Received" else None,
		"answer": None,
		"wish": "Refund",
		"paid_by": "Customer",
		"label_kind": "None",
		# only what was accepted has a last day: a refusal at first sight has none
		"send_back_by": None if status in ("Requested", "Refused") else LAST_DAY,
		"exchange": None,
		"lines": [make_line()],
		"money": make_money(),
	}
	return frappe._dict(values, **fields)


def make_exchange(status="Requested", *, items=None, lines=None, order="SO-2", **exchange):
	same = {
		"item_code": "MUG",
		"wanted": "MUG",
		"from_label": None,
		"to_label": None,
		"is_same": True,
		"qty": 1,
	}
	order = None if status == "Requested" else order
	told = {
		"order": order,
		"url": order and f"/account/orders/detail?order_id={order}",
		"items": items or [same],
		"leaves_at_once": False,
		"shipped_on": None,
		"delivered_on": None,
		"is_settled": False,
		"is_under_way": False,
		"due": 0.0,
	}
	return make_request(
		status, wish="Exchange", exchange={**told, **exchange}, **({"lines": lines} if lines else {})
	)


def make_size_exchange(status, *, is_size=True, **exchange):
	item = {
		"item_code": "APRON-M",
		"wanted": "APRON-L",
		"from_label": "M",
		"to_label": "L",
		"is_same": False,
		"is_size": is_size,
		"qty": 1,
	}
	lines = [make_line("APRON-M", reason="Wrong size")]
	return make_exchange(status, items=[item], lines=lines, **exchange)


class ViewCase(UnitTestCase):
	paper = None

	def setUp(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"
		for name, answer in (
			("read_paper", lambda _request: self.paper),
			("may_read_paper", lambda *_paper: True),
			("takes_items_in_store", lambda: True),
			("get_pdf_url", lambda _kind, name: f"/{name}.pdf"),
		):
			patcher = patch.object(returns_view, name, side_effect=answer)
			patcher.start()
			self.addCleanup(patcher.stop)

	def describe(self, request):
		return describe_request(request, TITLES, "CHF")

	def steps(self, request):
		return [(step["label"], step["state"], step["detail"]) for step in self.describe(request)["steps"]]


class TestARefund(ViewCase):
	def test_the_card_says_what_comes_back_and_why(self):
		card = self.describe(make_request(lines=[make_line("APRON-M", reason="Changed my mind")]))
		self.assertEqual(card["title"], "Return: Linen apron")
		self.assertEqual(card["subtitle"], "Changed my mind")
		self.assertEqual(card["state"], {"key": "requested", "label": "Requested"})

	def test_a_reason_shared_by_two_items_is_said_once(self):
		lines = [make_line(), make_line("APRON-M"), make_line("CUP", reason="Changed my mind")]
		card = self.describe(make_request(lines=lines))
		self.assertEqual(card["title"], "Return: Stoneware mug and 2 more")
		self.assertEqual(card["subtitle"], "Damaged on arrival, Changed my mind")

	def test_a_reason_is_said_in_the_language_of_the_buyer(self):
		french = {"Damaged on arrival": "Abîmé à l'arrivée"}
		with patch("commera.shop_themes.returns_view._", lambda text, **_context: french.get(text, text)):
			self.assertEqual(self.describe(make_request())["subtitle"], french["Damaged on arrival"])

	def test_an_item_returned_without_a_reason_has_no_second_line(self):
		self.assertEqual(self.describe(make_request(lines=[make_line(reason=None)]))["subtitle"], "")

	def test_once_accepted_the_parcel_is_awaited_until_a_day(self):
		request = make_request("Accepted")
		self.assertEqual(self.describe(request)["state"], {"key": "accepted", "label": "To send back"})
		self.assertEqual(
			self.steps(request),
			[
				("Request sent", "done", say_moment(ASKED)),
				("Accepted", "done", say_moment(ANSWERED)),
				("You bring or send the item back", "current", f"Until {say_day(LAST_DAY)}"),
				("Refund", "to_come", returns_view.say_money(45, "CHF")),
			],
		)

	def test_a_label_of_swiss_post_says_where_the_parcel_goes(self):
		[*_before, sending, _money] = self.steps(make_request("Accepted", label_kind="Swiss Post"))
		self.assertEqual(sending[:2], ("Drop the parcel at Swiss Post", "current"))

	def test_a_request_with_no_last_day_names_none(self):
		self.assertEqual(self.steps(make_request("Accepted", send_back_by=None))[2][2], "")

	def test_the_money_ends_the_walk_with_its_credit_note(self):
		money = make_money(
			credit_note="CN-1", refunded=45.0, refunded_on=datetime.date(2026, 12, 28), method="TWINT"
		)
		card = self.describe(make_request("Received", money=money))
		self.assertEqual(card["state"], {"key": "refunded", "label": "Refunded"})
		self.assertEqual({step["state"] for step in card["steps"]}, {"done"})
		self.assertIn("refunded", card["steps"][-1]["label"])
		self.assertIn("TWINT", card["steps"][-1]["detail"])
		self.assertEqual(card["credit_note"]["url"], "/CN-1.pdf")
		self.assertIsNone(card["exchange_order"])

	def test_a_refund_names_the_method_as_the_checkout_did(self):
		money = make_money(refunded_on=datetime.date(2026, 12, 28), method="Stripe")
		self.assertTrue(returns_view.say_refund(money).startswith("By Credit Card, on "))


class TestAnExchange(ViewCase):
	def test_the_same_item_is_said_new(self):
		card = self.describe(make_exchange())
		self.assertEqual(card["title"], "Exchange: Stoneware mug")
		self.assertEqual(card["subtitle"], "Damaged on arrival \u00b7 the same item, new")

	def test_a_size_is_said_against_the_other(self):
		self.assertEqual(self.describe(make_size_exchange("Requested"))["subtitle"], "Size M for size L")

	def test_another_choice_is_said_by_its_values(self):
		self.assertEqual(self.describe(make_size_exchange("Requested", is_size=False))["subtitle"], "M for L")

	def test_the_steps_run_to_the_new_item(self):
		self.assertEqual(
			[step[:2] for step in self.steps(make_exchange())],
			[
				("Request sent", "done"),
				("The shop answers you", "current"),
				("You bring or send the item back", "to_come"),
				("We receive the item", "to_come"),
				("The new item leaves for you", "to_come"),
			],
		)
		request = make_exchange("Accepted")
		request.label_kind = "Swiss Post"
		self.assertEqual(
			[step[:2] for step in self.steps(request)],
			[
				("Request sent", "done"),
				("Accepted", "done"),
				("Drop the parcel at Swiss Post", "current"),
				("We receive the item", "to_come"),
				("The new item leaves for you", "to_come"),
			],
		)

	def test_the_item_back_the_new_one_is_awaited(self):
		request = make_size_exchange("Received")
		card = self.describe(request)
		self.assertEqual(card["state"]["key"], "received")
		self.assertEqual(
			self.steps(request)[2:],
			[
				("Size M received at the shop", "done", say_moment(BACK)),
				("The new item leaves for you", "current", ""),
			],
		)

	def test_the_new_item_sent_ends_the_exchange_with_its_order(self):
		card = self.describe(make_size_exchange("Received", shipped_on=BACK))
		self.assertEqual(card["state"], {"key": "exchanged", "label": "Exchanged"})
		last = card["steps"][-1]
		self.assertEqual((last["label"], last["state"]), ("Size L sent", "done"))
		self.assertEqual(last["detail"], say_day(BACK, short_year=True))
		self.assertEqual(
			card["exchange_order"],
			{
				"name": "SO-2",
				"url": "/account/orders/detail?order_id=SO-2",
				"detail": "The order of your exchange, nothing to pay",
			},
		)

	def test_the_new_item_delivered_says_its_day(self):
		request = make_size_exchange(
			"Received", shipped_on=BACK, delivered_on=datetime.datetime(2026, 12, 29, 10, 0)
		)
		self.assertIn("Delivered on", self.steps(request)[-1][2])

	def test_a_choice_that_is_no_size_is_never_called_one(self):
		steps = self.steps(make_size_exchange("Received", is_size=False, shipped_on=BACK))
		self.assertEqual([step[0] for step in steps[2:]], ["Received at the shop", "New item sent"])

	def test_an_exchange_sent_at_once_leaves_before_the_first_is_back(self):
		waiting = self.steps(make_exchange("Accepted", leaves_at_once=True))
		self.assertEqual(
			[step[:2] for step in waiting[2:]],
			[
				("The new item leaves for you", "current"),
				("You bring or send the item back", "current"),
				("We receive the item", "to_come"),
			],
		)
		request = make_exchange("Accepted", leaves_at_once=True, shipped_on=BACK)
		self.assertEqual([step[:2] for step in self.steps(request)[2:3]], [("New item sent", "done")])
		card = self.describe(request)
		self.assertEqual(card["state"]["key"], "accepted", "the first is still awaited")
		self.assertEqual(card["exchange_order"]["name"], "SO-2")

		request = make_exchange("Received", leaves_at_once=True, shipped_on=BACK)
		self.assertEqual(self.describe(request)["state"]["key"], "exchanged")

	def test_no_money_is_spoken_of(self):
		request = make_size_exchange("Received", shipped_on=BACK)
		request.money = make_money(credit_note="CN-1", refunded=45.0, refunded_on=datetime.date(2026, 12, 28))
		card = self.describe(request)
		self.assertIsNone(card["credit_note"])
		self.assertNotIn("refunded", " ".join(step["label"] for step in card["steps"]))
		self.assertEqual(card["state"]["key"], "exchanged")

	def test_the_order_of_the_exchange_waits_for_the_first_item(self):
		self.assertIsNone(self.describe(make_exchange("Accepted"))["exchange_order"])
		self.assertEqual(self.describe(make_exchange("Received"))["exchange_order"]["name"], "SO-2")

	def test_a_refusal_ends_an_exchange_too(self):
		card = self.describe(make_exchange("Refused", order=None))
		self.assertEqual(card["state"]["key"], "refused")
		self.assertEqual(len(card["steps"]), 2)

	def test_an_exchange_closed_without_the_first_item_says_what_is_owed(self):
		"""The card said « Refused », and « nothing to pay » beside an order the buyer now owes."""
		request = make_size_exchange("Refused", shipped_on=BACK, leaves_at_once=True, due=64.85)
		request.send_back_by = LAST_DAY
		card = self.describe(request)
		self.assertEqual(card["state"], {"key": "refused", "label": "Closed"})
		self.assertEqual(
			[step[:2] for step in self.steps(request)],
			[
				("Request sent", "done"),
				("Accepted", "done"),
				("Size L sent", "done"),
				("Closed by the shop", "done"),
			],
		)
		self.assertEqual(card["exchange_order"]["detail"], "The order of your exchange, now to pay")
		request.exchange["due"] = 0
		self.assertEqual(self.describe(request)["exchange_order"]["detail"], "The order of your exchange")

	def test_a_return_closed_without_the_item_does_not_say_refused(self):
		card = self.describe(make_request("Refused", send_back_by=LAST_DAY))
		self.assertEqual(card["state"]["label"], "Closed")
		self.assertEqual([step["label"] for step in card["steps"]][1:], ["Accepted", "Closed by the shop"])

	def test_it_is_not_taken_back_once_the_new_item_is_being_prepared(self):
		"""The button was there, and only answered no."""
		for is_under_way in (False, True):
			card = self.describe(make_exchange("Accepted", is_under_way=is_under_way))
			self.assertEqual((card["is_open"], card["can_cancel"]), (True, not is_under_way))
		self.assertFalse(self.describe(make_exchange("Received"))["is_open"])


class TestThePaper(ViewCase):
	paper = LABEL

	def test_the_paper_is_offered_while_the_parcel_is_awaited(self):
		self.assertEqual(self.describe(make_exchange("Accepted"))["paper"], LABEL)
		for request in (make_exchange(), make_exchange("Received"), make_request("Refused")):
			self.assertIsNone(self.describe(request)["paper"], request.status)

	def test_a_return_without_a_paper_has_none(self):
		self.paper = None
		self.assertIsNone(self.describe(make_request("Accepted"))["paper"])
