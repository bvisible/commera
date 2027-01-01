# //// Neoffice — added file (no upstream equivalent)
"""An item comes back and another leaves in its place. The new one has an order of its own, worth what the first gives back:
its invoice and the credit note of the return are set one against the other. Nobody pays, nobody is paid back."""

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce
from frappe.utils import cint, cstr, flt, round_based_on_smallest_currency_fraction

from commera.catalog.pricing import get_buyable_rates
from commera.catalog.product_page import get_option_label, get_option_names
from commera.catalog.stock import get_available_stocks, get_quantity_available
from commera.checkout.item_price_guard import skip_auto_item_price
from commera.checkout.paid_checkout import keep_accepted_addresses
from commera.checkout.placement import set_delivery_date
from commera.commera_b2b.offline import GIFT_CARD, LOYALTY
from commera.commera_loyalty.orders import leave_the_credit_limit
from commera.commera_loyalty.points import USED
from commera.localization import url
from commera.neo_order_access import (
	EXCHANGE_FIELD,
	WHOLE,
	get_account_rate,
	get_part_to_bill,
	read_exchange_dues,
	read_exchange_invoices,
	read_what_it_asks,
)
from commera.orders.access import set_order_access_key
from commera.orders.invoicing import read_order_invoices
from commera.orders.neo_lifecycle import name_as_sold, say_size
from commera.platform.compat import make_sales_invoice
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session
from commera.refunds import order_money_lock, set_against
from commera.webshop_catalog.sources import get_shop_warehouse
from commera.webshop_catalog.website_items import get_variants_off_sale

REQUEST, ORDER, INVOICE = "Commera Return Request", "Sales Order", "Sales Invoice"
EXCHANGE = "Exchange"
WHEN_BACK, AT_ONCE = "When the first is back", "At once"
CENT = 0.005
PAGE = "Style Attribute Variant"
# What the new order takes from the first one: who buys, in which money, and where it goes.
COPIED = (
	*("customer", "customer_name", "customer_group", "territory", "company", "order_type", "language"),
	*("currency", "conversion_rate", "selling_price_list", "price_list_currency", "plc_conversion_rate"),
	*("customer_address", "shipping_address_name", "contact_person", "contact_display", "contact_email"),
	*("contact_mobile", "contact_phone", "company_address", "tax_category", "taxes_and_charges"),
	*("disable_rounded_total", "cost_center", "project", "commera_billing_name", "commera_billing_tax_id"),
	*(
		"neo_website_profile",
		"commera_market",
		"commera_is_wholesale",
		"custom_is_store_pickup",
		"custom_store",
	),
	*("commera_pickup_person", "commera_pickup_phone"),
)
LINE_COPIED = (
	*("qty", "uom", "conversion_factor", "rate", "item_tax_template", "item_tax_rate", "cost_center"),
	"custom_line_attributes",
)
TAX_COPIED = (
	*("charge_type", "row_id", "account_head", "description", "rate", "included_in_print_rate"),
	"cost_center",
)


# ---- what a buyer may take instead ----


def read_choices(item_codes: list[str]) -> dict[str, dict]:
	"""{item sold: {same: it is in stock, option: the name of the choice, choices: the sizes of its page at its price}}."""
	codes = list(dict.fromkeys(cstr(code) for code in item_codes))
	pages = read_pages(codes)
	sizes = read_sizes(list(set(pages.values())))
	others = [size.item_code for rows in sizes.values() for size in rows]
	stocks = get_available_stocks(list({*codes, *others}), get_shop_warehouse())
	off_sale = get_variants_off_sale(list({*codes, *others}))
	rates = get_buyable_rates(list({*codes, *others})) if others else {}
	names = read_option_names(list(sizes))
	found = {}
	for code in codes:
		rows = [
			size
			for size in sizes.get(pages.get(code), [])
			if size.item_code == code
			or (size.item_code not in off_sale and is_same_price(rates, size.item_code, code))
		]
		found[code] = {
			"same": is_held(stocks, code),
			"option": names.get(pages.get(code)) if len(rows) > 1 else None,
			"choices": [describe_choice(size, code, stocks) for size in rows] if len(rows) > 1 else [],
		}
	return found


def is_same_price(rates: dict, wanted: str, sold: str) -> bool:
	"""Today's prices of the two: a dearer size is another sale. The buyer keeps the price they paid."""
	return wanted in rates and abs(flt(rates[wanted]) - flt(rates.get(sold))) < CENT


def is_held(stocks: dict, item_code: str, qty: float = 0) -> bool:
	left = get_quantity_available(stocks.get(item_code) or {"stock_qty": 0})
	return left is None or left >= max(qty, CENT)


def describe_choice(size, sold: str, stocks: dict) -> dict:
	state = "in_stock" if is_held(stocks, size.item_code) else "sold_out"
	return {
		"item_code": size.item_code,
		"label": cstr(say_size(size.size)) or size.item_code,
		"state": "current" if size.item_code == sold else state,
	}


def read_pages(item_codes: list[str]) -> dict[str, str]:
	"""{item: the page that sells it}."""
	filters = {"item_code": ["in", item_codes or [""]], "parenttype": PAGE}
	rows = frappe.get_all("Color Size Item", filters, ["item_code", "parent"], order_by="creation desc")
	return {cstr(row.item_code): row.parent for row in rows}


def read_sizes(pages: list[str]) -> dict[str, list]:
	filters = {"parent": ["in", pages or [""]], "parenttype": PAGE}
	sizes = {}
	for row in frappe.get_all(
		"Color Size Item", filters, ["parent", "item_code", "size"], order_by="parent asc, idx asc"
	):
		row.item_code = cstr(row.item_code)
		sizes.setdefault(row.parent, []).append(row)
	return sizes


def read_option_names(pages: list[str]) -> dict[str, str]:
	"""{page: « Size », as the page of the product names its choice}."""
	names = {}
	for page in frappe.get_all(PAGE, {"name": ["in", pages or [""]]}, ["name", "configurator"]):
		template = page.configurator and frappe.get_cached_value(
			"Style Attribute Configurator", page.configurator, "item_template"
		)
		item = frappe.get_cached_doc("Item", template) if template else frappe._dict()
		names[page.name] = get_option_label(get_option_names(item, page.configurator))
	return names


def read_labels(item_codes: list[str]) -> dict[str, str]:
	filters = {"item_code": ["in", item_codes or [""]], "parenttype": PAGE}
	rows = frappe.get_all("Color Size Item", filters, ["item_code", "size"])
	return {cstr(row.item_code): cstr(say_size(row.size)) for row in rows}


def may_exchange(order) -> bool:
	"""Points and a gift card go back as they came, with the credit note: they cannot pay another order."""
	return not cint(order.get(USED)) and not order.get("custom_gift_card") and not is_paid_in_kind(order)


def is_paid_in_kind(order) -> bool:
	return order.get("custom_ecommerce_payment_mode") in (GIFT_CARD, LOYALTY)


def require_choice(order, lines: list[dict]):
	"""Each line names what the buyer wants instead: the same item, or another size of its page at the same price."""
	if not may_exchange(order):
		frappe.throw(_("An order paid with points or a gift card is refunded, not exchanged."))
	choices = read_choices([line["item_code"] for line in lines])
	wanted = {}
	for line in lines:
		code = line["exchange_item"]
		offered = {choice["item_code"] for choice in choices[cstr(line["item_code"])]["choices"]}
		if code != cstr(line["item_code"]) and code not in offered:
			frappe.throw(_("Choose another size of the same item."))
		wanted[code] = wanted.get(code, 0) + flt(line["qty"])
	require_stock(wanted)


def require_stock(wanted: dict[str, float], by_the_store: bool = False):
	"""`by_the_store`: the window of the merchant who answers offers no other size, only a refund."""
	stocks = get_available_stocks(list(wanted), get_shop_warehouse())
	for code, qty in wanted.items():
		if is_held(stocks, code, qty):
			continue
		if by_the_store:
			frappe.throw(_("{0} is sold out. Offer a refund instead.").format(name_new_item(code)))
		frappe.throw(_("{0} is sold out: choose another size, or a refund.").format(name_new_item(code)))


def name_new_item(code: str) -> str:
	"""« Work jacket, size M », where the ERP names it « Work jacket-M-NVY »."""
	name = name_as_sold([code]).get(code) or frappe.get_cached_value("Item", code, "item_name") or code
	label, page = read_labels([code]).get(code), read_pages([code]).get(code)
	if not label:
		return name
	is_size = read_option_names([page]).get(page) == _("Size")
	return f"{name}, {_('size {0}').format(label) if is_size else label}"


def is_offered_by_the_store(request, order) -> bool:
	"""Whether the store can answer with an exchange: what was asked for, else the same item, new, is in stock."""
	if not may_exchange(order):
		return False
	wanted = {}
	for line in request.lines:
		code = cstr(line.exchange_item or line.item_code)
		wanted[code] = wanted.get(code, 0) + flt(line.qty)
	stocks = get_available_stocks(list(wanted), get_shop_warehouse())
	return all(is_held(stocks, code, qty) for code, qty in wanted.items())


# ---- the order of the new item ----


def open_order(request, first, worth: float):
	"""The store accepts: the new item is reserved by an order nobody pays, worth `worth`, what the credit note will say."""
	# Nobody gives the money back meanwhile.
	with order_money_lock(request.sales_order), latest_committed_reads():
		if refused := get_settlement_block(request, for_update=True):
			frappe.throw(refused)
	for row in request.items:
		row.exchange_item = row.exchange_item or row.item_code
	wanted = {}
	for row in request.items:
		wanted[row.exchange_item] = wanted.get(row.exchange_item, 0) + flt(row.qty)
	require_stock(wanted, by_the_store=True)
	with system_user_session(), skip_auto_item_price():
		order = make_order(request, first)
		order.insert()
		if (less := flt(order.grand_total) - flt(worth)) > CENT:
			order.apply_discount_on = "Grand Total"
			order.discount_amount = flt(less, order.precision("discount_amount"))
			order.save()
		order.submit()
		set_order_access_key(order)
	order.db_set("owner", first.owner, update_modified=False)
	return order


def get_settlement_block(request, for_update: bool = False) -> str | None:
	"""Why no single credit note could pay the new item: the first one is not billed, on several invoices, or credited."""
	billed, held = read_billed_units(request, for_update)
	units = next(iter(held.values())) if len(held) == 1 else {}
	asked = add_up((row.so_detail, row.qty) for row in request.items)
	is_held = all(units.get(line, 0) >= qty - CENT for line, qty in asked.items())
	# What comes back comes off the units nobody billed first: no credit note would be written for them.
	if not billed or (is_held and has_unbilled_units(request, units)):
		return _("Write the invoice of order {0} first: the exchange is settled with it.").format(
			request.sales_order
		)
	if is_held:
		return None
	return _(
		"The items of order {0} are billed on several invoices, or credited already: refund them, they cannot be exchanged."
	).format(request.sales_order)


def has_unbilled_units(request, billed: dict) -> bool:
	lines = {row.dn_detail: row.so_detail for row in request.items}
	kept = frappe.get_all(
		"Delivery Note Item", {"name": ["in", list(lines)]}, ["name", "qty", "returned_qty"]
	)
	return any(flt(row.qty) - flt(row.returned_qty) > billed.get(lines[row.name], 0) + CENT for row in kept)


def read_billed_units(request, for_update: bool = False) -> tuple[set[str], dict[str, dict]]:
	"""The invoices of these lines of the parcel, and {invoice: {line: units no credit note took back}}."""
	invoice, line = frappe.qb.DocType(INVOICE), frappe.qb.DocType(f"{INVOICE} Item")
	of_the_parcel = Coalesce(line.dn_detail, "").isin(["", *(row.dn_detail for row in request.items)])
	query = (
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.select(invoice.name, invoice.is_return, invoice.return_against, line.so_detail, line.qty)
		.where(line.so_detail.isin([row.so_detail for row in request.items]))
		.where((invoice.docstatus == 1) & of_the_parcel)
	)
	rows = (query.for_update() if for_update else query).run(as_dict=True)
	billed = {row.name for row in rows if not row.is_return}
	left = add_up(((row.return_against or row.name, row.so_detail), row.qty) for row in rows)
	held = {}
	for (name, so_detail), qty in left.items():
		if name in billed and qty > CENT:
			held.setdefault(name, {})[so_detail] = qty
	return billed, held


def add_up(pairs) -> dict:
	found = {}
	for key, qty in pairs:
		found[key] = found.get(key, 0) + flt(qty)
	return found


def is_among(asked: dict, left: dict) -> bool:
	return any(left.get(line, 0) > CENT for line in asked)


def use_up(left: dict, asked: dict) -> dict:
	"""What is left of the units that came back once this request took its own: the next one has the others."""
	return {line: max(flt(qty - asked.get(line, 0), 9), 0) for line, qty in left.items()}


def make_order(request, first):
	sold = {row.name: row for row in first.items}
	order = frappe.new_doc(ORDER)
	order.update({field: first.get(field) for field in COPIED if order.meta.has_field(field)})
	order.update(
		{"ignore_pricing_rule": 1, "custom_ecommerce_payment_mode": "", EXCHANGE_FIELD: request.name}
	)
	warehouse = get_shop_warehouse()
	for row in request.items:
		old = sold[row.so_detail]
		line = {field: old.get(field) for field in LINE_COPIED if old.meta.has_field(field)}
		order.append(
			"items",
			{
				**line,
				"item_code": row.exchange_item,
				"qty": flt(row.qty),
				# What the buyer paid, whatever its price is today.
				"price_list_rate": old.rate,
				"warehouse": warehouse or old.warehouse,
			},
		)
	for tax in first.taxes:
		if tax.charge_type != "Actual":
			order.append("taxes", {field: tax.get(field) for field in TAX_COPIED})
	set_delivery_date(order)
	keep_accepted_addresses(order, first)
	order.flags.ignore_permissions = True
	# It adds nothing to what the buyer owes, and nobody needs the notice of a new order: neither placed one.
	order.check_credit_limit = leave_the_credit_limit
	order.run_notifications = tell_nobody
	return order


def tell_nobody(method):
	"""In place of the ERP's notifications on this one document."""


def drop_order(request, may_stand: bool = False):
	"""The exchange is given up: the new item is for sale again. `may_stand`: one that has left stays ordered, and from then
	on its buyer owes it as any other (neo_order_access.read_exchange_dues)."""
	name = request.exchange_order
	if not name or frappe.db.get_value(ORDER, name, "docstatus", for_update=True) != 1:
		return
	if refused := get_hold(name):
		if may_stand and has_left(name):
			return
		frappe.throw(refused, title=_("Order {0}").format(name))
	with system_user_session():
		order = frappe.get_doc(ORDER, name)
		order.flags.ignore_permissions = True
		order.run_notifications = tell_nobody
		order.cancel()


def has_left(order_name: str) -> bool:
	return bool(frappe.db.exists("Delivery Note Item", {"against_sales_order": order_name, "docstatus": 1}))


def get_hold(order_name: str) -> str | None:
	"""What keeps the order of a new item from being cancelled, read under its lock."""
	live = {"against_sales_order": order_name, "docstatus": ["<", 2]}
	if note := frappe.db.get_value(
		"Delivery Note Item", live, ["parent", "docstatus"], as_dict=True, for_update=True
	):
		if note.docstatus:
			return _("The new item has left: this exchange can no longer be cancelled.")
		return _("The new item is being prepared: delete the delivery note {0} first.").format(note.parent)
	if invoices := read_order_invoices(order_name):
		return _("The new item is billed already: cancel the invoice {0} first.").format(", ".join(invoices))
	return None


# ---- the parcels: the first item comes back, the new one leaves ----


def refuse_to_send_too_early(document, method=None):
	"""Delivery Note, and Sales Invoice that moves the stock, before_submit: the new item waits for the credit note of the
	first one to have paid it, unless the store sends it at once."""
	if document.is_return or (document.doctype == INVOICE and not cint(document.update_stock)):
		return
	field = "sales_order" if document.doctype == INVOICE else "against_sales_order"
	for name in {row.get(field) for row in document.items if row.get(field)}:
		request = frappe.db.get_value(ORDER, name, EXCHANGE_FIELD)
		if request and (reason := get_reason_to_wait(request, name)):
			frappe.throw(reason)


def get_reason_to_wait(request_name: str, order_name: str) -> str | None:
	fields = ["exchange_leaves", "status", "sales_order", "wish"]
	request = frappe.db.get_value(REQUEST, request_name, fields, as_dict=True)
	if not request or request.wish != EXCHANGE or request.status in ("Refused", "Cancelled"):
		return None  # given up: an order as any other
	if request.exchange_leaves == AT_ONCE or is_settled(order_name):
		return None
	if request.status != "Received":
		return _("The item of order {0} is not back yet: the one that replaces it leaves after it.").format(
			request.sales_order
		)
	return _(
		"The item of order {0} is back, but its credit note has not paid for the new one yet: write it, or collect what is left."
	).format(request.sales_order)


def require_a_whole_exchange(return_note, method=None):
	"""Delivery Note before_submit, for goods that come back: an exchange ends with them, or nothing is written. Half of it, or
	goods credited elsewhere, would give money back beside a new item nobody pays."""
	if not return_note.is_return or not return_note.return_against:
		return
	back = add_up((row.dn_detail, abs(flt(row.qty))) for row in return_note.items if row.dn_detail)
	for request in lock_requests(return_note.return_against):
		if (request.wish, request.status) != (EXCHANGE, "Accepted"):
			continue
		asked = add_up((row.dn_detail, row.qty) for row in request.items)
		order = frappe.db.get_value(ORDER, request.exchange_order, ["docstatus", "status"], as_dict=True)
		if not is_among(asked, back) or not order or order.docstatus != 1:
			continue
		if refused := get_reason_to_refuse(request, order, asked, back):
			way_out = (
				_(
					"The new item has left: close the exchange on the page of order {0}, its buyer then owes that item, and"
					" receive this one as a refund."
				)
				if has_left(request.exchange_order)
				else _("To refund it instead, give the exchange up on the page of order {0}.")
			)
			frappe.throw(f"{refused} {way_out.format(request.sales_order)}")
		back = use_up(back, asked)


def lock_requests(parcel: str) -> list:
	"""The open requests of a parcel, held before any invoice is: an answer given meanwhile takes them in that order too."""
	with latest_committed_reads():
		waiting = {"delivery_note": parcel, "status": ["in", ["Requested", "Accepted"]]}
		names = frappe.get_all(REQUEST, waiting, pluck="name", order_by="creation asc")
		return [frappe.get_doc(REQUEST, name, for_update=True) for name in names]


def get_reason_to_refuse(request, order, asked: dict, back: dict) -> str | None:
	if any(back.get(line, 0) < qty - CENT for line, qty in asked.items()):
		return _("This return is an exchange: receive all its items at once.")
	if order.status in ("Closed", "On Hold"):
		return _("Order {0}, of the new item, is closed or on hold: open it again first.").format(
			request.exchange_order
		)
	return get_settlement_block(request)


def refuse_to_refund_an_exchange(order_name: str):
	"""Before all the money of an order goes back: what an exchange waits for is what pays the new item."""
	waiting = {
		"sales_order": order_name,
		"wish": EXCHANGE,
		"status": ["in", ["Accepted", "Received"]],
		"exchange_order": ["is", "set"],
	}
	for request in frappe.get_all(REQUEST, waiting, ["exchange_order", "credit_note"]):
		name = request.exchange_order
		if frappe.db.get_value(ORDER, name, "docstatus") == 1 and not is_paid_by_its_note(request):
			frappe.throw(
				_(
					"An item of this order is being exchanged, with order {0}: receive it, or give the exchange up, before you"
					" refund the whole order."
				).format(name)
			)


# ---- the money: the credit note of the first item pays the invoice of the new one ----


def find(note) -> list[frappe._dict]:
	"""The exchanges this credit note, written or in memory, takes the goods back of: [{order, name, worth, invoices}], `worth`
	in coins, as the totals of the ERP."""
	parcel = note.flags.returned_parcel
	if not parcel or not note.get("is_return"):
		return []
	left = add_up((row.so_detail, abs(flt(row.qty))) for row in note.items)
	found = []
	for request in read_waiting(parcel):
		asked = add_up((row.so_detail, row.qty) for row in request.lines)
		if all(left.get(line, 0) >= qty - CENT for line, qty in asked.items()):
			left = use_up(left, asked)
			found.append(request)
	total = money = round_to_the_coin(abs(flt(note.grand_total)), note)
	# Nothing else comes back with them: the last one takes what the others leave, to the centime.
	alone = not any(qty > CENT for qty in left.values()) and not any(
		tax.charge_type == "Actual" for tax in note.taxes
	)
	given = [
		round_to_the_coin(request.amount if request.is_changed else request.worth, note) for request in found
	]
	if alone and found:
		given[-1] = max(flt(total - sum(given[:-1]), 9), 0)
	for request, gives in zip(found, given, strict=True):
		# Never more than its own first item gives back, whatever the store made of the new order.
		worth = min(round_to_the_coin(request.worth, note), gives) if request.is_changed else gives
		worth = min(worth, money)
		# The store may have billed the new item, or a part of it, before the first one was back.
		if request.invoices:
			worth = min(worth, flt(request.asked + round_to_the_coin(request.to_bill, note), 9))
		request.worth = worth
		money = flt(money - worth, 9)
	return found


def read_waiting(parcel: str) -> list[frappe._dict]:
	"""The accepted exchanges of a parcel whose new order stands and is not paid yet."""
	request, order = frappe.qb.DocType(REQUEST), frappe.qb.DocType(ORDER)
	rows = (
		frappe.qb.from_(request)
		.join(order)
		.on(order.name == request.exchange_order)
		.select(request.name, request.amount, order.name.as_("order"), order.grand_total.as_("worth"))
		.select(order.currency, order.per_billed)
		.where((request.delivery_note == parcel) & (request.wish == EXCHANGE))
		.where(request.status.isin(["Accepted", "Received"]) & (order.docstatus == 1))
		.orderby(request.creation)
	).run(as_dict=True)
	rows = [row for row in rows if not is_settled(row.order)]
	for row in rows:
		row.lines = frappe.get_all(f"{REQUEST} Item", {"parent": row.name}, ["so_detail", "qty"])
		row.invoices = read_order_invoices(row.order)
		row.asked, row.to_bill = 0.0, 0.0
		if row.invoices:
			row.asked = read_outstanding(row.invoices)
			billed = sum(frappe.get_all(INVOICE, {"name": ["in", row.invoices]}, pluck="grand_total"))
			row.to_bill = get_part_to_bill(row.worth, row.per_billed, billed)
		# An item added to the order, or taken off it, is no matter of centimes: the buyer pays for it, or gets it back.
		row.is_changed = abs(flt(row.worth) - flt(row.amount)) > get_coin(row.currency)
	return rows


def get_coin(currency: str) -> float:
	"""What the ERP may add to a total, or take off it, to round it to the smallest coin: to the unit where none is written."""
	fraction = frappe.get_cached_value("Currency", currency, "smallest_currency_fraction_value")
	return max(flt(fraction) or 1, 0.05) + CENT


def is_settled(order_name: str) -> bool:
	"""All of the order is billed, and paid."""
	names = read_order_invoices(order_name)
	if not names or read_outstanding(names) >= CENT:
		return False
	return flt(frappe.db.get_value(ORDER, order_name, "per_billed")) >= WHOLE


def is_paid_by_its_note(request) -> bool:
	"""In full, or in part."""
	note = frappe._dict(name=request.credit_note, return_against=None)
	return is_settled(request.exchange_order) or any(
		row.order == request.exchange_order for row in (read_paid_by(note) if note.name else [])
	)


def read_outstanding(invoices: list[str]) -> float:
	fields = ["outstanding_amount", "currency", "party_account_currency", "conversion_rate"]
	owed = {"name": ["in", invoices], "outstanding_amount": [">", 0]}
	return flt(sum(read_what_it_asks(row) for row in frappe.get_all(INVOICE, owed, fields)), 9)


def refuse_to_credit_the_new_item(note, method=None):
	"""Sales Invoice before_submit: the new item billed, then credited by hand, would leave billed, owed by nobody and unpaid.
	Not when its goods came back: the credit note is theirs, and the first item is then given back in money."""
	first = cstr(note.get("return_against"))
	if not note.get("is_return") or not first or note.flags.returned_parcel or cint(note.get("update_stock")):
		return
	awaited = read_exchange_invoices([first]).get(first, [])
	credited = {cstr(row.sales_order) for row in note.items}
	# A line that names no order may be of any.
	if any(not is_settled(name) for name in awaited if name in credited or "" in credited):
		frappe.throw(
			_(
				"Invoice {0} is for the new item of an exchange, and the credit note of the first one will pay it: cancel this"
				" invoice instead of crediting it."
			).format(first)
		)


def keep_the_note_open(note):
	"""Before the credit note is written: with an exchange on it, it takes nothing off the first invoice by itself."""
	if find(note):
		note.update_outstanding_for_self = 1


def settle(note):
	"""Once the credit note is written: each new item is billed for what the first one gave back, and the note pays it."""
	found = find(note)
	if not found:
		return
	with system_user_session():
		for exchange in found:
			left = pay_the_invoices(exchange.invoices, note, exchange.worth)
			if not exchange.invoices or exchange.to_bill > CENT:
				exchange.invoices.append(write_invoice(exchange, note, left))
				pay_the_invoices(exchange.invoices[-1:], note, left)
	paid = {row.order for row in read_paid_by(note)}
	for exchange in found:
		if exchange.order not in paid and read_outstanding(exchange.invoices) >= CENT:
			frappe.throw(
				_(
					"The credit note cannot pay the invoice of order {0}, written on another account: cancel that invoice, the"
					" return writes its own."
				).format(exchange.order)
			)
	note.reload()


def pay_the_invoices(invoices: list[str], note, worth: float) -> float:
	"""The note pays them for `worth` at most; what is left of it."""
	for name in invoices:
		if worth < CENT:
			break
		owed = read_outstanding([name])
		set_against(name, note.name, limit=flt(worth * get_account_rate(note), 2))
		worth = flt(worth - min(owed, worth), 9)
	return worth


def write_invoice(exchange, note, worth: float) -> str:
	order = frappe.get_doc(ORDER, exchange.order)
	invoice = make_sales_invoice(order.name, ignore_permissions=True)
	keep_accepted_addresses(invoice, order)
	# On the account of the note and at its rate, so that one pays the other to the centime.
	invoice.debit_to = note.debit_to
	invoice.conversion_rate = note.conversion_rate
	invoice.flags.ignore_permissions = True
	# It is paid as soon as written: neither the limits of the buyer nor the ERP's own notices are for it.
	invoice.check_credit_limit = invoice.check_overdue_billing_threshold = leave_the_credit_limit
	invoice.run_notifications = tell_nobody
	with skip_auto_item_price():
		invoice.insert()
		more = flt(invoice.grand_total) - worth
		is_off = abs(round_to_the_coin(invoice.grand_total, invoice) - worth) > CENT
		is_a_rest = bool(exchange.to_bill) and abs(more) > get_coin(invoice.currency)
		if is_off and not exchange.is_changed and not is_a_rest:
			invoice.apply_discount_on = "Grand Total"
			invoice.discount_amount = flt(
				flt(invoice.discount_amount) + more, invoice.precision("discount_amount")
			)
			invoice.save()
		invoice.submit()
	return invoice.name


def tell_the_window(note) -> list[dict]:
	"""Hook `neo_return_given_otherwise` of neoffice_theme: what of this credit note the new item takes. No money is owed for it."""
	if not note.get("is_return"):
		return []
	if not note.docstatus:
		parts = [(exchange.order, exchange.worth) for exchange in find(note)]
	else:
		rate = get_account_rate(note)
		parts = [(row.order, flt(row.amount) / rate) for row in read_paid_by(note)]
	return [
		{"amount": flt(amount, 2), "said": _("Exchange, order {0}").format(order)} for order, amount in parts
	]


def read_coin(doc) -> float:
	"""What ERPNext rounds the total of this document to: 0 when it does not, the unit where its currency names no coin."""
	if doc.is_rounded_total_disabled():
		return 0.0
	return flt(frappe.get_cached_value("Currency", doc.currency, "smallest_currency_fraction_value")) or 1.0


def round_to_the_coin(worth: float, doc) -> float:
	"""As ERPNext rounds the total of this document."""
	amount = flt(worth, doc.precision("grand_total"))
	if doc.is_rounded_total_disabled():
		return amount
	return round_based_on_smallest_currency_fraction(amount, doc.currency, doc.precision("rounded_total"))


def read_paid_by(note) -> list[frappe._dict]:
	"""The invoices of new items this credit note paid: [{invoice, journal, order, amount}]. Not the one it takes back."""
	line = frappe.qb.DocType("Journal Entry Account")
	other = line.as_("other")
	item, order = frappe.qb.DocType(f"{INVOICE} Item"), frappe.qb.DocType(ORDER)
	return (
		frappe.qb.from_(line)
		.join(other)
		.on((other.parent == line.parent) & (other.name != line.name))
		.join(item)
		.on((item.parent == other.reference_name) & (item.idx == 1))
		.join(order)
		.on(order.name == item.sales_order)
		.select(other.reference_name.as_("invoice"), line.parent.as_("journal"), order.name.as_("order"))
		.select(other.credit_in_account_currency.as_("amount"))
		.where((line.docstatus == 1) & (line.reference_type == INVOICE) & (line.reference_name == note.name))
		.where((other.reference_type == INVOICE) & (other.credit_in_account_currency > 0))
		.where((order[EXCHANGE_FIELD] != "") & (other.reference_name != cstr(note.return_against)))
	).run(as_dict=True)


def before_cancel(note, method=None):
	"""Sales Invoice before_cancel: the credit note paid the new item. Its invoice goes with it, unless the item has left."""
	if not note.get("is_return"):
		if paying := read_paying_notes(note):
			frappe.throw(
				_(
					"The credit note {0} pays this invoice of an exchange: cancel the credit note, both go together."
				).format(", ".join(paying))
			)
		return
	paid = read_paid_by(note)
	for row in paid:
		sent = {"against_sales_order": row.order, "docstatus": 1, "qty": [">", 0]}
		if frappe.db.exists("Delivery Note Item", sent):
			frappe.throw(
				_("The new item of order {0} has left: this credit note pays for it.").format(row.order)
			)
	with system_user_session():
		for doctype, names in (
			("Journal Entry", {row.journal for row in paid}),
			(INVOICE, {row.invoice for row in paid}),
		):
			for name in names:
				document = frappe.get_doc(doctype, name)
				document.flags.ignore_permissions = True
				document.cancel()


def read_paying_notes(invoice) -> list[str]:
	"""The credit notes set against this invoice of a new item."""
	orders = [row.sales_order for row in invoice.items if row.sales_order]
	if not orders or not frappe.db.exists(ORDER, {"name": ["in", orders], EXCHANGE_FIELD: ["is", "set"]}):
		return []
	line = frappe.qb.DocType("Journal Entry Account")
	other = line.as_("other")
	return (
		frappe.qb.from_(line)
		.join(other)
		.on((other.parent == line.parent) & (other.name != line.name))
		.select(other.reference_name)
		.distinct()
		.where(
			(line.docstatus == 1) & (line.reference_type == INVOICE) & (line.reference_name == invoice.name)
		)
		.where((other.reference_type == INVOICE) & (other.debit_in_account_currency > 0))
	).run(pluck=True)


# ---- what is read ----


def describe(requests: list) -> dict[str, dict | None]:
	"""{request: its exchange as the pages say it}, None for a refund, and for an exchange whose order the store cancelled."""
	asked = [request for request in requests if request.wish == EXCHANGE]
	if not asked:
		return {}
	from commera.orders.lifecycle import read_order_lifecycles  # it reads the returns

	orders = {
		cstr(row.name): row
		for row in frappe.get_all(
			ORDER,
			{"name": ["in", [request.exchange_order for request in asked if request.exchange_order] or [""]]},
			["name", "docstatus", "per_delivered"],
		)
	}
	standing = [name for name, order in orders.items() if order.docstatus == 1]
	lifecycles, dues = read_order_lifecycles(standing), read_dues(standing)
	lines = [line for request in asked for line in request.lines]
	codes = [cstr(code) for line in lines for code in (line.item_code, line.exchange_item) if code]
	labels, pages = read_labels(codes), read_pages(codes)
	options = read_option_names(list(set(pages.values())))
	sized = {code for code, page in pages.items() if options.get(page) == _("Size")}
	waiting = [
		cstr(line.exchange_item or line.item_code)
		for request in asked
		if request.status == "Requested"
		for line in request.lines
	]
	stocks = get_available_stocks(waiting, get_shop_warehouse()) if waiting else {}
	told = {}
	for request in asked:
		name = cstr(request.exchange_order)
		if name and name not in standing:
			continue
		lifecycle = lifecycles.get(name) or frappe._dict()
		told[request.name] = {
			"order": name or None,
			"url": get_order_page(name) if name else None,
			"items": [describe_line(line, labels, stocks, sized) for line in request.lines],
			"leaves_at_once": request.exchange_leaves == AT_ONCE,
			"shipped_on": lifecycle.get("shipped_on") or lifecycle.get("dispatched_on"),
			"delivered_on": lifecycle.get("delivered_on"),
			"is_settled": bool(name) and is_settled(name),
			"is_sent": bool(name) and flt(orders[name].per_delivered) >= 100,
			"is_under_way": request.status == "Accepted" and bool(name) and is_under_way(name),
			"due": dues.get(name, 0.0),
		}
	return told


def is_under_way(name: str) -> bool:
	"""The new item is being prepared, has left or is billed: its buyer can no longer take the exchange back (get_hold)."""
	live = {"against_sales_order": name, "docstatus": ["<", 2]}
	return bool(frappe.db.exists("Delivery Note Item", live) or read_order_invoices(name))


def read_dues(names: list[str]) -> dict[str, float]:
	"""What the buyer owes for each new item, read for a page: get_order_due, which the payments go by, locks the order."""
	from commera.orders.neo_payments import read_credited_off
	from commera.orders.packages import payable_total
	from commera.orders.payments import read_order_payments_detail

	dues = read_exchange_dues(names)
	fields = ["name", "grand_total", "rounded_total", "rounding_adjustment", "disable_rounded_total"]
	given_up = [name for name in names if name not in dues]
	for order in frappe.get_all(ORDER, {"name": ["in", given_up]}, fields) if given_up else []:
		name = cstr(order.name)
		paid = sum(flt(row["amount"]) for row in read_order_payments_detail(name))
		credited = read_credited_off([name]).get(name, 0.0)
		dues[name] = max(flt(payable_total(order) - credited - paid, 2), 0.0)
	return dues


def get_order_page(name: str, **query) -> str:
	return url(f"/account/orders/detail?{urlencode({'order_id': name, **query})}")


def describe_line(line, labels: dict, stocks: dict, sized: set) -> dict:
	code, wanted = cstr(line.item_code), cstr(line.exchange_item or line.item_code)
	return {
		"item_code": code,
		"wanted": wanted,
		"from_label": labels.get(code) or None,
		"to_label": labels.get(wanted) or None,
		"is_same": wanted == code,
		"is_size": code in sized,  # else a colour or a format: the page leaves the word out
		"qty": flt(line.qty),
		"stock": get_quantity_available(stocks[wanted]) if wanted in stocks else None,
	}


def read_first_order(name: str) -> dict | None:
	"""For the page of the new item: the order it comes from. `is_owed`: its buyer pays it as any other, the exchange was given
	up once it had left, or the credit note of the first item left some of it to pay."""
	found = read_exchanges([name]).get(cstr(name))
	if not found:
		return None
	due = read_exchange_dues([name]).get(cstr(name))
	return {
		"name": found.order,
		"url": get_order_page(found.order),
		"is_owed": due is None or due >= CENT,
	}


def read_exchanged_order(name: str) -> dict | None:
	"""The same for the store, with the request the new item answers."""
	found = read_exchanges([name]).get(cstr(name))
	return {"order": found.order, "request": found.request} if found else None


def read_exchanges(order_names: list) -> dict[str, frappe._dict]:
	"""{order of a new item: the request it answers, and the first order}."""
	names = [cstr(name) for name in order_names]
	if not names:
		return {}
	order, request = frappe.qb.DocType(ORDER), frappe.qb.DocType(REQUEST)
	rows = (
		frappe.qb.from_(order)
		.join(request)
		.on(request.name == order[EXCHANGE_FIELD])
		.select(order.name, request.name.as_("request"), request.sales_order.as_("order"))
		.where(order.name.isin(names))
	).run(as_dict=True)
	return {cstr(row.name): row for row in rows}
