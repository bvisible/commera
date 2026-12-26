# //// Neoffice — added file (no upstream equivalent). What each document made from an order takes of its discount.
"""An order billed or shipped in parts gives its discount once. pricing.py calls this: ERPNext shares the whole discount
in its own way, the codes in it, and the codes' part is copied whole."""

from functools import partial
from math import copysign
from types import SimpleNamespace

import frappe
from frappe.utils.data import flt

from commera.discounts import pricing
from commera.discounts.allocations import ALLOCATIONS_FIELD, get_allocations, set_allocations
from commera.discounts.shop_discount import ORDER, PRODUCT

HEADER = ("discount_amount", "apply_discount_on")
FIELDS = ["name", "creation", "total", *HEADER, "custom_code_order_discount", ALLOCATIONS_FIELD]
# ERPNext: the part of a discount a line bears, and by unit where each order of the document keeps its own
BORNE, BORNE_BY_UNIT = "distributed_discount_amount", "mapped_additional_discount_amount"

# On the line of a return, the line of the sale
SOLD_LINE = {"Sales Invoice": "sales_invoice_item", "Delivery Note": "dn_detail"}

COPIED_FROM = {
	"Sales Invoice": (("delivery_note", "Delivery Note"), ("sales_order", "Sales Order")),
	"Delivery Note": (("against_sales_invoice", "Sales Invoice"), ("against_sales_order", "Sales Order")),
}


def share_copied_discount(doc):
	"""Gives a new document its own share of both, the last one what is left. neoffice_theme calls it before it counts
	the fees of the document on its total."""
	if doc.get("is_return") or pricing.is_repriced(doc):
		return
	if not doc.is_new():
		return share_by_hand_again(doc)
	if doc.get("amended_from") or doc.flags.commera_discount_is_shared:
		return
	order = gather_codes(doc)
	codes = flt(doc.get("custom_code_order_discount"))
	link_field, source_doctype = get_link_to_source(doc)
	if codes <= 0 or not link_field or flt(doc.additional_discount_percentage) or is_on_lines(doc):
		return
	doc.flags.commera_discount_is_shared = True
	if order:
		link_field, source_doctype = pricing.ORDER_LINK_FIELDS[doc.doctype], "Sales Order"
	source_name = order or next(item.get(link_field) for item in doc.items if item.get(link_field))
	source, siblings, by_hand, used = get_shared(doc, link_field, source_doctype, source_name)
	precision = doc.precision("discount_amount")
	get_share = partial(get_share_of, doc, link_field, source, siblings)
	codes_used = sum(map(partial(get_codes_taken, source), siblings))
	# A package was given its share by hand already (orders/picking.py), beside the whole part of the codes.
	is_package = doc.flags.commera_own_discount
	own = flt(
		max(flt(doc.discount_amount) - (codes if is_package else max(codes - codes_used, 0)), 0), precision
	)
	# A cent is what the lines of several orders lose in rounding, and not an amount somebody typed.
	is_typed = abs(own - max(by_hand - used, 0)) > (0.011 if siblings else 0.001)
	# ERPNext counts several orders tax excluded: with the figure of the order itself, it was typed too.
	if order and not is_package and (is_typed or doc.apply_discount_on != source.apply_discount_on):
		return take_the_codes_out(doc)
	if not (is_package or is_typed):
		own = get_share(by_hand, used)
	doc.custom_code_order_discount = get_share(codes, codes_used)
	doc.discount_amount = flt(own + doc.custom_code_order_discount, precision)


def get_codes_taken(source, sibling) -> float:
	"""What the codes took of a document, as its source counts its own discount: tax included, also of an invoice that has
	them on its lines, but where the source has a discount of the net total."""
	if source.apply_discount_on == "Net Total":
		return flt(sibling.custom_code_order_discount)
	return get_codes_given(sibling)


def get_codes_given(doc) -> float:
	return sum(flt(row["amount"]) for row in get_allocations(doc) if row["discount_class"] == ORDER)


def share_by_hand_again(doc):
	"""The goods of a draft changed since it was saved: what staff gave follows them, as the codes do. An amount somebody
	typed is left as it is."""
	before = doc.get_doc_before_save()
	link_field, source_doctype = get_link_to_source(doc)
	if not (before and before.docstatus == 0 and link_field) or flt(doc.additional_discount_percentage):
		return
	sources = {item.get(link_field) for item in [*before.items, *doc.items] if item.get(link_field)}
	own = get_own_discount(before)
	is_typed = abs(get_own_discount(doc) - own) >= 0.005
	if own <= 0 or is_typed or len(sources) > 1 or flt(before.custom_code_order_discount) <= 0:
		return
	if is_on_lines(doc) or get_quantities(before, link_field) == get_quantities(doc, link_field):
		return
	source, siblings, by_hand, used = get_shared(doc, link_field, source_doctype, sources.pop())
	siblings.sort(key=lambda row: row.creation)

	def was_given(then: list) -> bool:
		share = get_share_of(before, link_field, source, then, by_hand, sum(map(get_own_discount, then)))
		return abs(share - own) < 0.005

	# Some of the others may have been submitted since the draft was saved.
	if any(was_given(siblings[:count]) for count in range(len(siblings) + 1)):
		own = get_share_of(doc, link_field, source, siblings, by_hand, used)
		doc.discount_amount = flt(own + flt(doc.custom_code_order_discount), doc.precision("discount_amount"))


def get_quantities(doc, link_field: str) -> list:
	return [(item.name, flt(item.qty)) for item in doc.items if item.get(link_field)]


def get_own_discount(doc) -> float:
	return flt(doc.discount_amount) - flt(doc.custom_code_order_discount)


def get_shared(doc, link_field: str, source_doctype: str, source_name: str) -> tuple:
	"""(the source, the other documents made from it, what staff gave on it, what they took of that)"""
	source = frappe.db.get_value(source_doctype, source_name, FIELDS, as_dict=True)
	siblings = get_siblings(doc, link_field, [source_name])
	return source, siblings, get_own_discount(source), sum(map(get_own_discount, siblings))


def get_share_of(doc, link_field: str, source, siblings: list, whole: float, used: float) -> float:
	precision = doc.precision("discount_amount")
	total = sum(  # `amount` may be of the quantity before
		flt(flt(item.rate) * flt(item.qty), precision)
		for item in doc.items
		if item.get(link_field) == source.name
	)
	is_last = total + sum(flt(sibling.total) for sibling in siblings) >= flt(source.total) - 0.005
	left = max(whole - used, 0)
	return flt(left if is_last else min(left, whole * total / flt(source.total)), precision)


def get_link_to_source(doc) -> tuple:
	"""(item field, doctype) of the document this one was made from, the nearest one first."""
	for link_field, source_doctype in COPIED_FROM.get(doc.doctype, ()):
		if any(item.get(link_field) for item in doc.items):
			return link_field, source_doctype
	return None, None


# An invoice of several orders or packages: ERPNext keeps the discount of each on its own lines, tax excluded. Taken off
# the total and put back, the codes wiped them and came back without their VAT: 205.39 was paid, 204.51 billed.


def gather_codes(doc) -> str | None:
	"""The order whose code the document bears, where it is made from several orders or packages: the last one added wrote
	its codes over those of the others, or none."""
	link_field = pricing.ORDER_LINK_FIELDS.get(doc.doctype)
	links = [link for link, _doctype in COPIED_FROM.get(doc.doctype, ())]
	made_from = {tuple(item.get(link) for link in links) for item in doc.items if item.get(link_field)}
	if len(made_from) < 2:
		return None
	names = {item.get(link_field) for item in doc.items if item.get(link_field)}
	with_code = pricing.get_discounted_order(doc, link_field)
	packages = get_package_source(doc)
	rows = [row for row in get_allocations(doc) if row["discount_class"] not in (ORDER, PRODUCT)]
	fields = ["name", "apply_discount_on", "custom_code_order_discount", ALLOCATIONS_FIELD]
	for order in frappe.get_all("Sales Order", {"name": ["in", list(names)]}, fields):
		classes = (ORDER, PRODUCT) if order.name == with_code else (PRODUCT,)
		rows += [row for row in get_allocations(order) if row["discount_class"] in classes]
		if order.name == with_code:
			taken = get_codes_taken(order, packages[0]) if packages else None
			doc.custom_code_order_discount = flt(order.custom_code_order_discount if taken is None else taken)
	set_allocations(doc, rows)
	return with_code


def take_the_codes_out(doc):
	"""Somebody typed a discount where ERPNext had put one on each line: what the codes will take is in it."""
	doc.calculate_taxes_and_totals()
	rows = [row for row in get_allocations(doc) if row["discount_class"] == ORDER]
	source = get_source(doc)
	by_codes = count_as(doc, source, sum(get_shares(doc, rows, source)))
	doc.custom_code_order_discount = min(by_codes, flt(doc.discount_amount))


def is_on_lines(doc) -> bool:
	"""Each line bears its part, the codes in it, until somebody types another discount."""
	if not any(flt(item.get(BORNE_BY_UNIT)) for item in doc.items):
		return False
	previous = doc.get_doc_before_save()
	is_typed = previous and flt(previous.discount_amount) != flt(doc.discount_amount)
	return not is_typed or doc.is_discount_header_derived


def get_source(doc) -> tuple | None:
	"""Upstream's get_discount_source, with the discount of the source itself. It leaves out the credit notes of an order:
	what they gave back goes to what is billed again."""
	link_field = pricing.ORDER_LINK_FIELDS.get(doc.doctype)
	if doc.get("is_return") or not link_field:
		source = pricing.get_discount_source(doc)
		if source:
			doctype = doc.doctype if doc.get("is_return") else "Quotation"
			source[0].update(frappe.db.get_value(doctype, source[0].name, HEADER, as_dict=True))
		return source
	name = pricing.get_discounted_order(doc, link_field)
	source = name and frappe.db.get_value("Sales Order", name, FIELDS, as_dict=True)
	if not source:
		return None
	total = sum(flt(item.amount) for item in doc.items if item.get(link_field) == name)
	return source, get_siblings(doc, link_field, [name]), total


def get_shares(doc, order_rows: list[dict], source) -> list[float]:
	"""What each row of the codes takes of this document."""
	source = (source and get_package_source(doc)) or source
	if source and not doc.get("is_return"):
		source = (source[0], add_up(source[1]), source[2])
	return pricing.get_order_discount_shares(doc, order_rows, source)


def add_up(siblings: list) -> list:
	"""As one document, their credit notes taken off: upstream adds absolute values."""
	rows = {}
	for row in (row for sibling in siblings for row in get_allocations(sibling)):
		key = pricing.get_allocation_key(row)
		amount = flt(rows[key]["amount"]) if key in rows else 0
		rows[key] = {**row, "amount": amount + flt(row["amount"])}
	total = sum(flt(sibling.total) for sibling in siblings)
	return [frappe._dict({"total": total, ALLOCATIONS_FIELD: list(rows.values())})]


def count_on_lines(doc, order_rows: list[dict], source) -> list[float]:
	"""What these lines bear of each code, tax included as its order counts it. Empty where the total has the discount."""
	if not (order_rows and source):
		return []
	if leave_the_others_discount(doc):
		return [0.0] * len(order_rows)
	if not is_on_lines(doc):
		return []
	source, link_field = source[0], pricing.ORDER_LINK_FIELDS.get(doc.doctype)
	codes, discount = abs(flt(source.custom_code_order_discount)), abs(flt(source.discount_amount))
	if doc.get("is_return"):  # the invoice, whose codes are those of one of its orders
		lines = get_lines(doc.doctype, source.name, link_field)
		order = pricing.get_discounted_order(SimpleNamespace(items=lines, doctype=doc.doctype), link_field)
		whole = abs(get_borne(lines, link_field, order))
	else:
		link_field, order = link_field or "prevdoc_docname", source.name
		whole = abs(
			get_borne(get_lines("Sales Order" if doc.doctype != "Sales Order" else "Quotation", order))
		)
		codes = whole * min(codes / discount, 1) if discount else 0
	part = get_borne(doc.items, link_field, order) / whole if whole else 0
	doc.custom_code_order_discount = flt(codes * part, 2)
	given = {}
	for row in get_allocations(source):
		key = pricing.get_allocation_key(row)
		given[key] = given.get(key, 0) + abs(flt(row["amount"]))
	return [flt(given.get(pricing.get_allocation_key(row), 0) * part, 2) for row in order_rows]


def get_package_source(invoice):
	"""An invoice of packages takes of the codes what they took, while their orders are billed by packages alone: one that
	held another order too had the whole code, the others nothing."""
	lines = [item for item in invoice.items if item.get("delivery_note") or item.get("sales_order")]
	packages = list({item.get("delivery_note") for item in lines})
	if not packages or invoice.doctype != "Sales Invoice" or invoice.get("is_return") or not all(packages):
		return None
	orders = list({item.sales_order for item in lines if item.get("sales_order")})
	billed_alone = {"sales_order": ["in", orders], "docstatus": 1, "delivery_note": ["is", "not set"]}
	if has_borne_lines("Delivery Note", ["in", packages]) or frappe.get_all(
		"Sales Invoice Item", billed_alone, limit=1
	):
		return None
	notes = frappe.get_all("Delivery Note", {"name": ["in", packages]}, FIELDS)
	rows = [row for note in notes for row in get_allocations(note) if row["discount_class"] == ORDER]
	if not rows:
		return None
	source = frappe._dict({"total": sum(flt(note.total) for note in notes), ALLOCATIONS_FIELD: rows})
	source.custom_code_order_discount = sum(flt(note.custom_code_order_discount) for note in notes)
	siblings = get_siblings(invoice, "delivery_note", packages)
	return source, siblings, sum(flt(item.amount) for item in lines)


def get_siblings(doc, link_field: str, sources: list[str]) -> list:
	"""The other documents made from the same, credit notes too, each with the worth of its lines from there. One with
	lines of another package too counts for what those of ours bore."""
	filters = {link_field: ["in", sources], "docstatus": 1, "parenttype": doc.doctype}
	totals = {}
	for line in frappe.get_all(f"{doc.doctype} Item", filters, ["parent", "amount"]):
		if line.parent != doc.name:
			totals[line.parent] = totals.get(line.parent, 0) + flt(line.amount)
	siblings = frappe.get_all(doc.doctype, {"name": ["in", list(totals)]}, FIELDS) if totals else []
	for sibling in siblings:
		sibling.total = totals[sibling.name]
	if link_field != "delivery_note":
		return siblings
	order_field = pricing.ORDER_LINK_FIELDS[doc.doctype]
	for sibling in siblings:
		lines = [
			line
			for line in get_lines(doc.doctype, sibling.name, link_field, order_field)
			if line.get(link_field)
		]
		if all(line.get(link_field) in sources for line in lines):
			continue
		with_code = pricing.get_discounted_order(
			SimpleNamespace(items=lines, doctype=doc.doctype), order_field
		)
		of_code = get_part(lines, link_field, sources, order_field, with_code)
		sibling.discount_amount = flt(flt(sibling.discount_amount) * get_part(lines, link_field, sources), 2)
		sibling.custom_code_order_discount = flt(flt(sibling.custom_code_order_discount) * of_code, 2)
		sibling[ALLOCATIONS_FIELD] = [
			{**row, "amount": flt(flt(row["amount"]) * of_code, 2)} for row in get_allocations(sibling)
		]
	return siblings


def get_part(lines, link_field: str, sources: list[str], order_field=None, order=None) -> float:
	"""What the lines of these sources bear of the discount, among all the lines or those of one order."""
	lines = [line for line in lines if not order_field or line.get(order_field) == order]
	whole = get_borne(lines)
	return get_borne([line for line in lines if line.get(link_field) in sources]) / whole if whole else 0


def leave_the_others_discount(credit_note, by_the_shop: bool = False) -> bool:
	"""The goods given back are of an order without a discount: the invoice's, borne by the lines of another order alone,
	was spread on them. 95 was credited for goods paid 100. `by_the_shop`: nobody typed anything on this note."""
	if not credit_note.get("is_return") or not credit_note.get("return_against"):
		return False
	if any(flt(item.get(BORNE_BY_UNIT)) for item in credit_note.items):
		return False
	if not has_borne_lines(credit_note.doctype, credit_note.return_against):
		return False
	# The form takes the discounts off the lines when somebody types another one: what was sold says which bore none.
	sold = [item.get(SOLD_LINE.get(credit_note.doctype)) for item in credit_note.items if flt(item.qty)]
	if not all(sold) or has_borne_lines(credit_note.doctype, credit_note.return_against, sold):
		return False
	if credit_note.is_new() and (by_the_shop or is_the_others(credit_note)):  # later, ERPNext clears it
		credit_note.discount_amount = 0
		credit_note.calculate_taxes_and_totals()
	credit_note.custom_code_order_discount = 0
	return True


def is_the_others(credit_note) -> bool:
	"""The discount of the sale, and not one somebody typed."""
	from commera.orders.copied_discount import is_copied

	sale = frappe.db.get_value(
		credit_note.doctype, credit_note.return_against, ["name", "discount_amount"], as_dict=True
	)
	return is_copied(credit_note, sale, within=0.05)  # ERPNext rounds what is left on each line


def has_borne_lines(doctype: str, parent, lines: list[str] | None = None) -> bool:
	line = f"{doctype} Item"
	if not frappe.get_meta(line).has_field(BORNE_BY_UNIT):
		return False
	among = {"name": ["in", lines]} if lines else {}
	return bool(frappe.db.exists(line, {"parent": parent, BORNE_BY_UNIT: ["!=", 0], **among}))


def count_as(doc, source, amount: float) -> float:
	"""What the codes take, tax included, as this document counts its own discount: ERPNext leaves the tax out where
	several orders meet, and so does a discount of the net total."""
	if not amount:
		return amount
	# The order of a cart counts as the cart did, until its goods are changed at the desk: they may have another rate.
	if not source or (doc.doctype == "Sales Order" and abs(flt(doc.total) - flt(source[0].total)) > 0.005):
		return count_without_tax(doc, amount)
	source, siblings, doc_total = source
	is_net, source_is_net = (
		doc.get("apply_discount_on") == "Net Total",
		source.apply_discount_on == "Net Total",
	)
	if source_is_net and not is_net:
		return amount  # the form's box was changed: this total has the tax in it
	if doc.get("is_return") or source_is_net:
		whole, counted = get_codes_given(source), flt(source.custom_code_order_discount)
	elif is_net and doc.doctype in pricing.ORDER_LINK_FIELDS:
		whole, counted, siblings = (
			flt(source.discount_amount),
			get_borne(get_lines("Sales Order", source.name)),
			None,
		)
	else:  # the discount of the net total came after the cart, or the box was changed
		return count_without_tax(doc, amount)
	if not (whole and counted):
		return amount
	share = flt(amount * abs(counted / whole), doc.precision("discount_amount"))
	return share if siblings is None else complete(source, siblings, doc_total, share)


def complete(source, siblings: list, doc_total: float, share: float) -> float:
	"""The document that completes its source takes what the others left, so that the parts add up to the cent."""
	covered = abs(doc_total) + abs(sum(flt(sibling.total) for sibling in siblings))
	if covered < abs(flt(source.total)) - 0.005:
		return share
	taken = abs(sum(flt(sibling.custom_code_order_discount) for sibling in siblings))
	left = flt(abs(flt(source.custom_code_order_discount)) - taken, 2)
	# Further away, the others are not counted as the source is (a box changed on one of them).
	return copysign(left, share) if abs(left - abs(share)) <= 0.01 * (len(siblings) + 1) + 0.001 else share


def count_without_tax(doc, amount: float) -> float:
	"""A sum that codes say, as the discount of this document counts it: never more than the goods still cost."""
	if (worth := get_worth_without_tax(doc)) == 1:
		return amount
	left = min(abs(amount) * worth, abs(flt(doc.net_total)))
	return copysign(flt(left, doc.precision("discount_amount")), amount)


def get_worth_without_tax(doc) -> float:
	"""What a franc of the prices is worth in the discount of a document: less than one where the prices hold their tax and
	the discount is of the net total. ERPNext spreads that one over the goods by their net amounts."""
	if doc.get("apply_discount_on") != "Net Total" or not pricing.has_inclusive_tax(doc):
		return 1
	net_total = flt(doc.net_total) + flt(doc.discount_amount)
	# A tax by the unit (recycling) stays the same whatever the discount.
	by_unit = sum(
		flt(row.tax_amount)
		for row in doc.taxes
		if row.charge_type == "On Item Quantity" and row.included_in_print_rate
	)
	with_tax = flt(doc.total) - by_unit
	return net_total / with_tax if with_tax and net_total else 1


def get_lines(doctype: str, name: str, *fields) -> list:
	filters = {"parent": name, "parenttype": doctype}
	return frappe.get_all(f"{doctype} Item", filters, [BORNE, *filter(None, fields)])


def get_borne(lines, link_field: str | None = None, order: str | None = None) -> float:
	return sum(flt(line.get(BORNE)) for line in lines if not link_field or line.get(link_field) == order)
