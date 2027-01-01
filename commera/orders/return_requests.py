# //// Neoffice — added file (no upstream equivalent)
"""A buyer asks to send goods back or to exchange them, the store answers, the goods come back, the money or the new item
follows. A request holds the units meanwhile (`read_pending_rows`); the return itself is the ERP's own, made by the store."""

import base64
import binascii
from io import BytesIO

import frappe
from frappe import _, _lt
from frappe.utils import add_days, cint, cstr, flt, getdate, now_datetime, strip_html
from PIL import Image, ImageOps, UnidentifiedImageError

from commera.account_papers import read_kept_credit
from commera.checkout.charges import get_charge_lines
from commera.discounts.allocations import get_order_discount_rows
from commera.orders import exchanges
from commera.orders.delivery_dates import read_delivery_dates
from commera.orders.early_discount import count_sent
from commera.orders.exchanges import EXCHANGE, WHEN_BACK
from commera.orders.return_window import get_last_return_date, get_return_period
from commera.shop_notices import in_team_language, ring

DOCTYPE = "Commera Return Request"
LINE = "Commera Return Request Item"
REQUESTED, ACCEPTED, REFUSED, CANCELLED, RECEIVED = (
	"Requested",
	"Accepted",
	"Refused",
	"Cancelled",
	"Received",
)
OPEN = (REQUESTED, ACCEPTED)
SWITCH = "custom_online_returns_off"
LABEL_FIELD = "custom_return_label"  # the store pays
BUYER_LABEL_FIELD = "custom_buyer_return_label"  # the buyer pays, at the counter
LEAVES_FIELD = "custom_exchange_leaves"
NOT_IN_STORE = "custom_no_return_in_store"

REFUND = "Refund"
SHOP, CUSTOMER = "Shop", "Customer"  # who pays the way back
NO_LABEL, SWISS_POST, OWN_LABEL = "None", "Swiss Post", "Own label"
LABEL_KEYS = {SWISS_POST: "swiss_post", OWN_LABEL: "own", NO_LABEL: "none"}  # as the pages read them
# What a reason offers, as the row says it: as the pages read it.
OFFERS_FIELD, PAID_BY_FIELD = "custom_offers", "custom_paid_by"
BOTH = "Exchange or refund"
OFFERS = {BOTH: ["exchange", "refund"], EXCHANGE: ["exchange"], REFUND: ["refund"]}

# Offered to a store that wrote none of its own; kept in English and shown in the reader's language.
DEFAULT_REASONS = (
	_lt("Damaged on arrival"),
	_lt("Wrong size"),
	_lt("Not as described"),
	_lt("Changed my mind"),
)
# {reason: what it offers, who pays the way back}. A reason the store writes itself starts as a refund the buyer pays for.
DEFAULT_RULES = {
	"Damaged on arrival": (BOTH, SHOP),
	"Wrong size": (BOTH, CUSTOMER),
	"Not as described": (BOTH, SHOP),
	"Changed my mind": (REFUND, CUSTOMER),
}
DAYS_TO_SEND = 14  # an answer given late leaves as many to put the parcel in the post
MAX_WORD = 1000
MAX_PHOTOS = 4
MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_PHOTO_PIXELS = 50_000_000
PHOTO_SIDE = 1600
PHOTO_FORMATS = ("JPEG", "PNG", "WEBP")
CENT = 0.005


def takes_requests() -> bool:
	"""Off until the store has chosen how long goods may come back, and when it turned the button off."""
	settings = frappe.get_cached_doc("Commera Settings")
	return get_return_period() > 0 and not cint(settings.get(SWITCH))


def takes_items_in_store() -> bool:
	return not cint(frappe.get_cached_doc("Commera Settings").get(NOT_IN_STORE))


def get_reasons() -> list[dict]:
	rows = frappe.get_cached_doc("Commera Settings").reason_for_return
	return [
		{
			"name": row.name,
			"label": _(row.display_name),
			"offers": OFFERS.get(row.get(OFFERS_FIELD)) or OFFERS[REFUND],
			"paid_by": "shop" if row.get(PAID_BY_FIELD) == SHOP else "customer",
		}
		for row in rows
	]


def get_rules(reason: str) -> dict:
	"""What a new reason is written with."""
	offers, paid_by = DEFAULT_RULES.get(reason, (REFUND, CUSTOMER))
	return {OFFERS_FIELD: offers, PAID_BY_FIELD: paid_by}


def describe_options(order_name: str, item_codes: list[str]) -> dict:
	"""What the buyer reads beside the reasons: what each item can be exchanged for and gives back, and the way back."""
	from commera.orders.return_papers import get_in_store_address
	from commera.orders.return_sheet import find_prepaid_items

	order = frappe.get_doc("Sales Order", order_name)
	worth, refunds = get_unit_refunds(order), {}
	for row in order.items:
		# Whole: the page multiplies it, then rounds it once, as estimate_refund does.
		refunds.setdefault(cstr(row.item_code), flt(worth[row.name], 6))
	is_offered = any("exchange" in reason["offers"] for reason in get_reasons())
	may_exchange = is_offered and item_codes and exchanges.may_exchange(order)
	prepaid = find_prepaid_items(order_name, item_codes)
	return {
		"refund_method": get_refund_method(order),
		"exchange": exchanges.read_choices(item_codes) if may_exchange else {},
		"refunds": refunds,
		"coin": exchanges.read_coin(order),
		"reasons": get_reasons(),
		"prepaid": prepaid,
		"return_label": LABEL_KEYS[SWISS_POST if prepaid else get_label_kind(SHOP)],
		"buyer_label": LABEL_KEYS[get_label_kind(CUSTOMER)],
		"in_store": get_in_store_address(),
	}


def get_refund_method(order) -> str | None:
	"""How the money goes back by itself: the provider it came by. Any other way is between the store and its buyer."""
	from commera.orders.desk_returns import is_provider
	from commera.orders.payments import describe_payment_method, read_paid_orders

	mode = order.get("custom_ecommerce_payment_mode")
	paid = read_paid_orders([order.name]).get(cstr(order.name))
	return describe_payment_method(mode) if paid and paid.received and is_provider(mode) else None


def add_first_reasons(settings) -> bool:
	"""Those a store that has a delay and no reason starts with, in English: each reader sees them in their own language."""
	if not cint(settings.return_period) or settings.reason_for_return:
		return False
	settings.set(
		"reason_for_return",
		[{"display_name": reason.msg, **get_rules(reason.msg)} for reason in DEFAULT_REASONS],
	)
	return True


def keep_reasons_with_the_delay(doc, method=None):
	"""Commera Settings validate: a first delay brings them wherever it is typed; a list emptied later stays empty."""
	for row in doc.reason_for_return:
		row.display_name = clean_reason(row.display_name)
	before = doc.get_doc_before_save()
	if not cint(before and before.return_period):
		add_first_reasons(doc)


def clean_reason(label) -> str:
	"""A reason is words: the ERP cleans a name that holds a tag as if it were a page, and « & » became « &amp; »."""
	return " ".join(strip_html(cstr(label)).split())[:140].strip()


def was_closed(request) -> bool:
	"""Accepted, then refused: nothing came back, only a part did, or what came back was worn. The store's words say which. Only
	what was accepted has a last day to be sent back."""
	return request.status == REFUSED and bool(request.get("send_back_by"))


# ---- what the buyer does ----


def create_requests(
	order_name: str, items: list | str, word: str | None = None, photos: list | None = None
) -> list[str]:
	"""One request per parcel, as the ERP takes goods back parcel by parcel, and per answer: an exchange and a refund end
	differently, and one label is paid by one side. The caller has checked whose order it is."""
	from commera.orders.neo_returns import allocate_return
	from commera.orders.return_sheet import find_prepaid_parcels

	if not takes_requests():
		frappe.throw(_("This store takes no online returns. Contact the store."))
	allocations = allocate_return(order_name, items)
	# A theme copied before the word was asked once sends a comment per item.
	word = word or "\n".join(
		dict.fromkeys(filter(None, (cstr(item.get("comment")).strip() for item in frappe.parse_json(items))))
	)
	reasons, prepaid = get_reasons(), find_prepaid_parcels(order_name)
	pictures = read_photos(photos)
	order = frappe.get_doc("Sales Order", order_name)
	groups = {}
	for delivery_note in sorted(allocations):
		for dn_detail, line in allocations[delivery_note].items():
			reason = find_reason(line, reasons)
			is_free = (
				reason["paid_by"] == "shop" or cstr(delivery_note) in prepaid
			)  # its label is in the parcel
			key = delivery_note, get_wish(line, reason), SHOP if is_free else CUSTOMER
			row = get_request_line(delivery_note, dn_detail, line, reason["label"])
			if key[1] == EXCHANGE:
				row["exchange_item"] = cstr(line.get("exchange_item")) or cstr(line["item_code"])
			groups.setdefault(key, []).append(row)
	if exchanged := [
		row for (_note, wish, _payer), rows in groups.items() if wish == EXCHANGE for row in rows
	]:
		exchanges.require_choice(order, exchanged)
	names = []
	for (delivery_note, wish, paid_by), lines in groups.items():
		request = frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"sales_order": order.name,
				"delivery_note": delivery_note,
				"customer": order.customer,
				"customer_name": order.customer_name,
				"status": REQUESTED,
				"wish": wish,
				"paid_by": paid_by,
				"items": lines,
				"word": strip_html(cstr(word)).strip()[:MAX_WORD] or None,
				"amount": estimate_refund(order, lines),
				"currency": order.currency,
			}
		)
		request.insert(ignore_permissions=True)
		for index, content in enumerate(pictures, start=1):
			save_photo(request, index, content)
		names.append(request.name)
	tell_the_store(order, names, asks_to_exchange=bool(exchanged))
	return names


def find_reason(line: dict, reasons: list[dict]) -> dict:
	"""The store's own reason, by its row or by its words. A store without any takes what is said."""
	said = cstr(line.get("reason")).strip()
	if found := next((row for row in reasons if said in (row["name"], row["label"])), None):
		return found
	if reasons:
		frappe.throw(_("Say why each item comes back."))
	return {"name": said, "label": said, "offers": OFFERS[REFUND], "paid_by": "customer"}


def get_wish(line: dict, reason: dict) -> str:
	if line.get("wish") != "exchange":
		return REFUND
	if "exchange" not in reason["offers"]:
		frappe.throw(_("This store gives the money back for this reason, and exchanges nothing."))
	return EXCHANGE


def get_request_line(delivery_note: str, dn_detail: str, line: dict, reason: str) -> dict:
	sold = frappe.db.get_value(
		"Delivery Note Item",
		{"name": dn_detail, "parent": delivery_note},
		["item_name", "so_detail"],
		as_dict=True,
	)
	return {
		"item_code": line["item_code"],
		"item_name": sold.item_name,
		"qty": flt(line["qty"]),
		"reason": strip_html(reason)[:140] or None,
		"dn_detail": dn_detail,
		"so_detail": sold.so_detail,
	}


def estimate_refund(order, lines: list[dict]) -> float:
	"""What the credit note will say: rounded to the coin when the ERP rounds the order's own total."""
	return exchanges.round_to_the_coin(count_refund(order, lines), order)


def count_refund(order, lines: list) -> float:
	worth = get_unit_refunds(order)
	total = sum(flt(line.get("qty")) * worth.get(line.get("so_detail"), 0) for line in lines)
	return flt(total, order.precision("grand_total"))


def get_unit_refunds(order) -> dict[str, float]:
	"""By order line, what one unit gives back: its share of the order's discount off, and its own tax on top when
	the prices leave it out."""
	subtotal = flt(order.total)
	if subtotal <= 0:
		return {row.name: flt(row.rate) for row in order.items}
	discount = sum(flt(row["amount"]) for row in get_order_discount_rows(order))
	taxes = get_charge_lines(order.taxes, order.shipping_rule, order=order)["taxes"]
	tax = sum(flt(row["amount"]) for row in taxes if not row.get("included"))
	taxed = {row.name: flt(row.amount) * get_line_tax_rate(row, order.taxes) for row in order.items}
	base = sum(taxed.values())
	worth = {}
	for row in order.items:
		share = flt(row.amount) / subtotal
		amount = flt(row.amount) - discount * share + tax * (taxed[row.name] / base if base else share)
		worth[row.name] = max(amount, 0.0) / (flt(row.qty) or 1)
	return worth


def get_line_tax_rate(row, taxes) -> float:
	own = frappe.parse_json(row.item_tax_rate or "{}")
	return sum(
		flt(own.get(tax.account_head, tax.rate))
		for tax in taxes
		if tax.charge_type == "On Net Total" and not cint(tax.included_in_print_rate)
	)


def read_photos(photos: list | None) -> list[bytes]:
	photos = frappe.parse_json(photos) or []
	if not isinstance(photos, list) or len(photos) > MAX_PHOTOS:
		frappe.throw(_("Send up to {0} photos.").format(MAX_PHOTOS))
	return [read_photo(cstr(photo)) for photo in photos]


def read_photo(data_url: str) -> bytes:
	"""The photo drawn again as a JPEG: whatever else the file carried (its place, a script) is left behind."""
	header, _comma, body = data_url.partition(",")
	if not header.startswith("data:image/") or len(body) > MAX_PHOTO_BYTES * 4 / 3 + 4:
		refuse_photo()
	try:
		content = base64.b64decode(body, validate=True)
		with Image.open(BytesIO(content), formats=PHOTO_FORMATS) as picture:
			if picture.width * picture.height > MAX_PHOTO_PIXELS:
				refuse_photo()
			drawn = ImageOps.exif_transpose(picture).convert("RGB")
	except (
		binascii.Error,
		UnidentifiedImageError,
		Image.DecompressionBombError,
		OSError,
		SyntaxError,
		ValueError,
	):
		refuse_photo()
	drawn.thumbnail((PHOTO_SIDE, PHOTO_SIDE))
	out = BytesIO()
	drawn.save(out, "JPEG", quality=82, optimize=True)
	return out.getvalue()


def refuse_photo():
	frappe.throw(_("This photo cannot be read. Send a JPEG or PNG picture, 8 MB at most."))


def save_photo(request, index: int, content: bytes):
	"""Private, and the buyer's own: Frappe hands it to its owner and to whoever reads the request, nobody else."""
	frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{request.name}-{index}.jpg",
			"attached_to_doctype": DOCTYPE,
			"attached_to_name": request.name,
			"is_private": 1,
			"content": content,
		}
	).insert(ignore_permissions=True)


def cancel_request(name: str, order_name: str):
	"""The buyer changes their mind before the goods are back. The caller has checked whose order it is."""
	request = lock_request(name)
	if request.sales_order != order_name:
		frappe.throw(_("Return {0} not found").format(name), frappe.DoesNotExistError)
	if request.status not in OPEN:
		frappe.throw(_("This return can no longer be cancelled."))
	if request.exchange_order and exchanges.get_hold(request.exchange_order):
		frappe.throw(_("The new item is being prepared: this exchange can no longer be cancelled."))
	exchanges.drop_order(request)
	request.status = CANCELLED
	request.save(ignore_permissions=True)


# ---- what the store answers ----


def answer_request(
	name: str,
	accepted: bool,
	answer: str | None = None,
	wish: str | None = None,
	paid_by: str | None = None,
	label_kind: str | None = None,
):
	"""`wish`, `paid_by`, `label_kind`: what the store offers instead of what was asked. The caller has checked that this account
	may answer."""
	request = lock_request(name)
	if accepted and wish == REFUND and request.wish == EXCHANGE and request.status in (ACCEPTED, RECEIVED):
		return refund_instead(request, answer)
	# An accepted return whose goods never come may still be refused, or the order would wait for ever.
	if request.status != REQUESTED and (accepted or request.status != ACCEPTED):
		frappe.throw(_("This request has already been answered or cancelled."))
	order = frappe.get_doc("Sales Order", request.sales_order)
	request.answer = strip_html(cstr(answer)).strip()[:MAX_WORD] or None
	request.answered_on = now_datetime()
	request.answered_by = frappe.session.user
	if accepted:
		accept(request, order, wish, paid_by, label_kind)
	else:
		exchanges.drop_order(request, may_stand=True)
	request.status = ACCEPTED if accepted else REFUSED
	request.save(ignore_permissions=True)
	if accepted:
		prepare_the_paper(request)
	tell_the_buyer(request, order)
	return request


def refund_instead(request, answer: str | None = None):
	"""An accepted exchange given up for the money: the way back and its paper stay what they were. Once the first item is back,
	also when the new one has left: its buyer then owes that one."""
	if request.exchange_order and exchanges.is_paid_by_its_note(request):
		frappe.throw(_("The credit note has paid for the new item: this exchange is over."))
	exchanges.drop_order(request, may_stand=request.status == RECEIVED)
	request.wish = REFUND
	for row in request.items:
		row.exchange_item = None
	request.answer = strip_html(cstr(answer)).strip()[:MAX_WORD] or request.answer
	request.save(ignore_permissions=True)
	if request.status == ACCEPTED:  # else the goods are back, and the money says it
		tell_the_buyer(request, frappe.get_doc("Sales Order", request.sales_order))
	return request


def tell_the_buyer(request, order):
	from commera.emails.notifications import get_order_recipient, send_order_email

	if recipient := get_order_recipient(order):
		email = "return_refused" if request.status == REFUSED else "return_accepted"
		send_order_email(email, order, [recipient], {"return_request": request.name})


def accept(request, order, wish: str | None, paid_by: str | None, label_kind: str | None):
	settings = frappe.get_cached_doc("Commera Settings")
	request.wish = wish or request.wish or REFUND
	request.paid_by = paid_by or request.paid_by or CUSTOMER
	request.label_kind = choose_label_kind(request, request.paid_by, label_kind)
	request.send_back_by = get_last_day_to_send(request)
	if request.wish != EXCHANGE:
		for row in request.items:
			row.exchange_item = None
		return
	if not exchanges.may_exchange(order):
		frappe.throw(_("An order paid with points or a gift card is refunded, not exchanged."))
	request.exchange_leaves = settings.get(LEAVES_FIELD) or WHEN_BACK
	request.exchange_order = exchanges.open_order(request, order, count_refund(order, request.items)).name


def choose_label_kind(request, paid_by: str, wanted: str | None = None) -> str:
	"""The label that left with the parcel goes first, whatever the settings became since: its buyer holds it."""
	from commera.orders.return_sheet import find_packed

	packed = find_packed(request, paid_by)
	if packed and wanted in (None, "", packed[0]):
		return packed[0]
	return get_label_kind(paid_by, wanted)


def get_label_kind(paid_by: str, wanted: str | None = None) -> str:
	"""The label of a way back, by who pays it. A buyer who pays gets the one to pay at the counter, else the slip."""
	from commera.orders.return_papers import get_label_choices

	field = LABEL_FIELD if paid_by == SHOP else BUYER_LABEL_FIELD
	kind = wanted or frappe.get_cached_doc("Commera Settings").get(field) or NO_LABEL
	return kind if kind in get_label_choices(paid_by) else NO_LABEL


def get_last_day_to_send(request):
	"""The last day of the return, or two weeks after a late answer."""
	from commera.orders.neo_returns import add_arrivals

	names = {request.delivery_note}
	# As the page told its buyer: a parcel nobody says delivered has a day too.
	delivered = add_arrivals(request.sales_order, names, read_delivery_dates(request.sales_order, [*names]))
	last = get_last_return_date(delivered.get(cstr(request.delivery_note)), get_return_period())
	return max(filter(None, (last, getdate(add_days(request.answered_on, DAYS_TO_SEND)))))


def prepare_the_paper(request):
	"""The label, or the slip. Swiss Post saying no does not undo the answer: the merchant reads why, the buyer gets the slip."""
	from commera.orders import return_papers

	try:
		return_papers.prepare(request)
	except return_papers.LabelRefused as refused:
		request.db_set({"label_kind": NO_LABEL, "label_error": strip_html(cstr(refused))})


def lock_request(name: str):
	if not frappe.db.get_value(DOCTYPE, name, "name", for_update=True):
		frappe.throw(_("Return {0} not found").format(name), frappe.DoesNotExistError)
	return frappe.get_doc(DOCTYPE, name)


# ---- what the ERP's own documents say ----


def follow_return_note(return_note, method=None, credit_notes: list[str] | None = None):
	"""The goods are back: the open requests of that parcel whose lines are on the return note are received."""
	if not return_note.is_return or not return_note.return_against:
		return
	back = exchanges.add_up((row.dn_detail, abs(flt(row.qty))) for row in return_note.items if row.dn_detail)
	waiting = frappe.get_all(
		DOCTYPE,
		{"delivery_note": return_note.return_against, "status": ["in", OPEN]},
		["name", "wish", "status"],
		order_by="creation asc",
	)
	# The accepted exchanges first: the credit note pays them before anything is given back (exchanges.find).
	for row in sorted(waiting, key=lambda row: (row.wish, row.status) != (EXCHANGE, ACCEPTED)):
		request = lock_request(row.name)
		asked = exchanges.add_up((line.dn_detail, line.qty) for line in request.items)
		if request.status not in OPEN or not exchanges.is_among(asked, back):
			continue
		back = exchanges.use_up(back, asked)
		request.status = RECEIVED
		request.received_on = now_datetime()
		request.return_delivery_note = return_note.name
		request.credit_note = next(iter(credit_notes or ()), None)
		request.save(ignore_permissions=True)


def forget_return_note(return_note, method=None):
	"""A cancelled return note: the goods did not come back after all, the request waits for them again."""
	for name in frappe.get_all(DOCTYPE, {"return_delivery_note": return_note.name}, pluck="name"):
		request = lock_request(name)
		request.update(
			{"status": ACCEPTED, "received_on": None, "return_delivery_note": None, "credit_note": None}
		)
		request.save(ignore_permissions=True)


def follow_customer_return(record, method=None):
	"""The returns window of the desk writes the credit note itself, sometimes later: its record names it."""
	if record.get("credit_note") and record.get("return_document"):
		frappe.db.set_value(
			DOCTYPE,
			{"return_delivery_note": record.return_document},
			"credit_note",
			record.credit_note,
		)


# ---- what is read ----


def read_pending_rows(order_name: str) -> list[dict]:
	"""The open requests' units, shaped like the lines of a draft return note (orders/returns.py)."""
	request, line = frappe.qb.DocType(DOCTYPE), frappe.qb.DocType(LINE)
	rows = (
		frappe.qb.from_(line)
		.join(request)
		.on(request.name == line.parent)
		.select(line.name, line.parent, line.item_code, line.qty, line.so_detail, line.dn_detail)
		.where(request.sales_order == order_name)
		.where(request.status.isin(OPEN))
	).run(as_dict=True)
	return [
		frappe._dict(
			row,
			qty=-flt(row.qty),
			docstatus=0,
			rate=0,
			uom=None,
			last_return_date=None,
			return_request=row.parent,
		)
		for row in rows
	]


def read_requests(order_names: list[str]) -> list[dict]:
	"""Every request of these orders, newest first, with its lines, its photos and where the money stands."""
	if not order_names:
		return []
	requests = frappe.get_all(
		DOCTYPE,
		filters={"sales_order": ["in", order_names]},
		fields=["*"],
		order_by="creation desc",
	)
	names = [request.name for request in requests]
	lines, photos = {}, {}
	if names:
		for row in frappe.get_all(
			LINE,
			filters={"parent": ["in", names], "parenttype": DOCTYPE},
			fields=[
				*("parent", "item_code", "item_name", "qty", "reason", "dn_detail", "so_detail"),
				"exchange_item",
			],
			order_by="idx asc",
		):
			lines.setdefault(row.parent, []).append(row)
		photos = read_photo_urls(names)
	for request in requests:
		request["lines"] = lines.get(request.name, [])
		request["photos"] = photos.get(request.name, [])
		request["money"] = read_money(request)
	told = exchanges.describe(requests)
	for request in requests:
		request["exchange"] = told.get(request.name)
	return requests


def read_photo_urls(names: list[str]) -> dict[str, list[str]]:
	"""{request: the photos its buyer sent, in their order}."""
	photos = {}
	for row in frappe.get_all(
		"File",
		filters={
			"attached_to_doctype": DOCTYPE,
			"attached_to_name": ["in", names],
			"file_name": ["like", "%.jpg"],  # the return label is a file of the request too
		},
		fields=["attached_to_name", "file_url"],
		order_by="file_name asc",
	):
		photos.setdefault(row.attached_to_name, []).append(row.file_url)
	return photos


def read_money(request) -> dict:
	"""The credit note of a received return, and what was paid back on it."""
	money = {
		"credit_note": None,
		"amount": flt(request.amount),
		"refunded": 0.0,
		"owed": 0.0,
		"kept": False,
		"refunded_on": None,
		"method": None,
	}
	if not request.credit_note:
		return money
	credit = frappe.db.get_value(
		"Sales Invoice",
		request.credit_note,
		["docstatus", "grand_total", "rounded_total", "outstanding_amount", "currency"],
		as_dict=True,
	)
	if not credit or credit.docstatus != 1:
		return money
	reference = frappe.qb.DocType("Payment Entry Reference")
	entry = frappe.qb.DocType("Payment Entry")
	payments = (
		frappe.qb.from_(reference)
		.join(entry)
		.on(entry.name == reference.parent)
		.select(reference.allocated_amount, entry.posting_date, entry.mode_of_payment)
		.select(entry.received_amount, entry.total_allocated_amount)
		.where(reference.reference_doctype == "Sales Invoice")
		.where(reference.reference_name == request.credit_note)
		.where(entry.docstatus == 1)
		.orderby(entry.posting_date)
	).run(as_dict=True)
	refunded = sum(count_sent(row, row.allocated_amount) for row in payments)
	return {
		"credit_note": request.credit_note,
		"amount": abs(flt(credit.rounded_total) or flt(credit.grand_total)),
		"refunded": refunded,
		"owed": max(-flt(credit.outstanding_amount), 0.0),
		"kept": flt(credit.outstanding_amount) < -CENT and bool(read_kept_credit([request.credit_note])),
		"refunded_on": payments[-1].posting_date if payments else None,
		"method": payments[-1].mode_of_payment if payments else None,
		# Nothing left to pay back though nothing was paid: it came off what the buyer still owed.
		"settled": abs(flt(credit.outstanding_amount)) < CENT and refunded < CENT,
	}


@in_team_language()
def tell_the_store(order, names: list[str], asks_to_exchange: bool = False):
	"""The bell of whoever runs the shop, as for a late payment."""
	subject = (
		_("{0} asks to exchange an item of order {1}")
		if asks_to_exchange
		else _("{0} asks to return an item of order {1}")
	)
	ring(DOCTYPE, names[0], subject.format(order.customer_name or order.customer, order.name))
