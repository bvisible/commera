# //// Neoffice — added file (no upstream equivalent)
"""The sheet a store slips into each parcel: how to try, how to send back, and the return label to peel off or cut out. The label
is made once, before the parcel leaves; its number stays on the delivery note, and a parcel that comes back is found by it."""

from io import BytesIO
from urllib.parse import urlencode, urljoin

import frappe
from frappe import _, _lt
from frappe.query_builder.functions import Coalesce, Max
from frappe.translate import print_language
from frappe.utils import add_days, cint, cstr, flt, get_url, now_datetime, strip_html

from commera import shop
from commera.localization import StorefrontLanguages
from commera.localization.street import get_address_lines
from commera.orders import exchanges, return_papers
from commera.orders.access import get_order_email_origin
from commera.orders.delivery_dates import NOTE_FIELDS, get_dispatch_time, read_delivery_dates
from commera.orders.neo_lifecycle import is_pickup
from commera.orders.packages import read_package_shipments
from commera.orders.return_requests import (
	ACCEPTED,
	BUYER_LABEL_FIELD,
	CANCELLED,
	CUSTOMER,
	DEFAULT_RULES,
	DOCTYPE,
	LABEL_FIELD,
	NO_LABEL,
	OWN_LABEL,
	RECEIVED,
	REQUESTED,
	SHOP,
	SWISS_POST,
	get_label_kind,
	get_reasons,
	takes_requests,
)
from commera.orders.return_window import get_last_return_date, get_return_period
from commera.sdk import STORE_ORDER_TYPE
from commera.shipping import swiss_post

NOTE = "Delivery Note"
SHEET_FIELD = "custom_return_sheet"
PAYER_FIELD = "custom_return_sheet_label"  # SHOP, CUSTOMER or NO_LABEL
PAPER_FIELD = "custom_return_sheet_paper"
TIPS_FIELD = "custom_return_sheet_tips"
PEEL_OFF, PLAIN = "Peel-off label", "Plain paper"
# What a delivery note keeps of its label.
NUMBER, PAID_BY, MADE_AT, BACK_AT = (
	"custom_return_label_number",
	"custom_return_label_paid_by",
	"custom_return_label_made_at",
	"custom_return_back_at",
)
SHEET_TEMPLATE = "commera/templates/returns/sheet.html"
FACES = {
	400: "Inter-Regular.woff2",
	500: "Inter-Medium.woff2",
	600: "Inter-SemiBold.woff2",
	700: "Inter-Bold.woff2",
}
MM = 72 / 25.4
LABEL_BOX = (105 * MM, 148 * MM)  # the quarter of an A4 page the label is on, at its bottom right
TIP_ICONS = ("house", "tag", "package")
MAX_TIP_TITLE, MAX_TIP_TEXT = 40, 120
SHORT_TITLE, SHORT_TEXT = 24, 72  # on one line, and on two: beyond them the advices start higher on the page
DAYS_ON_THE_WAY = 7  # a parcel nobody says delivered is taken to have arrived by then, at the latest
NOT_ARRIVED = ("Undelivered", "RTO", "Lost")  # what a carrier says of a parcel its buyer does not hold
DEFAULT_TIPS = (
	(_lt("Try it at home"), _lt("Take your time, on a clean floor.")),
	(_lt("Leave the tags on"), _lt("The item has to come back as new.")),
	(_lt("Keep the box"), _lt("You will need it to send the item back.")),
)


# ---- what the store chose ----


def get_settings():
	return frappe.get_cached_doc("Commera Settings")


def is_on() -> bool:
	return takes_requests() and bool(cint(get_settings().get(SHEET_FIELD)))


def get_label() -> tuple[str | None, str]:
	"""Who pays the label the sheet bears, and which one it is. The sheet has the address alone when the store has no such
	label (any more), or when it pays for every reason: a buyer who follows the steps would pay all the same."""
	payer = get_settings().get(PAYER_FIELD)
	if payer == CUSTOMER and "customer" not in read_payers():
		return None, NO_LABEL
	kind = get_label_kind(payer) if payer in (SHOP, CUSTOMER) else NO_LABEL
	return (payer, kind) if kind != NO_LABEL else (None, NO_LABEL)


def read_payers() -> set[str]:
	"""Who pays the way back, "shop" or "customer", over all the reasons of the store."""
	return {reason["paid_by"] for reason in get_reasons()} or {"customer"}


def is_label_chosen(settings, payer: str) -> bool:
	"""Whether these settings name a label for who pays: one the sheet can bear."""
	field = LABEL_FIELD if payer == SHOP else BUYER_LABEL_FIELD
	return (settings.get(field) or NO_LABEL) != NO_LABEL


def read_tips() -> list[dict]:
	"""The three advices. One the store never wrote is in the language of who reads it."""
	kept = frappe.parse_json(get_settings().get(TIPS_FIELD) or "[]")
	own = kept if isinstance(kept, list) else []
	own = [*own, None, None, None][: len(DEFAULT_TIPS)]
	return [
		{"title": tip["title"], "text": tip["text"]} if tip else {"title": _(title.msg), "text": _(text.msg)}
		for tip, (title, text) in zip(own, DEFAULT_TIPS, strict=True)
	]


def write_tips(settings, tips: list) -> None:
	"""Kept as typed, but for those left as they were given, which stay translated."""
	if not isinstance(tips, list) or len(tips) != len(DEFAULT_TIPS):
		frappe.throw(_("There are {0} tips.").format(len(DEFAULT_TIPS)))
	kept = []
	for tip, (title, text) in zip(tips, DEFAULT_TIPS, strict=True):
		tip = tip if isinstance(tip, dict) else {}
		typed = {
			"title": clean(tip.get("title"))[:MAX_TIP_TITLE],
			"text": clean(tip.get("text"))[:MAX_TIP_TEXT],
		}
		is_given = typed == {"title": _(title.msg), "text": _(text.msg)}
		kept.append(None if is_given or not typed["title"] else typed)
	settings.set(TIPS_FIELD, frappe.as_json(kept, indent=None) if any(kept) else None)


def clean(text) -> str:
	return " ".join(strip_html(cstr(text)).split())


# ---- the parcel, and its label ----


def read_order(note):
	"""The web order a parcel is for, None for any other parcel."""
	names = {cstr(row.against_sales_order) for row in note.items if row.against_sales_order}
	order = frappe.get_doc("Sales Order", names.pop()) if len(names) == 1 else None
	return order if order and order.order_type == STORE_ORDER_TYPE else None


def goes_with(note, order) -> bool:
	"""Whether this parcel takes a sheet: one that is posted, by a store its buyers send goods back to."""
	return is_on() and bool(order) and not is_pickup(order) and not cint(note.is_return)


def prepare(name: str, may_order: bool = True) -> tuple[str, str] | None:
	"""The label the sheet of a parcel needs before it is drawn. Gives back (its order, why there is no label): the sheet then
	bears the address alone. Who may not order a label takes away one of before, which would be good again once the parcel has
	left."""
	note = frappe.get_doc(NOTE, name)
	order = read_order(note)
	if not goes_with(note, order):
		return None
	if not may_order:
		is_missing = get_label()[0] and not stands(note)
		if note.get(MADE_AT) and not stands(note):
			drop_label(note)
		return (order.name, _("You may not make the label of this parcel.")) if is_missing else None
	try:
		make_label(note)
	except return_papers.LabelRefused as refused:
		return order.name, strip_html(cstr(refused))
	return None


def make_label(note) -> None:
	"""Once per parcel. A parcel that has left keeps the label it left with; one still here follows the store's choice, also when
	that is to give none any more, or one that is refused: a sheet never says « free » by a label of before."""
	payer, kind = get_label()
	kept = read_kept(note.name, for_update=True)
	if stands(kept):
		return
	if kept[MADE_AT]:
		drop_label(note)
	if not payer:
		return
	if kind == OWN_LABEL:
		content, number = return_papers.read_own_label(), None
	else:
		parcel = return_papers.read_parcel(frappe._dict(delivery_note=note.name))
		content, number = return_papers.order_label(note.name, parcel, payer)
	read_page(content)
	return_papers.attach_label(NOTE, note.name, NUMBER, content)
	note.db_set({NUMBER: number, PAID_BY: payer, MADE_AT: now_datetime()}, update_modified=False)


def read_kept(name: str, for_update: bool = False) -> dict:
	fields = [MADE_AT, PAID_BY, NUMBER, "docstatus"]
	return frappe.db.get_value(NOTE, name, fields, as_dict=True, for_update=for_update)


def stands(kept) -> bool:
	"""Whether a parcel has a label its sheet may bear: the one it left with, or the one the store gives now."""
	payer, kind = get_label()
	is_the_choice = kept.get(PAID_BY) == payer and bool(kept.get(NUMBER)) == (kind == SWISS_POST)
	return bool(kept.get(MADE_AT)) and (kept.docstatus == 1 or is_the_choice)


def drop_label(note) -> None:
	for old in frappe.get_all("File", get_label_filters(note.name), pluck="name"):
		frappe.delete_doc("File", old, ignore_permissions=True)
	note.db_set({NUMBER: None, PAID_BY: None, MADE_AT: None}, update_modified=False)


def get_label_filters(name: str) -> dict:
	return {"attached_to_doctype": NOTE, "attached_to_name": name, "attached_to_field": NUMBER}


def read_label(name: str) -> bytes | None:
	file = frappe.db.get_value("File", get_label_filters(name), "name")
	return return_papers.read_file(file) if file else None


def find_packed_label(request, kind: str) -> tuple[bytes, str | None] | None:
	"""The label of that kind that left with the parcel, and its number. Read under a lock: two requests of one parcel do not
	both take it."""
	packed = find_packed(request, request.get("paid_by"), for_update=True)
	content = packed and packed[0] == kind and read_label(request.get("delivery_note"))
	return (content, packed[1]) if content else None


def find_packed(request, paid_by: str | None, for_update: bool = False) -> tuple[str, str | None] | None:
	"""(its kind, its number) of the label that left with the parcel, for the first return of it that side pays: its buyer holds it
	already. The store's own has no number. A label travels once: none after a parcel that is back, or a part of it."""
	name = request.get("delivery_note")
	fields = [NUMBER, PAID_BY, MADE_AT, BACK_AT, "per_returned"]
	kept = name and frappe.db.get_value(NOTE, name, fields, as_dict=True, for_update=for_update)
	if not kept or not kept[MADE_AT] or kept[PAID_BY] != paid_by or kept[BACK_AT] or flt(kept.per_returned):
		return None
	number = kept[NUMBER] or None
	# By the parcel first: a locking read holds every row it goes through, and only that column has an index.
	used = {"delivery_note": name, "name": ["!=", request.name], "status": ["!=", CANCELLED]}
	used |= {"label_number": number} if number else {"label_kind": OWN_LABEL}
	if frappe.db.get_value(DOCTYPE, used, "name", for_update=for_update):
		return None
	return (SWISS_POST if number else OWN_LABEL), number


def find_prepaid_parcels(order_name: str) -> set[str]:
	"""The parcels of this order that left with a label the store pays: sending those back costs their buyer nothing. Once: what
	comes back after that follows the store's reasons."""
	note, line = frappe.qb.DocType(NOTE), frappe.qb.DocType(f"{NOTE} Item")
	rows = (
		frappe.qb.from_(note)
		.join(line)
		.on(line.parent == note.name)
		.select(note.name)
		.where((line.against_sales_order == order_name) & (note.docstatus == 1) & (note.is_return == 0))
		.where((note[PAID_BY] == SHOP) & note[MADE_AT].isnotnull())
		.where(note[BACK_AT].isnull() & (note.per_returned == 0))
		.distinct()
	).run()
	return {cstr(name) for (name,) in rows}


def find_prepaid_items(order_name: str, item_codes: list[str]) -> list[str]:
	"""Those of these items that came in such parcels only: the page then says « free » before the parcel is known."""
	prepaid = find_prepaid_parcels(order_name)
	if not prepaid:
		return []
	sent = {"against_sales_order": order_name, "parenttype": NOTE, "docstatus": 1, "qty": [">", 0]}
	parcels = {}
	for row in frappe.get_all(f"{NOTE} Item", sent, ["parent", "item_code"]):
		parcels.setdefault(cstr(row.item_code), set()).add(cstr(row.parent))
	return [code for code in item_codes if parcels.get(cstr(code)) and parcels[cstr(code)] <= prepaid]


def read_arrivals(order_name: str, names: list[str]) -> dict:
	"""{parcel: when it arrived} of those that nobody says delivered, by a store that slips a sheet into each. Who scans the sheet
	holds the parcel, and few carriers tell: the delay starts today, or a week after the parcel left. Not of one its carrier says
	it could not deliver, or lost."""
	if not names or not is_on():
		return {}
	if is_pickup(frappe.db.get_value("Sales Order", order_name, ["custom_is_store_pickup"], as_dict=True)):
		return {}
	shipments = read_package_shipments(names)
	names = [
		name
		for name in names
		if cstr(shipments.get(cstr(name), {}).get("custom_shipment_status")) not in NOT_ARRIVED
	]
	if not names:
		return {}
	filters = {"name": ["in", names], "docstatus": 1, "is_return": 0, "custom_fulfilment_on_hold": 0}
	return {
		cstr(note.name): min(now_datetime(), add_days(get_dispatch_time(note), DAYS_ON_THE_WAY))
		for note in frappe.get_all(NOTE, filters, NOTE_FIELDS)
	}


# ---- the parcels that came back without a word ----


def find_orders(typed: str | None) -> list[str]:
	"""The orders of a return label, scanned or typed: the one printed with the parcel, or the one of a request."""
	number = swiss_post.read_ident_code(typed)
	if not number:
		return []
	requested = frappe.get_all(DOCTYPE, {"label_number": number}, pluck="sales_order")
	packed = frappe.get_all(
		f"{NOTE} Item",
		{"parent": ["in", frappe.get_all(NOTE, {NUMBER: number}, pluck="name") or [""]]},
		pluck="against_sales_order",
	)
	return sorted({cstr(name) for name in [*requested, *packed] if name})


def note_parcel_back(order_name: str, typed: str, again: bool = False) -> dict:
	"""Writes that the parcel of this label is back: {delivery_note: the parcel written, None when nothing was; is_received: its
	goods are in already; is_left: some of them are not}. Nothing is written of a parcel whose card is on the page, by a request
	that waits for it or by itself. Nor of one already received: its label may be looked up for its order alone. `again` is the
	merchant who says that more of it came back."""
	answer = {"delivery_note": None, "is_received": False, "is_left": False}
	number = swiss_post.read_ident_code(typed)
	if not number or order_name not in find_orders(number):
		return answer
	name = frappe.db.get_value(NOTE, {NUMBER: number, "docstatus": 1}, "name")
	came_by_it = frappe.db.exists(DOCTYPE, {"label_number": number, "status": RECEIVED})
	if not name:
		return answer | {"is_received": bool(came_by_it)}
	kept = frappe.db.get_value(NOTE, name, [BACK_AT, "per_returned"], as_dict=True, for_update=True)
	if flt(kept.per_returned) >= 100:
		return answer | {"is_received": True}
	waited_for = {"delivery_note": name, "status": ["in", [REQUESTED, ACCEPTED]]}
	received_at = kept[BACK_AT] and read_last_reception(name)
	is_waiting = kept[BACK_AT] and not (received_at and received_at >= kept[BACK_AT])
	if is_waiting or frappe.db.exists(DOCTYPE, waited_for):
		return answer
	if (kept[BACK_AT] or came_by_it) and not again:
		return answer | {"is_received": True, "is_left": True}
	frappe.db.set_value(NOTE, name, BACK_AT, now_datetime(), update_modified=False)
	return answer | {"delivery_note": name}


def forget_parcel_back(order_name: str, name: str) -> None:
	"""It is not back after all. What was received of it before stays received: its label looked up says so."""
	if any(parcel["delivery_note"] == name for parcel in read_returned_parcels([order_name])):
		frappe.db.set_value(NOTE, name, BACK_AT, read_last_reception(name), update_modified=False)


def build_receptions_query():
	"""(query, back, when) of the return notes that received goods. One begun before the parcel was noted receives it once it is
	submitted: its stock moves then, and goods kept in no stock have the day it was last written."""
	back, moved = frappe.qb.DocType(NOTE).as_("back"), frappe.qb.DocType("Stock Ledger Entry")
	query = (
		frappe.qb.from_(back)
		.left_join(moved)
		.on((moved.voucher_type == NOTE) & (moved.voucher_no == back.name))
		.where((back.docstatus == 1) & (back.is_return == 1))
	)
	return query, back, Coalesce(moved.creation, back.modified)


def read_last_reception(name: str):
	query, back, when = build_receptions_query()
	return query.select(Max(when)).where(back.return_against == name).run()[0][0]


def build_returned_parcels_query():
	"""(order, delivery note…) of the parcels noted as back that nobody has received since."""
	note, line = frappe.qb.DocType(NOTE), frappe.qb.DocType(f"{NOTE} Item")
	parcel = frappe.qb.DocType(NOTE).as_("parcel")
	receptions, back, when = build_receptions_query()
	received = (
		receptions.join(parcel)
		.on(back.return_against == parcel.name)
		.select(parcel.name)
		.where(when >= parcel[BACK_AT])
	)
	return (
		frappe.qb.from_(note)
		.join(line)
		.on(line.parent == note.name)
		.where((note.docstatus == 1) & note[BACK_AT].isnotnull() & note.name.notin(received))
	), (note, line)


def build_orders_query():
	"""The orders of those parcels, as a subquery."""
	query, (_note, line) = build_returned_parcels_query()
	return query.select(line.against_sales_order)


def read_returned_parcels(order_names: list[str]) -> list[dict]:
	query, (note, line) = build_returned_parcels_query()
	return (
		query.select(line.against_sales_order.as_("order"), note.name.as_("delivery_note"))
		.select(note[NUMBER].as_("number"), note[MADE_AT].as_("printed_on"), note[BACK_AT].as_("back_on"))
		.where(line.against_sales_order.isin(order_names or [""]))
		.distinct()
		.orderby(note[BACK_AT])
	).run(as_dict=True)


# ---- what the order's page shows of all this ----


def describe_order(order, packages: list[dict]) -> dict:
	"""{return_sheet, return_labels: {parcel: its label}, returned_parcels}, for the merchant."""
	from commera.orders.store_returns import may_receive

	names = [package["id"] for package in packages]
	fields = ["name", NUMBER, PAID_BY, MADE_AT, "docstatus"]
	labels = frappe.get_all(NOTE, {"name": ["in", names], MADE_AT: ["is", "set"]}, fields) if names else []
	back = read_returned_parcels([order.name])
	delivered = read_delivery_dates(order.name, [parcel.delivery_note for parcel in back]) if back else {}
	codes = {package["id"]: [line["item_code"] for line in package["lines"]] for package in packages}
	return {
		"return_sheet": is_on() and not is_pickup(order),
		"return_labels": {
			label.name: {
				"number": swiss_post.format_ident_code(label[NUMBER]),
				"paid_by": "shop" if label[PAID_BY] == SHOP else "customer",
			}
			for label in labels
			if stands(label)
		},
		"returned_parcels": [
			describe_parcel(parcel, delivered.get(cstr(parcel.delivery_note)))
			| {
				"in_desk": may_receive(codes.get(cstr(parcel.delivery_note)) or [""]),
				"item_codes": codes.get(cstr(parcel.delivery_note)) or [],
				"first_name": read_first_name(order),
			}
			for parcel in back
		],
	}


def read_first_name(order) -> str | None:
	"""Of the person who ordered: « Write to Nadia »."""
	return order.contact_person and frappe.db.get_value("Contact", order.contact_person, "first_name")


def describe_parcel(parcel: dict, delivered_at) -> dict:
	return {
		"delivery_note": parcel.delivery_note,
		"number": swiss_post.format_ident_code(parcel.number),
		"printed_on": parcel.printed_on,
		"back_on": parcel.back_on,
		"delivered_on": delivered_at,
		"last_return_date": get_last_return_date(delivered_at, get_return_period()),
	}


# ---- the PDF ----


def draw(names: list[str], with_slip: bool = True, with_sheet: bool = True) -> bytes:
	"""The papers of these parcels, in their order: the slip of one, then its sheet."""
	from pypdf import PdfReader, PdfWriter

	pages = PdfWriter()
	for name in names:
		note = frappe.get_doc(NOTE, name)
		order = read_order(note)
		if with_slip:
			pages.append(PdfReader(BytesIO(draw_slip(note, order))))
		if with_sheet and goes_with(note, order):
			pages.append(PdfReader(BytesIO(draw_sheet(note, order))))
	if not pages.pages:
		frappe.throw(_("No return sheet goes with these parcels."))
	return write(pages)


def write(pages) -> bytes:
	out = BytesIO()
	pages.write(out)
	return out.getvalue()


def draw_slip(note, order) -> bytes:
	from commera.orders.print_views import PACKING_SLIP_PRINT_FORMAT

	with print_language(get_language(order)):
		return frappe.get_print(NOTE, note.name, PACKING_SLIP_PRINT_FORMAT, doc=note, as_pdf=True)


def get_language(order) -> str:
	return (order and order.language) or frappe.local.lang


def draw_sheet(note, order) -> bytes:
	"""One A4 page in the buyer's language."""
	kept = read_kept(note.name)
	label = read_label(note.name) if stands(kept) else None
	parcel = return_papers.read_parcel(frappe._dict(delivery_note=note.name))
	home = return_papers.read_address(parcel.address)
	country = home and home.country
	with print_language(get_language(order)):
		page = render(
			order=order.name,
			link=get_return_link(order),
			payer=kept[PAID_BY] if label else None,
			by_post=not label or bool(kept[NUMBER]),
			is_home=country in (None, swiss_post.HOME_COUNTRY),
			may_exchange=exchanges.may_exchange(order),
			address=None
			if label
			else {
				"sender": [*return_papers.name_buyer(home, parcel.customer_name), *get_address_lines(home)]
				if home
				else [cstr(parcel.customer_name)],
				"store": return_papers.get_store_lines(parcel.company, country),
			},
		)
	return lay_label(page, label) if label else page


def get_return_link(order) -> str:
	"""What the code of the sheet opens: the request, on the order. Without the key an emailed link has: a parcel may be a
	present, and a sheet is thrown away. Its buyer signs in first, and nobody else reads anything of it."""
	languages = StorefrontLanguages.load()
	language = languages.find(frappe.local.lang) or languages.default
	query = urlencode({"order_id": order.name, "return": 1})
	origin = get_order_email_origin(order.get(shop.STAMP_FIELD))
	return urljoin(origin, f"/{language.code.lower()}/account/orders/detail?{query}")


def draw_sample(is_trial: bool = False) -> bytes:
	"""The sheet as the settings make it, with no order and no label. `is_trial`: with the frame the label falls in, to hold
	against the store's own paper."""
	payer, kind = get_label()
	return render(
		order="0000",
		link=get_url("/"),
		payer=payer,
		by_post=kind != OWN_LABEL,
		is_home=True,
		may_exchange=True,
		address=None if payer else {"sender": [], "store": return_papers.get_store_lines(get_company())},
		sample="trial" if is_trial else "shown",
	)


def get_company() -> str | None:
	from commera.platform.store_config import get_store_company

	return get_store_company()


def render(
	*,
	order: str,
	link: str,
	payer: str | None,
	by_post: bool,
	is_home: bool,
	may_exchange: bool,
	address: dict | None,
	sample: str | None = None,
) -> bytes:
	"""`by_post`: Swiss Post carries it, not the unknown carrier of the store's own label."""
	from weasyprint import HTML

	from commera.commera_b2b.reseller_catalogues.sheet import make_code
	from commera.commera_loyalty.card_image import get_fetcher, get_font_folder

	is_peeled = get_settings().get(PAPER_FIELD) == PEEL_OFF
	tips = read_tips()
	html = frappe.render_template(
		SHEET_TEMPLATE,
		{
			"language": frappe.local.lang,
			"fonts": {weight: f"file://{get_font_folder()}/{name}" for weight, name in FACES.items()},
			"store": return_papers.get_store_name(),
			"order": order,
			"code": make_code(link),
			"intro": say_intro(may_exchange),
			"tips": [{**tip, "icon": icon} for tip, icon in zip(tips, TIP_ICONS, strict=True)],
			"is_long": any(len(tip["title"]) > SHORT_TITLE or len(tip["text"]) > SHORT_TEXT for tip in tips),
			"steps": say_steps(is_peeled, by_post, is_home),
			"postage": say_postage(payer, by_post, is_home),
			"is_peeled": is_peeled,
			"address": address,
			"sample": sample,
		},
	)
	return HTML(string=html, url_fetcher=get_fetcher()).write_pdf()


def say_intro(may_exchange: bool) -> str:
	period = get_return_period()
	days = _("You have {0} days from the day it arrived.").format(period)
	if period == 1:
		days = _("You have one day from the day it arrived.")
	if may_exchange and any("exchange" in reason["offers"] for reason in get_reasons()):
		return f"{days} {_('Scan this code and choose: an exchange or a refund.')}"
	return f"{days} {_('Scan this code and tell us what comes back.')}"


def say_steps(is_peeled: bool, by_post: bool, is_home: bool) -> list[dict]:
	if not by_post:
		drop = _("Drop the parcel off")
	else:
		drop = _("Drop the parcel off at Swiss Post") if is_home else _("Take the parcel to the post office")
	return [
		{"title": _("Scan the code above"), "text": _("Tell us which item comes back, and why.")},
		{
			"title": _("Put the item back in its box"),
			"text": _("No phone? Circle it on the packing slip and put the slip in the box."),
		},
		{
			"title": _("Peel off the label") if is_peeled else _("Cut out the label"),
			"text": _("Stick it over the old one."),
		},
		{"title": drop, "text": _("Keep the receipt until our email.")},
	]


def say_postage(payer: str | None, by_post: bool, is_home: bool) -> dict:
	"""{title, text, asks, answer}: who pays, and what a buyer does who should not. `payer`: who pays the label of this sheet. The
	store says who pays for each of its reasons: the sheet promises nothing against them, nor a label nobody can make."""
	reasons, payers = get_reasons(), read_payers()
	free = _("Sending it back is free")
	if payer == SHOP:
		return {
			"title": free,
			"text": _("You pay nothing at Swiss Post.") if by_post else _("You pay nothing."),
		}
	our_answer = (
		_("Pay nothing: scan the code, we send you a free label.")
		if get_label_kind(SHOP) != NO_LABEL
		else _("Scan the code first: we pay the postage back to you.")
	)
	if not payer and payers == {"shop"} and may_keep_our_answer(is_home):
		return {"title": free, "text": our_answer}
	ask_first = {
		"title": _("Scan the code before you post it"),
		"text": _("Our answer says who pays the postage."),
	}
	if payer == CUSTOMER and "customer" in payers:
		less = _("{0} less than the usual price, thanks to this label.").format(swiss_post.COUNTER_DISCOUNT)
		said = {"title": _("You pay the postage at the counter"), "text": less}
		if "shop" in payers and not pays_its_mistakes(reasons):
			said["asks"], said["answer"] = ask_first["title"], ask_first["text"]
		elif "shop" in payers:
			said["asks"], said["answer"] = _("Damaged item, or our mistake?"), our_answer
		return said
	if payers == {"customer"}:
		return {"title": _("You pay the postage"), "text": _("At the counter, when you drop the parcel off.")}
	return ask_first


def may_keep_our_answer(is_home: bool) -> bool:
	"""Not when the free label of our answer is Swiss Post's, which makes none abroad, or refused the one of this very sheet."""
	is_refused = get_settings().get(PAYER_FIELD) == SHOP
	return get_label_kind(SHOP) != SWISS_POST or (is_home and not is_refused)


def pays_its_mistakes(reasons: list[dict]) -> bool:
	"""Whether the store pays for each reason of its own that is its fault: damaged on arrival, not as described."""
	faults = {_(words) for words, (_offers, payer) in DEFAULT_RULES.items() if payer == SHOP}
	payers = {reason["paid_by"] for reason in reasons if reason["label"] in faults}
	return payers == {"shop"}


def read_page(content: bytes):
	"""The first page of a label, upright as it is read."""
	from pypdf import PdfReader
	from pypdf.errors import PyPdfError

	try:
		page = PdfReader(BytesIO(content)).pages[0]
		if page.rotation:
			page.transfer_rotation_to_content()
	except (PyPdfError, IndexError, ValueError, KeyError) as error:
		raise return_papers.LabelRefused(_("The PDF of this label cannot be read.")) from error
	return page


def lay_label(sheet: bytes, label: bytes) -> bytes:
	"""The label itself, not a picture of it, on its quarter of the page: Swiss Post's lies down, and is turned to the right."""
	from pypdf import PdfReader, PdfWriter, Transformation

	pages = PdfWriter()
	page = pages.add_page(PdfReader(BytesIO(sheet)).pages[0])
	stamp = read_page(label)
	left, bottom = float(stamp.mediabox.left), float(stamp.mediabox.bottom)
	width, height = float(stamp.mediabox.width), float(stamp.mediabox.height)
	is_lying = width > height
	across, up = (height, width) if is_lying else (width, height)
	scale = min(LABEL_BOX[0] / across, LABEL_BOX[1] / up, 1)
	x = float(page.mediabox.width) - LABEL_BOX[0] + (LABEL_BOX[0] - across * scale) / 2
	y = (LABEL_BOX[1] - up * scale) / 2
	if is_lying:
		matrix = (0, -scale, scale, 0, x - scale * bottom, y + scale * (width + left))
	else:
		matrix = (scale, 0, 0, scale, x - scale * left, y - scale * bottom)
	page.merge_transformed_page(stamp, Transformation(matrix))
	return write(pages)
