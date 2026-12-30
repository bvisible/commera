# //// Neoffice — added file (no upstream equivalent)
"""How an order says it is paid and handed over, on the buyer's pages."""

from contextlib import contextmanager
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt, getdate

from commera.buy_again import get_lines_to_buy_again
from commera.checkout.recipients import read_name
from commera.commera_b2b.offline import (
	ACCOUNT,
	GIFT_CARD,
	PICKUP,
	TRANSFER,
	get_method_name,
	get_order_to_pay_url,
	is_offline,
)
from commera.commera_loyalty.card_page import add_order_card_looks
from commera.commera_loyalty.orders import get_amount_paid_by_card
from commera.commera_loyalty.sales import get_card_items
from commera.localization import street
from commera.localization.formatter import Formatter
from commera.localization.resolver import get_request_path
from commera.neo_order_access import get_customer_order_condition, read_exchange_dues
from commera.order_access import CUSTOMER_ACCESS, OWNER_ACCESS
from commera.order_documents import get_order_documents
from commera.orders.early_discount import tell_buyer
from commera.orders.neo_lifecycle import owes_no_delivery
from commera.orders.neo_payments import read_credited_off
from commera.orders.neo_returns import waits_for_a_request
from commera.orders.packages import is_number_early
from commera.orders.payments import (
	describe_payment_state,
	read_orders_payments_batch,
	read_paid_orders,
)
from commera.orders.return_requests import takes_requests
from commera.orders.returns import read_return_windows
from commera.orders.till import was_taken_at_the_counter
from commera.sdk.format import url
from commera.shop_contact import get_contact, get_contact_link
from commera.shop_themes import orders_view as upstream
from commera.shop_themes import pickup_view
from commera.shop_themes.papers_view import (
	get_order_papers,
	get_parcel_headline,
	get_parcel_state,
	get_parcel_steps,
)
from commera.shop_themes.returns_view import RETURN_ENDS, build_return_cards, get_window_label
from commera.webshop_catalog.quantities import describe_unit

# What the words of an order read of it, beside what upstream reads.
ORDER_FIELDS = ("order_type", "skip_delivery_note")


@contextmanager
def sign_in_when_refused():
	"""A visitor whose link has no key, as by the code of a return sheet, signs in and comes back to the page as it was asked for.
	One of no order is answered the same: nobody learns which orders exist."""
	try:
		yield
	except frappe.PermissionError:
		if frappe.session.user != "Guest":
			raise
		request = getattr(frappe.local, "request", None)
		query = request.query_string.decode() if request else ""
		page = f"{get_request_path() or url('/account/orders/detail')}{'?' if query else ''}{query}"
		frappe.flags.redirect_location = f"{url('/account/login')}?{urlencode({'redirect-to': page})}"
		raise frappe.Redirect(302) from None


def get_return_sign_in_url(so_doc, is_owner: bool, is_cancelled: bool) -> str | None:
	"""For a visitor who holds the link of the order, as our emails give it: only its buyer asks for a return. Signed in, they come
	back to this order with the request open, as by the code of the return sheet (orders/return_sheet.py)."""
	if is_owner or is_cancelled or frappe.session.user != "Guest" or not takes_requests():
		return None
	if not any(window["is_open"] for window in read_return_windows(so_doc.name)):
		return None
	query = {"order_id": so_doc.name, "key": so_doc.get("custom_order_access_key") or "", "return": 1}
	page = f"{url('/account/orders/detail')}?{urlencode(query)}"
	return f"{url('/account/login')}?{urlencode({'redirect-to': page})}"


def has_only_cards(order: dict, cards: set[str] | None = None) -> bool:
	cards = get_card_items() if cards is None else cards
	return all(line["item_code"] in cards for line in order["items"])


def describe_without_delivery(
	order: dict, badge: dict, payment: str, cards: set[str] | None = None
) -> tuple[dict, str, str]:
	"""The badge, the headline and the line under it of an order nothing is carried for: gift cards
	alone, sent by email once paid, or a service taken at the office."""
	only_cards = has_only_cards(order, cards)
	due = only_cards and payment in ("pending", "partially_paid")
	if badge["key"] == "delivered" and not due and not order.get("gift_cards_due"):
		sent = only_cards and payment != "refunded"
		return badge, _("Sent by email") if sent else badge["label"], ""
	if badge["key"] in ("to_fulfil", "delivered"):
		badge = {"key": "to_fulfil", "label": _("Confirmed")}
		return (
			badge,
			_("Order placed"),
			_("Confirmed {0}").format(
				upstream.format_day_label(order.get("placed_on"), lowercase_relative=True)
			),
		)
	return badge, "", ""


def describe_customer_payment(order, paid_orders: dict) -> dict:
	"""An order taken at the office carries the cash-on-delivery a new order gets by default
	(order_access.set_default_payment_mode): nobody chose it, so the customer is not told to pay at the door."""
	state = describe_payment_state(order, paid_orders)
	if state["key"] == "cod" and order.order_type != "Shopping Cart":
		return {"key": "pending", "label": _("Payment pending")}
	if state["key"] == "at_pickup":  # the merchant's words are « to collect »
		return {"key": "at_pickup", "label": _("To pay in store")}
	return state


def is_payable(order, state_key: str, paid_amount: float) -> bool:
	"""No « Pay » for what is paid another way: on delivery, by a transfer and its slip, on account, in store,
	or on the invoice (ERPNext's amount only counts what was paid against the order itself)."""
	if order.get("custom_ecommerce_payment_mode") in (TRANSFER, ACCOUNT, PICKUP):
		return False
	if state_key not in ("pending", "partially_paid") or read_credited_off([order.name]):
		return False  # ERPNext would ask for what came back too: the invoice asks for the rest alone
	if flt(order.get("per_billed"), 2) > 0:
		return False  # billed, even in part, it is paid on its invoice: ERPNext would ask the whole again
	return state_key == "pending" or abs(paid_amount - flt(order.advance_paid)) < 0.01


# "Paid by TWINT on 16 December": the day of the last receipt.
def get_paid_day(allocated) -> str:
	dates = [getdate(row["entry"].posting_date) for row in (allocated.payments if allocated else [])]
	if not dates:
		return ""
	day, formatter = max(dates), Formatter.current()
	return formatter.day(day, long=True) if day.year == getdate().year else formatter.date(day, "long")


def add_customer_orders(condition, shopper):
	"""And the orders of the shopper's customer, which the old /orders listed (order_access.CUSTOMER_ACCESS)."""
	return condition | get_customer_order_condition(shopper)


def get_support_contact(order_name: str = "") -> dict:
	"""Upstream writes to the site's outgoing mailbox, that often nobody reads: here, the contact of the shop's other
	pages, its contact page when it gives none."""
	email = get_contact()["email"]
	subject = _("Order {0}").format(order_name) if order_name else _("Order support")
	return {"email": email, "href": get_contact_link(subject), "is_email": bool(email)}


def name_recipient(order: dict) -> str:
	"""Who a delivery is for: the name typed for it, else the customer's."""
	title = order["shipping_address"].get("address_title")
	return cstr(read_name(title, order.get("customer")) or order.get("customer_name") or title)


def get_place(store: str) -> dict | None:
	return pickup_view.get_place(store)


def describe_stage(stage: dict) -> dict | None:
	"""The badge upstream has no word for: nothing is packed or shipped of an order collected in store, and what was
	never delivered is "Completed" (lifecycle.describe_state)."""
	if pickup_view.is_pickup_stage(stage):
		return pickup_view.describe_badge(stage)
	return {"key": "delivered", "label": stage["label"]} if stage["key"] == "delivered" else None


def get_left_to_pay(order: dict, paid: float = 0.0) -> float:
	"""What came back before it was paid is not asked any more, whoever collects the rest: see get_order_due."""
	name, total = cstr(order["name"]), flt(order.get("rounded_total") or order.get("grand_total"))
	if name in (dues := read_exchange_dues([name])):
		return dues[name]
	precision = frappe.get_precision("Sales Order", "grand_total", order.get("currency"))
	return max(flt(total - read_credited_off([name]).get(name, 0.0) - paid, precision), 0.0)


def say_next_step(
	order: dict, badge: dict, sig: dict, payment: str, refunded: float, return_period: int
) -> str | None:
	"""The line under an order of the list, where upstream's would be wrong. None: upstream's is right."""
	key, currency = badge["key"], order["currency"]
	if key in ("cancelled", "returned"):
		# what was given back, not the order's total: a part of it may never have been paid
		if payment != "refunded" or not refunded:
			return None
		return _("Refunded {0}").format(upstream.format_money_plain(refunded, currency))
	if key == "on_hold" or not pickup_view.is_pickup_stage(order.get("stage")):
		return None
	if key != "delivered":
		due = get_left_to_pay(order) if payment == "at_pickup" else 0
		return pickup_view.get_next_step(key, upstream.format_money_plain(due, currency) if due else "")
	day = upstream.format_day_label(sig.get("delivered_at"), lowercase_relative=True)
	parts = [
		_("Collected {0}", context="Store pickup").format(day)
		if day
		else _("Collected", context="Store pickup")
	]
	windows = read_return_windows(order["name"], return_period) if return_period else []
	if label := upstream.format_return_label(windows, upstream.RETURN_SUMMARIES):
		parts.append(label)
	return " · ".join(parts)


def say_refund_day(payment: dict, now) -> str:
	"""Upstream read its own label back as a date: « 25 décembre 2026 » is none, and the page answered 500."""
	return upstream.format_compact_date(payment.get("refunded_on") or payment["refunded_on_label"], now)


class OrderRows:
	"""The rows of the list of orders: what they say in our words."""

	def __init__(self, paid_orders: dict, return_period: int):
		self.paid_orders, self.return_period = paid_orders, return_period
		self.cards = None  # read once, and only for a shop that sold some

	def describe_payment(self, order) -> dict:
		return describe_customer_payment(order, self.paid_orders)

	def tell(
		self, order: dict, badge: dict, sig: dict, meta, payment_state: dict
	) -> tuple[dict, tuple | None]:
		"""(the badge, (its line, is it urgent, why it is held) or None where upstream's words are right)."""
		payment = payment_state["key"]
		refunded = flt((self.paid_orders.get(cstr(order["name"])) or {}).get("refunded"))
		line = say_next_step(order, badge, sig, payment, refunded, self.return_period)
		if meta and owes_no_delivery(meta):  # "Ships soon" for what is never shipped
			self.cards = get_card_items() if self.cards is None else self.cards
			badge, headline, _under = describe_without_delivery(order, badge, payment, self.cards)
			line = headline or line
		return badge, None if line is None else (line, False, "")

	def add_card_looks(self, rows: list[dict]):
		"""A gift card shows itself in the list too, as on the page of its order."""
		for row in rows:
			first = row["items"][:1]
			add_order_card_looks(row["name"], first)
			card = first[0].get("gift_card") if first else None
			row["product_summary"]["card"] = card["drawing"] if card else None


class OrderPage:
	"""The page of one order: upstream builds it, this corrects what it reads and adds what our page says more."""

	def __init__(self, order: dict, so_doc, packages: list[dict]):
		self.order, self.so_doc, self.packages = order, so_doc, packages
		self.mode = order.get("payment_mode")
		self.is_pickup = bool(cint(so_doc.get("custom_is_store_pickup")))
		self.returns = build_return_cards(order) if order["access"] == OWNER_ACCESS else []
		# a request has its own card, which says where it is: only a return begun by the office marks the line
		self.requested = {code for card in self.returns if card["is_open"] for code in card["item_codes"]}
		for package in packages:
			if is_number_early(package["status"], package["label"]):
				package["tracking"] = None
			if self.is_pickup and package["status"] == "fulfilled":  # it was handed over
				package.update(status="delivered", delivered_at=package.get("fulfilled_at"))

	def read_payments(self) -> dict:
		name = cstr(self.order["name"])
		receipts = read_orders_payments_batch([name], orders={name: self.so_doc})
		self.receipts = receipts.get(name)
		self.paid_orders = read_paid_orders([name], orders={name: self.so_doc}, allocated_by_order=receipts)
		return self.paid_orders

	def complete_payment(self, summary: dict):
		order, mode, state, paid = self.order, self.mode, summary["state_key"], summary["paid_amount"]
		received = self.receipts.payments if self.receipts else []
		# « Pay at Pickup » is what the buyer chose, not how the money came: it may have come by a transfer.
		# And nobody chose the cash on delivery of an order taken at the office: see describe_customer_payment.
		if (received and mode == PICKUP) or (mode == "COD" and self.so_doc.order_type != "Shopping Cart"):
			summary["method"] = None
		elif mode == TRANSFER and summary["method"]:
			summary["method"] = get_method_name(mode, self.so_doc)
		# Only a provider gets the money back itself: nothing is « refunded to On Account », nor is the whole of it
		# when a gift card paid a part: that part goes back on the card.
		by_hand = mode == "COD" or (is_offline(mode) and mode != GIFT_CARD)
		in_part_by_card = 0 < get_amount_paid_by_card(self.so_doc) < paid
		summary["refunded_to"] = None if by_hand or in_part_by_card else summary["method"]
		# A free order reads « no payment due », never « paid ».
		totals = self.paid_orders.get(cstr(order["name"])) or {}
		summary["nothing_due"] = state == "paid" and bool(totals.get("zero_due")) and not is_offline(mode)
		summary["paid_on_label"] = get_paid_day(self.receipts)
		summary["refunded_on"] = totals.get("refunded_on")
		summary["paid_in_store"] = bool(received) and all(
			was_taken_at_the_counter(row["entry"]) for row in received
		)
		summary["left_to_pay"] = left = get_left_to_pay(order, paid)
		summary["cod_due_amount"] = min(summary["cod_due_amount"], left)
		# What is left to pay to the shop that hands the order over.
		is_hidden = order["access"] == "limited" or order["is_cancelled"]
		summary["due_in_store"] = 0.0 if is_hidden else pickup_view.get_due_in_store(mode, state, left, 0.0)

	def complete(self, view: dict, shipment_statuses: dict) -> dict:
		order, so_doc, payment = self.order, self.so_doc, view["payment_summary"]
		is_mine = view["is_owner"] or order["access"] == CUSTOMER_ACCESS
		payment["early_discount"] = None if view["is_limited"] else tell_buyer(so_doc)
		documents = None
		if is_mine:
			is_payable_here = is_payable(so_doc, payment["state_key"], payment["paid_amount"])
			documents = get_order_documents(so_doc, is_payable_here)
		self.complete_lines(view)
		self.complete_parcels(view["packages"], shipment_statuses)
		self.complete_headline(view)
		view.update(
			is_mine=is_mine,
			buy_again=get_lines_to_buy_again(order) if is_mine else None,
			papers=get_order_papers(cstr(order["name"])) if is_mine else [],
			documents=documents,
			returns=self.returns,
			return_label=get_window_label(view["return_info"]["windows"]) if view["can_return"] else "",
			return_sign_in_url=get_return_sign_in_url(so_doc, view["is_owner"], order["is_cancelled"]),
			return_waits=bool(self.requested)
			and takes_requests()
			and waits_for_a_request(cstr(order["name"])),
			# upstream's page writes "City, State, PIN" and the country in English itself
			address_lines=street.get_address_lines(order["shipping_address"])
			if order.get("shipping_address")
			else [],
			# a transfer order is paid from the order itself (commera_b2b)
			order_to_pay_url=get_order_to_pay_url(so_doc)
			if view["is_owner"] and not order["is_cancelled"]
			else None,
		)
		return view

	def complete_lines(self, view: dict):
		"""The stock a line comes from with its date, and a gift card, which shows itself (commera_loyalty)."""
		by_line = {cstr(item["line_id"]): item for item in self.order["items"]}
		by_code = {cstr(item["item_code"]): item for item in self.order["items"]}
		lines = [line for package in view["packages"] for line in package["lines"]]
		for line in lines + view["unfulfilled_items"] + view["cancelled_items"]:
			ordered = by_line.get(line["line_id"]) or by_code.get(line["item_code"]) or {}
			unit = (ordered.get("sold_by") or {}).get("unit")
			line.update(
				source_note=ordered.get("source_note"),
				gift_card=ordered.get("gift_card"),
				sold_by=describe_unit(line["qty"], unit),  # a parcel may hold a part of what was ordered
			)

	def complete_parcels(self, packages: list[dict], shipment_statuses: dict):
		"""Each parcel says where it is itself, as on the account's deliveries."""
		for package, read in zip(packages, self.packages, strict=True):
			shipment = frappe._dict(custom_shipment_status=shipment_statuses.get(read.get("shipment"), ""))
			state = get_parcel_state(package["status"], shipment, bool(package["held"]))
			package["steps"] = get_parcel_steps(state, self.is_pickup)
			package["headline"] = (
				_("Returned", context="Parcel")
				if package["all_returned"]
				else get_parcel_headline(state, package["delivered_at"], self.is_pickup)
			)

	def complete_headline(self, view: dict):
		order, badge, payment = self.order, view["badge"], view["payment_summary"]
		told = view["hero_headline"], view["hero_subline"], view["stepper"]
		no_delivery = owes_no_delivery(self.so_doc)
		if no_delivery:
			badge, headline, subline = describe_without_delivery(order, badge, payment["state_key"])
			told = (headline, subline, []) if headline else (*told[:2], [])
		elif badge["key"] == "returned" and payment["state_key"] == "not_charged":
			# it came back before it was paid: no money goes back, the return is the last step
			delivered, returned, *_refunded = told[2]
			told = (*told[:2], [delivered, {**returned, "state": "done", "sr_state": _("Completed")}])
		handed_over = [package["delivered_at"] for package in view["packages"] if package["delivered_at"]]
		handed_over = max(handed_over, default=None)
		visit = None
		if self.is_pickup:  # it has its own title, its own steps, and says where to come
			return_line = view["return_info"].get("return_headline") if view["can_return"] else ""
			place, due = view["pickup_store"], payment["due_in_store"]
			visit, told = pickup_view.tell_visit(
				order, badge["key"], place, due, handed_over, return_line, view["can_cancel"], told
			)
		view["hero_headline"], view["hero_subline"], stepper = told
		view.update(
			badge=badge,
			visit=visit,
			stepper=[] if no_delivery else stepper,
			owes_no_delivery=no_delivery,
			delivered_label=get_parcel_headline("delivered", handed_over, self.is_pickup)
			if handed_over
			else "",
			# One parcel that carries the whole order tells it alone: the order's own headline would repeat it. But
			# an order collected in store always has its own card: where to come, until when.
			parcel_tells=not self.is_pickup
			and len(view["packages"]) == 1
			and not (view["unfulfilled_items"] or view["hold_alert"])
			and badge["key"] not in ("cancelled", "returned"),
			# The card of a request says that its goods came back, and what became of them.
			return_tells=badge["key"] == "returned"
			and not (payment["cod_due_amount"] or payment["due_in_store"])
			and any(card["state"]["key"] in RETURN_ENDS for card in self.returns),
		)
