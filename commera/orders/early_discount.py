# //// Neoffice — added file (no upstream equivalent)
"""Terms such as « 2 % at 10 days, net 30 »: the bank gets what the merchant writes down, and the amount less the discount,
written down in time, settles the order. ERPNext counts the discount and books it, the part of its tax too."""

from collections import defaultdict
from functools import wraps

import frappe
from erpnext.accounts.doctype.payment_entry import payment_entry as erpnext_payments
from frappe import _
from frappe.query_builder.functions import Coalesce, Sum
from frappe.utils import cstr, flt, formatdate, getdate

# ERPNext takes the discount off a receipt dated up to its last day, whatever arrived: on this day none runs any more.
AFTER_ANY_DISCOUNT = "9999-12-31"
PAPERS = ("Sales Invoice", "Sales Order")
CENT = 0.05


def get_payment_entry(dt: str, dn: str, *, with_discount: bool = False, **kwargs):
	"""ERPNext's, for money that arrived. `with_discount`: it settles the invoice though it is less, see get_worth."""
	day = getdate() if with_discount else AFTER_ANY_DISCOUNT
	entry = erpnext_payments.get_payment_entry(dt, dn, reference_date=day, **kwargs)
	entry.reference_date = getdate()
	return entry


def get_worth(order, amount: float, due: float) -> float:
	"""What `amount` pays of the order: all that is due when the buyer took their discount in time, else itself."""
	offer, amount = read_offer(order, due), flt(amount, order.precision("grand_total"))
	if not offer or amount != offer["amount"]:
		return amount
	if offer["refused"]:
		frappe.throw(offer["refused"])
	return due


def get_refusal(company: str) -> str | None:
	"""Why a discount cannot be booked: ERPNext has no account to put it on."""
	if frappe.get_cached_value("Company", company, "default_discount_account"):
		return None
	label = frappe.get_meta("Company").get_translated_label("default_discount_account")
	message = _(
		"This amount takes the discount off, and the company {0} has no « {1} » to book it: set it first."
	)
	return message.format(company, label)


def read_offer(order, due: float) -> dict | None:
	"""The amount that settles the order today, the discount it takes off, its last day, and why it cannot be booked if so.
	None when no discount runs."""
	papers = find_papers(order, due) if due > 0 else []
	if not papers:
		return None
	discount = sum(count_discount(paper) for paper in papers)
	amount = flt(due - discount, papers[0].precision("grand_total"))
	if discount <= 0 or amount <= 0:
		return None
	terms = [term for paper in papers for term in paper.payment_schedule if is_running(term)]
	# The first part drew an invoice, whose days start again: an awaited transfer keeps those of its order (find_papers).
	own_days = read_running_days("Sales Order", [order.name]) if is_awaited_transfer(order) else []
	rates = {term.discount_type == "Percentage" and flt(term.discount) for term in terms}
	return {
		"amount": amount,
		"discount": flt(discount, papers[0].precision("grand_total")),
		"percent": (rates.pop() or None) if len(rates) == 1 else None,
		"until": min(getdate(day) for day in [*own_days, *(term.discount_date for term in terms)]),
		"refused": get_refusal(order.company),
	}


def tell_buyer(order, money=None, day=None) -> dict | None:
	"""The discount that runs, for a buyer who pays from their bank; `money` and `day` write its amount and its last day,
	as the pages do unless given. None when the merchant could not book it: what the buyer sends would not settle the order."""
	from commera.commera_b2b.offline import ACCOUNT, TRANSFER, count_still_owed
	from commera.localization.formatter import Formatter

	by_bank = order.get("custom_ecommerce_payment_mode") in (ACCOUNT, TRANSFER)
	is_open = by_bank and order.docstatus == 1 and order.status != "Closed"
	offer = read_offer(order, count_still_owed(order)) if is_open else None
	if not offer or offer["refused"]:
		return None
	pages = Formatter.current()
	label = _("With the discount", context="Early payment")
	if rate := offer["percent"]:
		label = _("With the discount of {0}%", context="Early payment").format(f"{rate:g}")
	amount = (money or pages.money_text)(offer["amount"], order.currency)
	last_day = day(offer["until"]) if day else pages.date(offer["until"], "long")
	until = _("until {0}", context="Early payment").format(last_day)
	# An invoice can be paid online too, where a card pays all of it.
	return {"label": label, "amount": amount, "until": f"{_('By bank transfer')}, {until}"}


def list_early_payment(order) -> list[dict]:
	"""The same for the facts of the order's e-mail and of its print (commera/emails/notifications.py), as these write them."""
	from commera.localization.formatter import email_money

	early = tell_buyer(order, email_money, formatdate)
	return [{"label": early["label"], "title": early["amount"], "detail": early["until"]}] if early else []


def is_awaited_transfer(order) -> bool:
	from commera.commera_b2b.offline import TRANSFER

	return order.get("custom_ecommerce_payment_mode") == TRANSFER


def is_running(term) -> bool:
	return bool(flt(term.discount) and term.discount_date and getdate(term.discount_date) >= getdate())


def find_papers(order, due: float) -> list:
	"""What carries the terms of all that is due: the open invoices, or the order while nothing is billed.

	ERPNext takes the discount of the whole price off, once for each term. So nothing is offered on terms in several parts,
	once goods came back, on an order billed in part or together with another one, or in another currency than the company's:
	what is written down is then booked as it is, and an accountant gives the discount in the ERP."""
	from commera.commera_loyalty.points import get_points_rows
	from commera.orders.neo_payments import read_credited_off

	billed = {"sales_order": order.name, "docstatus": 1}
	names = frappe.get_all("Sales Invoice Item", billed, pluck="parent", distinct=True)
	doctype = "Sales Invoice" if names else "Sales Order"
	# The invoice drawn as a first part is written down starts its days again: a transfer is awaited since the order.
	if names and is_awaited_transfer(order) and not read_running_days("Sales Order", [order.name]):
		return []
	if names:
		still_open = {"name": ["in", names], "is_return": 0, "outstanding_amount": [">", 0]}
		names = frappe.get_all("Sales Invoice", still_open, pluck="name")
	if not read_running_days(doctype, names or [order.name]):
		return []
	papers = [frappe.get_doc(doctype, name) for name in names or [order.name]]
	if any(len(paper.payment_schedule) != 1 or paper.currency != paper.company_currency for paper in papers):
		return []
	if doctype == "Sales Order":
		# The invoice drops the line of the loyalty points: ERPNext counts the discount on the price before them.
		papers[0].base_grand_total += sum(-flt(row.base_tax_amount) for row in get_points_rows(papers[0]))
		return papers if is_same_as_template(papers[0]) else []
	shared = any(line.sales_order != order.name for paper in papers for line in paper.items)
	owed = sum(flt(paper.outstanding_amount) for paper in papers)
	return [] if shared or abs(owed - due) > 0.001 or read_credited_off([order.name]) else papers


def read_running_days(doctype: str, names: list[str]) -> list:
	"""The last day of each of their discounts that still runs."""
	running = {"parenttype": doctype, "parent": ["in", names]}
	running |= {"discount": [">", 0], "discount_date": [">=", getdate()]}
	return frappe.get_all("Payment Schedule", running, pluck="discount_date")


def is_same_as_template(order) -> bool:
	"""The invoice is drawn as the money is written down, on the terms of the order: see offline.take_order_terms."""
	term = order.payment_schedule[0]
	template = {"parent": order.payment_terms_template, "discount": term.discount}
	return bool(
		order.payment_terms_template
		and frappe.db.exists(
			"Payment Terms Template Detail", {**template, "discount_type": term.discount_type}
		)
	)


def get_templates_with_discount(names: list[str]) -> set[str]:
	"""Of these templates of terms, those that give a discount for an early payment."""
	if not names:
		return set()
	terms = {"parenttype": "Payment Terms Template", "parent": ["in", names], "discount": [">", 0]}
	return set(frappe.get_all("Payment Terms Template Detail", terms, pluck="parent"))


def count_discount(paper) -> float:
	"""As ERPNext counts it. It says so on screen too, which is not for who reads a page."""
	said = len(frappe.local.message_log)
	counted = erpnext_payments.apply_early_payment_discount(0, 0, paper, paper.company_currency, getdate())
	del frappe.local.message_log[said:]
	return flt(counted[2], paper.precision("grand_total"))


def keep_whole(entry, rate: float = 1) -> None:
	"""Put back what ERPNext took off a receipt by itself: nobody said that the buyer took their discount. `rate`: the
	paper's, by which ERPNext turned it into the money of a bank that holds another one than the buyer's account."""
	if any(not row.is_exchange_gain_loss for row in entry.deductions):
		whole = sum(flt(row.allocated_amount) for row in entry.references)
		taken = whole - flt(entry.paid_amount)
		if entry.paid_from_account_currency != entry.paid_to_account_currency:
			taken *= flt(rate) or 1
		entry.paid_amount = flt(whole, entry.precision("paid_amount"))
		entry.received_amount = flt(entry.received_amount + taken, entry.precision("received_amount"))
		entry.set("deductions", [row for row in entry.deductions if row.is_exchange_gain_loss])


def book_discount(entry, amount: float | None, worth: float) -> None:
	"""The bank gets `amount` for what is `worth` more, to the cent: ERPNext rounds each part of the discount apart."""
	if amount is None or amount >= worth:
		return
	given = sum(flt(row.amount) for row in entry.deductions)
	cents = sum(flt(row.allocated_amount) for row in entry.references) - given - amount
	if not entry.deductions or abs(cents) > 0.05:
		frappe.throw(_("The balance changed. Refresh the order and check its payments."))
	entry.deductions[0].amount = flt(entry.deductions[0].amount + cents, entry.precision("paid_amount"))
	entry.paid_amount = amount
	if entry.paid_from_account_currency == entry.paid_to_account_currency:
		entry.received_amount = amount


# -- what was received, read again -----------------------------------------------------------------------


def less_discounts(read):
	"""Of each receipt of read_orders_payments_batch, what came in: ERPNext sets it and its discount against the invoice."""

	@wraps(read)
	def read_less(*args, **kwargs):
		batches = read(*args, **kwargs)
		parts = share_by_order(
			read_given([row["id"] for batch in batches.values() for row in batch.payments])
		)
		for order, batch in batches.items() if parts else ():
			for row in batch.payments:
				if lost := parts.get((row["id"], order)):
					row["discount"] = flt(lost / batch.conversion_rate, batch.precision)
					row["amount"] = flt(row["amount"] - row["discount"], batch.precision)
					row["base_amount"] -= lost
			batch.received = flt(sum(row["amount"] for row in batch.payments), batch.precision)
			batch.base_received = sum(row["base_amount"] for row in batch.payments)
		return batches

	return read_less


def describe_payments(order, due: float, payments: list[dict], batch) -> dict:
	"""What the merchant's page of an order says of its payments, and the discount that still runs on what is due."""
	from commera.orders.payments import can_record_payment

	offer = read_offer(order, due) if can_record_payment(order.name) else None
	return {"payments": say_discounts(payments, batch), "early_discount": offer}


def say_discounts(payments: list[dict], batch) -> list[dict]:
	"""Each payment, followed by the discount it took off: together they make the total of the order."""
	discounts = {row["id"]: row["discount"] for row in batch.payments if row.get("discount")} if batch else {}
	told = []
	for payment in payments:
		told.append(payment)
		if amount := discounts.get(payment["id"]):
			line = {"id": f"{payment['id']}-discount", "method": _("Early payment discount"), "reference": ""}
			told.append({**payment, **line, "amount": amount})
	return told


def read_given(names: list[str]) -> dict[str, frappe._dict]:
	"""{receipt: the discount it took off, its lines, and the part of each invoice or order}, in the company's currency.

	ERPNext marks no line of a receipt as a discount. It is one when the account says so, or when the lines come to what the
	terms promised that day: the company may have changed its account since. What an accountant took off for the bank's fees
	is no discount: the buyer did pay it."""
	lines = {"parent": ["in", names], "amount": ["!=", 0], "is_exchange_gain_loss": 0}
	fields = ["parent", "account", "cost_center", "amount"]
	taken = defaultdict(list)
	for row in (
		frappe.get_all("Payment Entry Deduction", lines, fields, order_by="parent, idx") if names else ()
	):
		taken[row.parent].append(row)
	given = {}
	for name, papers in read_papers(list(taken)).items():
		# What the receipt holds beside its papers stays its order's: `rest`.
		rows, named = taken[name], [paper for paper in papers if not paper.is_rest]
		rest = [paper for paper in papers if paper.is_rest]
		promised = sum(paper.promised for paper in named)
		told = [promised, *(paper.promised for paper in rest)]
		booked = sum(flt(row.amount) for row in rows)
		# ERPNext rounds each line apart.
		if not any(amount and abs(booked - amount) <= 0.01 * len(rows) for amount in told):
			accounts = ["default_discount_account", "round_off_account"]
			discounts, rounding = frappe.get_cached_value("Company", papers[0].company, accounts)
			if not any(row.account == discounts for row in rows):
				continue
			ours = {discounts, rounding}.union(*(paper.taxes for paper in papers))
			rows = [row for row in rows if row.account in ours]
		discount, weight = sum(flt(row.amount) for row in rows), "promised" if promised else "paid"
		shared = named if promised else papers
		total = sum(paper[weight] for paper in shared)
		# An invoice cancelled since is off the receipt, which keeps the whole discount: each other one has its own part.
		theirs = min(discount, promised) if promised and papers[0].loose else discount
		parts = {(paper.doctype, paper.paper): theirs * paper[weight] / total for paper in shared if total}
		if rest and promised:
			key = (rest[0].doctype, rest[0].paper)
			parts[key] = parts.get(key, 0) + discount - theirs
		given[name] = frappe._dict(discount=discount, lines=rows, papers=parts)
	return given


def read_papers(receipts: list[str]) -> dict[str, list]:
	"""{receipt: the invoices and orders it pays}: how much of each, the discount its terms promised on the day the money
	came, and the accounts of its taxes, on which ERPNext may book a part of the discount."""
	from commera.commera_b2b.customizations import SALES_ORDER_FIELD

	if not receipts:
		return {}
	entry, reference = frappe.qb.DocType("Payment Entry"), frappe.qb.DocType("Payment Entry Reference")
	day = Coalesce(entry.reference_date, entry.posting_date).as_("day")
	fields = [entry.name.as_("receipt"), entry.company, day, entry.unallocated_amount.as_("loose")]
	rows = (
		frappe.qb.from_(reference)
		.join(entry)
		.on(entry.name == reference.parent)
		.select(*fields, reference.reference_doctype.as_("doctype"), reference.reference_name.as_("paper"))
		.select(Sum(reference.allocated_amount * entry.source_exchange_rate).as_("paid"))
		.where(entry.name.isin(receipts) & reference.reference_doctype.isin(PAPERS))
		.groupby(*fields[:2], entry.reference_date, entry.posting_date, entry.unallocated_amount)
		.groupby(reference.reference_doctype, reference.reference_name)
	).run(as_dict=True)
	# ERPNext takes the order off the receipt when it is cancelled: the money is still that order's.
	alone = {"name": ["in", receipts], "unallocated_amount": [">", 0], SALES_ORDER_FIELD: ["is", "set"]}
	fields = ["name as receipt", "company", "reference_date", "posting_date", f"{SALES_ORDER_FIELD} as paper"]
	for row in frappe.get_all("Payment Entry", alone, [*fields, "unallocated_amount as paid"]):
		day = row.reference_date or row.posting_date
		rows.append(row.update(doctype="Sales Order", day=day, loose=row.paid, is_rest=1))

	named = {"parenttype": ["in", PAPERS], "parent": ["in", list({row.paper for row in rows})]}
	fields = ["parent", "discount_type", "discount", "discount_date"]
	terms, taxes, prices = defaultdict(list), defaultdict(set), {}
	for term in frappe.get_all("Payment Schedule", {**named, "discount": [">", 0]}, fields):
		terms[term.parent].append(term)
	for doctype in PAPERS if terms else ():
		price = frappe.get_all(doctype, {"name": ["in", list(terms)]}, ["name", "base_grand_total"])
		prices.update((row.name, flt(row.base_grand_total)) for row in price)
	for tax in frappe.get_all("Sales Taxes and Charges", named, ["parent", "account_head"]):
		taxes[tax.parent].add(tax.account_head)
	papers = defaultdict(list)
	for row in rows:
		promised = count_promised(terms[row.paper], prices.get(row.paper, 0), getdate(row.day))
		row.update(promised=promised, taxes=taxes[row.paper])
		papers[row.receipt].append(row)
	return papers


def count_promised(terms: list, price: float, day) -> float:
	"""As ERPNext: each term takes its percentage of the whole price, whatever was paid before."""
	return sum(
		price * flt(term.discount) / 100 if term.discount_type == "Percentage" else flt(term.discount)
		for term in terms
		if term.discount_date and getdate(term.discount_date) >= day
	)


def share_by_order(given: dict) -> dict[tuple[str, str], float]:
	"""{(receipt, order): its part of the discount}: an invoice of several orders shares it by its lines, as
	read_orders_payments_batch shares the payment."""
	invoices = {name for row in given.values() for doctype, name in row.papers if doctype == "Sales Invoice"}
	worth = defaultdict(lambda: defaultdict(float))
	fields = ["parent", "sales_order", "base_net_amount"]
	for line in (
		frappe.get_all("Sales Invoice Item", {"parent": ["in", list(invoices)]}, fields) if invoices else ()
	):
		worth[line.parent][cstr(line.sales_order)] += abs(flt(line.base_net_amount))
	parts = defaultdict(float)
	for receipt, row in given.items():
		for (doctype, name), amount in row.papers.items():
			orders = {name: 1} if doctype == "Sales Order" else worth[name]
			for order, share in orders.items():
				parts[receipt, order] += amount * share / (sum(orders.values()) or 1)
	return dict(parts)


def read_taken(papers: list[str]) -> dict[str, float]:
	"""{invoice or order: the discounts its receipts took off}, in its own currency."""
	from commera.commera_b2b.customizations import SALES_ORDER_FIELD

	if not papers:
		return {}
	entry, reference = frappe.qb.DocType("Payment Entry"), frappe.qb.DocType("Payment Entry Reference")
	deduction = frappe.qb.DocType("Payment Entry Deduction")
	receipts = (
		frappe.qb.from_(reference)
		.join(entry)
		.on(entry.name == reference.parent)
		.join(deduction)
		.on(deduction.parent == entry.name)
		.select(entry.name)
		.distinct()
		.where((entry.docstatus == 1) & (entry.payment_type == "Receive"))
		.where(reference.reference_doctype.isin(PAPERS) & reference.reference_name.isin(papers))
	).run(pluck=True)
	# One whose only invoice was cancelled names its order no more than in that field.
	alone = {"docstatus": 1, "payment_type": "Receive", "unallocated_amount": [">", 0]}
	receipts += frappe.get_all("Payment Entry", {**alone, SALES_ORDER_FIELD: ["in", papers]}, pluck="name")
	taken = defaultdict(float)
	for receipt in read_given(list(set(receipts))).values():
		for paper, amount in receipt.papers.items():
			taken[paper] += amount
	told = {}
	for doctype in PAPERS if taken else ():
		names = [name for kind, name in taken if kind == doctype and name in papers]
		for row in (
			frappe.get_all(doctype, {"name": ["in", names]}, ["name", "conversion_rate"]) if names else ()
		):
			told[row.name] = taken[doctype, row.name] / (flt(row.conversion_rate) or 1)
	return told


def read_order_discount(order_name: str) -> float:
	"""The discounts the receipts of an order took off, in its currency."""
	from commera.orders.payments import read_orders_payments_batch

	batch = read_orders_payments_batch([order_name]).get(cstr(order_name))
	return sum(flt(row.get("discount")) for row in batch.payments) if batch else 0.0


# -- what is given back ----------------------------------------------------------------------------------


def undo(entry, order_name: str, left_open: float) -> float:
	"""The refund that gives the last of the money back also undoes the discount: `left_open`, what the order's credit notes
	still owe beyond that money, was never paid. The lines go on `entry`; what they settle of the notes comes back."""
	from commera.orders.payments import read_orders_payments_batch

	received = read_orders_payments_batch([order_name]).get(cstr(order_name))
	given = read_given([row["id"] for row in received.payments]) if received else {}
	parts, lines = share_by_order(given), []
	for name, receipt in given.items():
		share = parts.get((name, cstr(order_name)), 0) / receipt.discount
		lines += [{**line, "amount": flt(line.amount * share, 2)} for line in receipt.lines if share]
	undone = sum(line["amount"] for line in lines)
	if not lines or abs(undone - left_open) > CENT:
		return 0.0
	for line in lines:
		row = {"account": line["account"], "cost_center": line["cost_center"], "amount": -line["amount"]}
		entry.append("deductions", row)
	entry.deductions[0].amount += undone - left_open
	return left_open


def count_sent(entry, allocated: float) -> float:
	"""Of the part `allocated` of what a refund settles, what left the bank: the rest undid a discount nobody had paid."""
	settled, sent = abs(flt(entry.total_allocated_amount)), flt(entry.received_amount)
	return flt(abs(flt(allocated)) * sent / settled, 2) if sent < settled else abs(flt(allocated))


def build_undone_term(refund):
	"""What a refund settles beyond the money it sent, as a subquery: the list of customers counts a receipt with its discount.
	The fee a bank kept is taken off all of them; the discount only off one that names its order, as refund_allocation counts
	the others by what they settle."""
	from commera.orders.payments import REFUND_ORDER_REMARK_PREFIX

	line = frappe.qb.DocType("Payment Entry Deduction").as_("undone_discount")
	undone = frappe.qb.from_(line).select(-Sum(line.amount)).where(line.parent == refund.name)
	named = refund.remarks.like(f"{REFUND_ORDER_REMARK_PREFIX}%")
	return Coalesce(undone.where((named | (line.amount > 0)) & (line.is_exchange_gain_loss == 0)), 0)
