# //// Neoffice — added file (no upstream equivalent)
"""How an order says it is paid and handed over, on the buyer's pages."""

from frappe import _
from frappe.utils.data import flt, getdate

from commera.commera_b2b.offline import ACCOUNT, PICKUP, TRANSFER
from commera.commera_loyalty.sales import get_card_items
from commera.localization.formatter import Formatter
from commera.orders.neo_payments import read_credited_off
from commera.orders.payments import describe_payment_state
from commera.shop_themes import orders_view as upstream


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
