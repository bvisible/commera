# //// Neoffice — added file (no upstream equivalent).
"""Money taken or given back at the counter: one payment, on the order, naming the open till session whose closing
counts it (`pos_next.counter_payments`). No till, or no POS Next: it is on the order alone, and the window says so."""

import frappe
from frappe import _
from frappe.utils import cstr

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.platform.db import latest_committed_reads

CASH, CARD, TWINT = METHODS = ("cash", "card", "twint")
SESSION_FIELD = "posa_pos_opening_shift"
# The second line of the payment's remarks, with or without a till: the buyer reads « Paid in store » by it.
COUNTER_REMARK = "Taken at the counter"


def is_here() -> bool:
	return "pos_next" in frappe.get_installed_apps()


def get_method_label(method: str) -> str:
	return {CASH: _("Cash"), CARD: _("Card"), TWINT: "TWINT"}[method]


def read_answer(
	method: str, mode_of_payment: str | None, session: str | None, shown: str | list | None
) -> dict:
	"""What the merchant's window sends back, as `book_order_payment` takes it."""
	return {
		"method": method.strip().lower(),
		"mode_of_payment": mode_of_payment or None,
		"session": session or None,
		"seen": list(frappe.parse_json(shown or [])),
	}


def read_tills(company: str, currency: str) -> dict:
	"""What the window needs before any money changes hands: the open sessions this person may use, his own first, how many others are open,
	and by which modes of payment each one takes cash, a card or TWINT. `modes`: the same without a till."""
	offered = _open_sessions(company, currency)
	return {
		"sessions": [{**session, "modes": by_method(session["modes"])} for session in offered["sessions"]],
		"others": offered["others"],
		"modes": by_method(get_company_modes(company)),
	}


def by_method(modes: list[dict]) -> dict[str, list[str]]:
	found = {method: [] for method in METHODS}
	for mode in modes:
		if mode["is_cash"]:
			found[CASH].append(mode["name"])
		elif mode["type"] == "Bank":
			# TWINT is a brand, written so by whoever names the mode of payment.
			found[TWINT if "twint" in mode["name"].lower() else CARD].append(mode["name"])
	return found


def get_company_modes(company: str) -> list[dict]:
	"""The company's modes of payment with an account for it, those its tills take when it has any. Never one of the checkout's: an online
	provider is not paid at the counter."""
	accounts = frappe.get_all(
		"Mode of Payment Account",
		filters={"company": company, "default_account": ["is", "set"]},
		pluck="parent",
	)
	checkout = {name.lower() for name in frappe.get_all("Payment Gateway Profile", pluck="name")}
	checkout.add(COD_PAYMENT_MODE.lower())
	at_tills = _modes_of_the_tills(company)
	rows = frappe.get_all(
		"Mode of Payment",
		filters={"name": ["in", accounts or [""]], "enabled": 1, "type": ["in", ["Cash", "Bank"]]},
		fields=["name", "type"],
		order_by="name",
	)
	return [
		{"name": row.name, "type": row.type, "is_cash": row.type == "Cash"}
		for row in rows
		if (row.name in at_tills if at_tills else row.name.lower() not in checkout)
	]


def get_mode(method: str, mode_of_payment: str | None, company: str) -> str | None:
	"""The mode of payment the money is booked by. None: the company has none of that kind, and its default account takes it."""
	if method not in METHODS:
		frappe.throw(_("Choose cash, card or TWINT."))
	if mode_of_payment:
		# Without an account of its own the entry would go to the company's default one, by no mode at all.
		account = {"parent": mode_of_payment, "company": company, "default_account": ["is", "set"]}
		if not (
			frappe.db.exists("Mode of Payment", {"name": mode_of_payment, "enabled": 1})
			and frappe.db.exists("Mode of Payment Account", account)
		):
			frappe.throw(
				_("The mode of payment {0} is off, or has no account for {1}.").format(
					mode_of_payment, company
				)
			)
		return mode_of_payment
	modes = by_method(get_company_modes(company))[method]
	if len(modes) > 1:
		frappe.throw(_("Choose which mode of payment this money was paid by."))
	return modes[0] if modes else None


def guess_mode(method: str, company: str) -> str | None:
	"""The same for money no window asks a mode for: the only one of its kind. With several, none is guessed: a card is not a cheque."""
	modes = by_method(get_company_modes(company)).get(method, [])
	return modes[0] if len(modes) == 1 else None


def count_in(order, mode_of_payment: str | None, session: str | None, seen: list | None) -> dict:
	"""What to write on the payment so that a till counts it, asked in the name of whoever takes the money, in the payment's transaction.
	Nothing when no till is chosen: refused only when a till that takes this money opened after the window did (`seen`)."""
	if not is_here():
		return {}
	if session:
		from pos_next import counter_payments

		# It locks the session, which a sale at that till may have written since this request began.
		with latest_committed_reads():
			return counter_payments.take_session(
				session, order.company, mode_of_payment or "", order.currency
			)
	for offered in _sessions_taking(order, mode_of_payment):
		if offered["name"] not in (seen or []):
			frappe.throw(
				_("The till {0} is open: choose whether this money goes in it.").format(offered["till"]),
				title=_("Choose the Till"),
			)
	return {}


def was_taken_at_the_counter(entry) -> bool:
	return COUNTER_REMARK in cstr(entry.get("remarks")).splitlines()


def give_back(
	order, capture, mode_of_payment: str, session: str | None = None, seen: list | None = None
) -> dict:
	"""The same for money given back at the counter: it leaves the open drawer, never a day already closed. A caller with no window
	(`seen` is None) gets the session `pick_session` finds; when it finds none of several, it is sent to the page that lets him choose."""
	if not (is_here() and is_counter_money(order, capture, mode_of_payment)):
		return {}
	if session or seen is not None:
		return count_in(order, mode_of_payment, session, seen)
	offered = _sessions_taking(order, mode_of_payment)
	picked = pick_session(capture, offered)
	if offered and not picked:
		# The order's page gives money back by the mode it came in, and by no other: only then can it be sent there.
		if capture.get("mode_of_payment") != mode_of_payment:
			frappe.msgprint(
				_("{0} tills are open under other accounts: this amount will not be in their day.").format(
					len(offered)
				),
				indicator="orange",
				alert=True,
			)
			return {}
		frappe.throw(
			_(
				"{0} tills are open: give this money back from the order's page, where you choose the till."
			).format(len(offered)),
			title=_("Choose the Till"),
		)
	return count_in(order, mode_of_payment, picked, [])


def pick_session(capture, offered: list[dict]) -> str | None:
	"""The session the money came into while it is open, else the only one open, else this person's own."""
	names = [session["name"] for session in offered]
	if capture.get(SESSION_FIELD) in names:
		return capture.get(SESSION_FIELD)
	if len(names) != 1:
		names = [session["name"] for session in offered if session["is_mine"]]
	return names[0] if len(names) == 1 else None


def read_choice(till_session: str | None, tills_shown: str | list | None) -> dict | None:
	"""What the refund's window answers. A caller that showed no till leaves the choice to the server."""
	if till_session or tills_shown is not None:
		return {"session": till_session, "seen": frappe.parse_json(tills_shown or [])}
	return None


def offer_give_back(order_id: str, receipt: str) -> dict | None:
	"""What the refund's window says of the tills: those that can give this money back, and the one it leaves unless the merchant says otherwise.
	With none, why: `others` are open under other accounts, or his own does not take this mode (`lacking`). None when no till is concerned."""
	order = frappe.db.get_value(
		"Sales Order", order_id, ["company", "currency", "custom_is_store_pickup"], as_dict=True
	)
	capture = frappe.get_doc("Payment Entry", receipt)
	if not (is_here() and is_counter_money(order, capture)):
		return None
	opened = _open_sessions(order.company, order.currency)
	sessions = _taking(opened["sessions"], capture.mode_of_payment)
	return {
		"sessions": sessions,
		"session": pick_session(capture, sessions),
		"others": opened["others"],
		"lacking": opened["sessions"][0]["till"] if opened["sessions"] and not sessions else None,
	}


def is_counter_money(order, capture, mode_of_payment: str | None = None) -> bool:
	"""Whether the money given back comes out of a drawer: a till counted it, or the order is collected in store and its money came in, or
	goes back (`mode_of_payment`), in cash. A transfer sent back by a transfer never came through the counter."""
	if capture.get(SESSION_FIELD):
		return True
	modes = [name for name in (capture.get("mode_of_payment"), mode_of_payment) if name]
	return bool(
		order.get("custom_is_store_pickup")
		and modes
		and frappe.db.exists("Mode of Payment", {"name": ["in", modes], "type": "Cash"})
	)


def _open_sessions(company: str, currency: str) -> dict:
	if not is_here():
		return {"sessions": [], "others": 0}
	from pos_next import counter_payments

	return counter_payments.open_sessions(company, currency)


def _sessions_taking(order, mode_of_payment: str | None) -> list[dict]:
	return _taking(_open_sessions(order.company, order.currency)["sessions"], mode_of_payment)


def _taking(sessions: list[dict], mode_of_payment: str | None) -> list[dict]:
	return [
		session for session in sessions if any(mode["name"] == mode_of_payment for mode in session["modes"])
	]


def _modes_of_the_tills(company: str) -> set[str]:
	if not is_here():
		return set()
	tills = frappe.get_all("POS Profile", filters={"company": company, "disabled": 0}, pluck="name")
	return set(
		frappe.get_all(
			"POS Payment Method",
			filters={"parent": ["in", tills or [""]], "parenttype": "POS Profile"},
			pluck="mode_of_payment",
		)
	)
