# //// Neoffice — added file (no upstream equivalent). A gift card on the shop's orders and in their books.
"""A cart's card on its order, spent once, and given back when the order is cancelled.

As at the till (pos_next.gift_card_vat), how the card was sold decides how it pays:
- sold with VAT, or offered: a discount on the order, which stays in `discount_amount`;
- sold without VAT: a payment. The order keeps its full price, and a journal entry books the card's part as an
  advance of the order (debit the account its sale credited, credit the customer), which the invoice takes.
"""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt, today

from commera import listed_addresses  # //// Neoffice
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_loyalty import emails, ledger, points
from commera.commera_loyalty.cart import ADDED, CARD, TAKEN
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session

JOURNAL = "custom_gift_card_journal"
ORIGIN = "pos_next_origin"  # POS Next's columns on Coupon Code: without them a card is always a discount
SALE_ACCOUNT = "pos_next_sale_account"
SOLD_WITHOUT_VAT = "Sold without VAT"
A_FEW_CENTS = 0.05  # what rounding leaves


def get_total(order) -> float:
	return flt(order.get("rounded_total") or order.get("grand_total"), 2)


def get_amount_paid_by_card(order) -> float:
	"""What the card paid as money. A discount card is in the order's price already."""
	if not order.get(CARD) or flt(order.get(ADDED)):
		return 0.0
	return flt(order.get(TAKEN), 2)


def get_card_accounts() -> list[str]:
	"""The accounts the cards sold without VAT sit on: an entry on one of them moves a card's value."""
	if not frappe.get_meta("Coupon Code").has_field(SALE_ACCOUNT):
		return []
	filters = {SALE_ACCOUNT: ["is", "set"]}
	return frappe.get_all("Coupon Code", filters=filters, pluck=SALE_ACCOUNT, distinct=True)


def get_paying_account(card_name: str, company: str) -> str | None:
	"""The account to debit when the card pays as money, None when it is a discount."""
	meta = frappe.get_meta("Coupon Code")
	if not card_name or not (meta.has_field(ORIGIN) and meta.has_field(SALE_ACCOUNT)):
		return None
	card = frappe.db.get_value("Coupon Code", card_name, [ORIGIN, SALE_ACCOUNT], as_dict=True)
	if not card or card.get(ORIGIN) != SOLD_WITHOUT_VAT or not card.get(SALE_ACCOUNT):
		return None
	account = frappe.db.get_value(
		"Account", card.get(SALE_ACCOUNT), ["company", "disabled", "is_group", "freeze_account"], as_dict=True
	)
	# Another company's books, a group, a closed or frozen account cannot take the entry: a discount then.
	if not account or account.company != company or account.disabled or account.is_group:
		return None
	return None if account.freeze_account == "Yes" else card.get(SALE_ACCOUNT)


def is_the_carts_order(order) -> bool:
	"""The first order of its cart, or its amendment: a desk duplicate must not take the card again."""
	if order.amended_from:
		return True
	quotation = next((row.prevdoc_docname for row in order.items if row.get("prevdoc_docname")), None)
	return bool(quotation) and (
		frappe.db.get_value("Quotation", quotation, "docstatus") == 1
		and not frappe.db.exists("Sales Order Item", {"prevdoc_docname": quotation})
	)


def prepare_order(order, method=None):
	"""Sales Order before_insert."""
	if not order.get(CARD) and not flt(order.get(ADDED)):
		return
	discount = max(flt(order.discount_amount) - flt(order.get(ADDED)), 0)
	if not is_the_carts_order(order):
		order.discount_amount = discount
		order.set(CARD, None)
		order.set(TAKEN, 0)
		order.set(ADDED, 0)
		return
	company_currency = frappe.get_cached_value("Company", order.company, "default_currency")
	if order.currency == company_currency and get_paying_account(order.get(CARD), order.company):
		order.discount_amount = discount
		order.set(ADDED, 0)


def get_card_shortfall(quotation) -> str | None:
	"""Why the cart's card can no longer pay what it priced: another order spent it since. The card stays
	locked until this cart is ordered."""
	amount = flt(quotation.get(TAKEN), 2)
	if not quotation.get(CARD) or amount <= 0:
		return None
	with latest_committed_reads():
		card = ledger.read_card(quotation.get(CARD), for_update=True)
	if not card:
		return _("The gift card of this cart no longer exists.")
	balance = flt(card.get(ledger.BALANCE), 2)
	if reason := ledger.refusal(card):
		return reason
	if balance >= amount:
		return None
	return _("The gift card of this cart no longer covers {0}: {1} is left on it.").format(
		ledger.money(amount), ledger.money(balance)
	)


def spend_card(order, method=None):
	"""Sales Order on_submit."""
	amount = flt(order.get(TAKEN), 2)
	if not flt(order.get(ADDED)):
		amount = min(amount, get_total(order))  # a journal entry cannot pay more than the order
	if not order.get(CARD) or amount <= 0:
		return
	# A gateway took the money for the rest already: the order stands, whatever the card still holds.
	from commera.commera_b2b.offline import OFFLINE_METHODS

	mode = order.get("custom_ecommerce_payment_mode")
	strict = not mode or mode in (COD_PAYMENT_MODE, *OFFLINE_METHODS)
	taken = ledger.spend(order.get(CARD), amount, order.name, strict=strict)
	if taken is None:
		return
	order.db_set(TAKEN, taken, update_modified=False)
	if taken > 0:
		left = flt(frappe.db.get_value("Coupon Code", order.get(CARD), ledger.BALANCE), 2)
		emails.queue_balance(order.get(CARD), order.name, taken, left)
	if not flt(order.get(ADDED)) and taken > 0:
		book_card(order, taken)


def book_card(order, amount: float):
	from erpnext.accounts.party import get_party_account

	account = get_paying_account(order.get(CARD), order.company)
	if not account:
		frappe.throw(_("The account of this gift card's sale cannot take its payment."))
	with system_user_session():
		cost_center = frappe.get_cached_value("Company", order.company, "cost_center")
		code = frappe.db.get_value("Coupon Code", order.get(CARD), "coupon_code")
		remark = _("Gift card {0} paid {1} of order {2}").format(
			ledger.masked(code), ledger.money(amount), order.name
		)
		journal = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"voucher_type": "Journal Entry",
				"company": order.company,
				"posting_date": today(),
				"user_remark": remark,
				"accounts": [
					{"account": account, "debit_in_account_currency": amount, "cost_center": cost_center},
					{
						"account": get_party_account("Customer", order.customer, order.company),
						"party_type": "Customer",
						"party": order.customer,
						"credit_in_account_currency": amount,
						"reference_type": "Sales Order",
						"reference_name": order.name,
						"is_advance": "Yes",
						"cost_center": cost_center,
					},
				],
			}
		)
		journal.flags.ignore_permissions = True
		journal.insert(ignore_permissions=True)
		journal.submit()
	order.db_set(JOURNAL, journal.name, update_modified=False)


def give_card_back(order, method=None):
	"""Sales Order on_cancel: the journal goes with the order, and the journal gives the card back."""
	if not order.get(CARD):
		return
	journal = order.get(JOURNAL)
	if journal and frappe.db.get_value("Journal Entry", journal, "docstatus") == 1:
		with system_user_session():
			entry = frappe.get_doc("Journal Entry", journal)
			entry.flags.ignore_permissions = True
			entry.cancel()
		return
	ledger.give_back(order.get(CARD), order.name, order.get(TAKEN))


def stay_closed(order, method=None):
	"""Sales Order before_change, which ERPNext's reopening runs alone. An order closed once paid back gave its card its
	money back, and a card pays an order once: reopened, it would leave at its discounted price for nothing."""
	if order.docstatus != 1 or order.status == "Closed" or not order.get(CARD):
		return
	if frappe.db.get_value("Sales Order", order.name, "status") != "Closed":
		return
	if ledger.was_noted(order.get(CARD), f"back {order.name}") or (
		flt(order.get(TAKEN)) and get_part_given_back(order) >= flt(order.get(TAKEN), 2)
	):
		frappe.throw(
			_("This order stays closed: its gift card got its money back. Make a new order instead.")
		)


def get_part_by_card(order) -> float:
	"""What a card paid of the order as money, by journal."""
	return flt(sum(amount for _order, _entry, amount, _details in get_card_receipts({order.name: order})), 2)


def get_part_given_back(order) -> float:
	"""What the order gave back to its card already, its credit notes' parts with it."""
	return flt(sum(row.amount for row in ledger.get_given_back(order.get(CARD), order.name)), 2)


def is_paid_by_a_discount_card(order) -> bool:
	"""A card that lowered the price still pays for the goods: the lines of the invoice never say it, and no payment does."""
	if not order.get(CARD) or flt(order.get(ADDED)) <= 0:
		return False
	given = ledger.get_given_back(order.get(CARD), order.name)
	if any(row.whole for row in given):
		return False
	return flt(order.get(TAKEN)) - sum(row.amount for row in given) > A_FEW_CENTS


def get_part_left_on_card(order) -> float:
	"""What the card still pays of the order, its part given back left out."""
	part = get_part_by_card(order)
	return max(flt(part - get_part_given_back(order), 2), 0.0) if part else 0.0


# //// Neoffice — an invoiced order keeps its invoice, which took the card's journal as an advance: the journal
# //// cannot be cancelled any more, so the card's part is booked back against the credit notes.
def give_card_back_against(order, notes: list):
	"""`notes` are the order's credit notes still owing money, each with its `open` amount."""
	card, journal = order.get(CARD), order.get(JOURNAL) if order.meta.has_field(JOURNAL) else None
	taken_by_invoice = {"reference_type": "Journal Entry", "reference_name": journal, "docstatus": 1}
	if not (card and journal and frappe.db.exists("Sales Invoice Advance", taken_by_invoice)):
		give_card_back(order)
		return
	if ledger.was_noted(card, f"back {order.name}"):
		return
	# Each credit note gave its part already (returns.py): this is what none of them could take.
	given = ledger.get_given_back(card, order.name, for_update=True)
	amount = flt(order.get(TAKEN)) - sum(row.amount for row in given)
	if flt(amount, 2) <= 0:
		return
	amount = flt(amount, 2)
	line = get_paid_line(journal)
	rows = [{"account": line.account, "credit_in_account_currency": amount}]
	left = amount
	for note in notes:
		share = min(left, flt(note.open, 2))
		if share <= 0:
			continue
		rows.append(
			{
				"account": frappe.db.get_value("Sales Invoice", note.name, "debit_to"),
				"party_type": "Customer",
				"party": order.customer,
				"debit_in_account_currency": share,
				"reference_type": "Sales Invoice",
				"reference_name": note.name,
			}
		)
		left = flt(left - share, 2)
	if left > 0:
		from erpnext.accounts.party import get_party_account

		rows.append(
			{
				"account": get_party_account("Customer", order.customer, order.company),
				"party_type": "Customer",
				"party": order.customer,
				"debit_in_account_currency": left,
			}
		)
	with system_user_session():
		entry = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"voucher_type": "Journal Entry",
				"company": order.company,
				"posting_date": today(),
				"user_remark": _("Gift card given back for order {0}").format(order.name),
				"accounts": [{**row, "cost_center": line.cost_center} for row in rows],
			}
		)
		entry.flags.ignore_permissions = True
		entry.check_credit_limit = leave_the_credit_limit
		entry.insert(ignore_permissions=True)
		entry.submit()
	ledger.give_back(card, order.name, order.get(TAKEN))


def leave_the_credit_limit():
	"""In place of ERPNext's check on the journal of a return: the buyer owes less with his credit note, even above his
	limit, and ERPNext would refuse what comes back to him."""


def get_paid_line(journal: str):
	"""The line of a card's journal its value came from: what goes back on the card goes back there."""
	filters = {"parent": journal, "debit_in_account_currency": [">", 0]}
	return frappe.db.get_value("Journal Entry Account", filters, ["account", "cost_center"], as_dict=True)


def give_back_for_journal(journal, method=None):
	"""Journal Entry on_cancel, however the journal was cancelled."""
	if not frappe.get_meta("Sales Order").has_field(JOURNAL):
		return
	for order in frappe.get_all("Sales Order", filters={JOURNAL: journal.name}, fields=["name", CARD, TAKEN]):
		ledger.give_back(order.get(CARD), order.name, order.get(TAKEN))


def count_total(invoice) -> float:
	"""What an invoice will ask once it is saved. Until then its discounts are off it (discounts/pricing.py), and a
	draft that bills less than before may hold a larger advance, on which ERPNext refuses to count."""
	from commera.discounts.pricing import apply_recorded_discounts  # it loads this module

	saved = frappe.get_doc(invoice.as_dict())
	saved.set("advances", [])
	saved.redeem_loyalty_points = 0
	saved.calculate_taxes_and_totals()
	apply_recorded_discounts(saved)
	return get_total(saved)


def take_card_advance(invoice, method=None):
	"""Sales Invoice before_validate: the card's journal is an advance of the order, so the invoice takes it.

	ERPNext does not do it by itself. The rows that name the order, or nothing, are what no other invoice took.
	"""
	if invoice.docstatus != 0 or invoice.get("is_return") or invoice.get("is_pos"):
		return
	if not frappe.get_meta("Sales Order").has_field(JOURNAL):
		return
	orders = {row.sales_order for row in invoice.items if row.get("sales_order")}
	filters = {"name": ["in", list(orders) or [""]], JOURNAL: ["is", "set"]}
	paid = frappe.get_all("Sales Order", filters=filters, fields=["name", JOURNAL], order_by="name")
	if not paid:
		return
	taken = {row.reference_row for row in invoice.get("advances") or [] if row.get("reference_row")}
	left = count_total(invoice)
	if cint(invoice.get("redeem_loyalty_points")):  # the points come off first (points_orders.py)
		left = flt(left - flt(invoice.get("loyalty_amount")), 2)
	for order in paid:
		journal = order.get(JOURNAL)
		if frappe.db.get_value("Journal Entry", journal, "docstatus") != 1:
			continue
		for row in (
			invoice.get("advances") or []
		):  # taken by an earlier save of this draft, which billed less or more
			if row.reference_name == journal:
				row.allocated_amount = max(min(flt(row.advance_amount), left), 0)
				left = flt(left - row.allocated_amount, 2)
		account_line = frappe.qb.DocType("Journal Entry Account")
		lines = (
			frappe.qb.from_(account_line)
			.select(account_line.name, account_line.credit_in_account_currency.as_("credit"))
			.where(account_line.parent == journal)
			.where(account_line.party_type == "Customer")
			.where(account_line.credit_in_account_currency > 0)
			.where(
				account_line.reference_type.isnull() | account_line.reference_type.isin(["", "Sales Order"])
			)
			.where(account_line.reference_name.isnull() | account_line.reference_name.isin(["", order.name]))
			.orderby(account_line.idx)
		).run(as_dict=True)
		for line in lines:
			allocated = min(flt(line.credit, 2), left)
			if line.name in taken or allocated <= 0:
				continue
			invoice.append(
				"advances",
				{
					"reference_type": "Journal Entry",
					"reference_name": journal,
					"reference_row": line.name,
					"advance_amount": flt(line.credit),
					"allocated_amount": allocated,
					"ref_exchange_rate": 1,
				},
			)
			taken.add(line.name)
			left = flt(left - allocated, 2)


def get_card_fields() -> list[str]:
	"""The order fields the card receipts are read from, so that a page of orders reads them with its header."""
	return [JOURNAL, TAKEN] if frappe.get_meta("Sales Order").has_field(JOURNAL) else []


def get_deduction_fields() -> list[str]:
	"""The order fields that name what the points and a card took off it (sdk/orders.py), beside its charges."""
	meta = frappe.get_meta("Sales Order")
	return [field for field in (CARD, ADDED, points.USED) if meta.has_field(field)]


def get_card_receipts(orders: dict) -> list[tuple]:
	"""What cards paid as money, for the orders' receipts: (order, entry, amount, entry details).

	`orders` maps a name to its row. A row read with get_card_fields() costs no query of its own, and the
	journals are read together."""
	if not get_card_fields():
		return []
	missing = object()
	if any(row.get(JOURNAL, missing) is missing for row in orders.values()):
		rows = frappe.get_all(
			"Sales Order",
			filters={"name": ["in", list(orders)], JOURNAL: ["is", "set"]},
			fields=["name", JOURNAL, TAKEN],
		)
		orders = {cstr(row.name): row for row in rows}
	paid = {name: row for name, row in orders.items() if row.get(JOURNAL)}
	if not paid:
		return []
	entries = frappe.get_all(
		"Journal Entry",
		filters={"name": ["in", [row.get(JOURNAL) for row in paid.values()]], "docstatus": 1},
		fields=["name", "creation", "posting_date"],
	)
	entries = {entry.name: entry for entry in entries}
	receipts = []
	for name, row in paid.items():
		if entry := entries.get(row.get(JOURNAL)):
			details = frappe._dict(
				creation=entry.creation,
				posting_date=entry.posting_date,
				mode_of_payment="Gift Card",
				reference_no="",
				booked_by_journal=1,  # a Journal Entry, not a Payment Entry: nothing of it to lock for a refund
			)
			receipts.append((name, entry.name, flt(row.get(TAKEN), 2), details))
	return receipts


def read_given_back(orders: list) -> dict[str, frappe._dict]:
	"""What went back on the card of each order it paid as money, invoiced since: its own journal stays, so nothing
	else says it. The card is told by its address: a till's card has its whole code in its name."""
	if not orders or not frappe.get_meta("Sales Order").has_field(JOURNAL):
		return {}
	filters = {"name": ["in", orders], CARD: ["is", "set"]}
	given_back = {}
	for order in frappe.get_all("Sales Order", filters=filters, fields=["name", CARD, TAKEN]):
		rows = ledger.get_given_back(order.get(CARD), order.name)
		if rows:
			whole = any(row.whole for row in rows)
			given_back[cstr(order.name)] = frappe._dict(
				ref=ledger.get_ref(order.get(CARD)),
				amount=flt(order.get(TAKEN) if whole else sum(row.amount for row in rows), 2),
				date=max(row.date for row in rows),
				at=max(row.at for row in rows),
			)
	return given_back


def adopt_old_shop_cards():
	"""after_migrate: the old shop gone, an order its gift card paid keeps the card on Commera's fields."""
	columns = ("gift_card_paid_with", "gift_card_paid_amount", "gift_card_journal", CARD)
	if listed_addresses.is_webshop_installed():
		return
	if not all(frappe.db.has_column("Sales Order", column) for column in columns):
		return
	order = frappe.qb.DocType("Sales Order")
	(
		frappe.qb.update(order)
		.set(order[CARD], order.gift_card_paid_with)
		.set(order[TAKEN], order.gift_card_paid_amount)
		.set(order[JOURNAL], order.gift_card_journal)
		.where(order.docstatus < 2)
		.where(order.gift_card_paid_amount > 0)
		.where(order.gift_card_paid_with != "")
		.where(order[CARD].isnull() | (order[CARD] == ""))
	).run()
