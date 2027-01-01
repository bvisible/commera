# //// Neoffice — added file (no upstream equivalent)
"""The paper goods come back with: a label, paid by the store (Swiss Post's, or a PDF of its own) or by the buyer at the counter,
else a slip to put in the parcel. The page, the e-mail and the download all read it here."""

from urllib.parse import urlencode, urljoin

import frappe
from frappe import _
from frappe.contacts.doctype.address.address import get_default_address
from frappe.translate import print_language
from frappe.utils import cstr, flt, getdate

from commera.checkout.recipients import greet, name_contact
from commera.localization import Language
from commera.localization.formatter import Formatter
from commera.localization.street import get_address_lines
from commera.orders.access import FULL_ACCESS, LIMITED_ACCESS, OWNER_ACCESS, get_order_access, get_order_link
from commera.orders.exchanges import AT_ONCE, EXCHANGE
from commera.orders.neo_lifecycle import name_as_sold
from commera.orders.return_requests import (
	ACCEPTED,
	CUSTOMER,
	DOCTYPE,
	NO_LABEL,
	OWN_LABEL,
	RECEIVED,
	REFUSED,
	SHOP,
	SWISS_POST,
	read_requests,
	takes_items_in_store,
	was_closed,
)
from commera.platform.session import system_user_session
from commera.platform.store_config import get_store_company
from commera.shipping import swiss_post
from commera.storefront.access import get_store_name

LABEL, SLIP = "label", "slip"
LABEL_FIELD = "label_url"
DOWNLOAD_METHOD = "commera.api.storefront.papers.download_return_paper"
SLIP_TEMPLATE = "commera/templates/returns/slip.html"
FACES = {400: "Inter-Regular.woff2", 600: "Inter-SemiBold.woff2"}


class LabelRefused(frappe.ValidationError):
	"""There is no label, and why, for the merchant. The request stands: the slip takes the place of the label."""


# ---- the labels a store can give ----


def get_label_choices(paid_by: str = SHOP) -> list[str]:
	"""The values of `label_kind` this store can really use, by who pays the way back; « None » always, last."""
	if paid_by != SHOP:
		return [*([SWISS_POST] if is_swiss_post_payable() else []), NO_LABEL]
	choices = [SWISS_POST] if is_swiss_post_linked() else []
	return [*choices, *([OWN_LABEL] if find_own_label() else []), NO_LABEL]


def is_swiss_post_offered() -> bool:
	company = get_store_company()
	country = company and frappe.get_cached_value("Company", company, "country")
	return country == swiss_post.HOME_COUNTRY and swiss_post.is_installed()


def is_swiss_post_linked() -> bool:
	"""The account of the parcel labels makes the return labels too; whether its licence allows them, only Swiss Post says."""
	return is_swiss_post_offered() and bool(swiss_post.get_account(swiss_post.PARCEL))


def is_swiss_post_payable() -> bool:
	"""Whether a buyer can pay a label at the counter: it takes a licence of its own, which Swiss Post gives the store."""
	return is_swiss_post_linked() and bool(swiss_post.get_account(swiss_post.PARCEL).return_licence)


def find_own_label() -> str | None:
	url = frappe.get_cached_doc("Commera Settings").get("custom_return_label_file")
	return (url and frappe.db.get_value("File", {"file_url": url}, "name")) or None


# ---- the label, once the store accepts ----


def prepare(request) -> None:
	"""Makes the label of an accepted request, or copies the store's own. Once: a second call keeps the first one, and the label
	that left with the parcel is that one too. Nothing is written of a refusal."""
	from commera.orders.return_sheet import find_packed_label

	kind = request.get("label_kind")
	if kind not in (SWISS_POST, OWN_LABEL):
		return
	kept = frappe.db.get_value(
		DOCTYPE, request.name, ["label_url", "label_number"], as_dict=True, for_update=True
	)
	if kept and kept.label_url:
		request.update(kept)
		return
	if packed := find_packed_label(request, kind):
		content, number = packed
	elif kind == OWN_LABEL:
		content, number = read_own_label(), None
	else:
		content, number = order_label(request.name, read_parcel(request), request.get("paid_by"))
	url = attach_label(DOCTYPE, request.name, LABEL_FIELD, content)
	request.db_set({"label_number": number, "label_url": url})


def attach_label(doctype: str, name: str, field: str, content: bytes) -> str:
	"""Private: opened by the methods that check who asks."""
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{name}-label.pdf",
			"attached_to_doctype": doctype,
			"attached_to_name": name,
			"attached_to_field": field,
			"is_private": 1,
			"content": content,
		}
	).insert(ignore_permissions=True)
	return file.file_url


def order_label(reference: str, parcel: frappe._dict, paid_by: str | None) -> tuple[bytes, str]:
	"""Swiss Post charges nothing for a label nobody posts."""
	if not is_swiss_post_linked():
		raise LabelRefused(_("Link your Swiss Post account first, in Settings → Shipping."))
	account = swiss_post.get_account(swiss_post.PARCEL)
	home = read_address(parcel.address)
	if not home or home.country != swiss_post.HOME_COUNTRY:
		raise LabelRefused(_("Swiss Post makes return labels for parcels sent from Switzerland only."))
	store = read_address(get_default_address("Company", parcel.company))
	if not store or not store.pincode or not store.city:
		raise LabelRefused(_("Write the address of your company first: the label sends the parcel there."))
	with system_user_session():
		answer = swiss_post.get_swiss_post().make_return_label(
			account.name,
			reference,
			get_label_address(home, name_buyer(home, parcel.customer_name)),
			get_label_address(store, name_store(parcel.company)),
			swiss_post.DEFAULT_LABEL_SIZE,
			buyer_pays=paid_by == CUSTOMER,
		)
	if not answer.get("success"):
		raise LabelRefused(swiss_post.describe_refusal(answer))
	return answer["pdf"], cstr(answer.get("tracking_number"))


def read_own_label() -> bytes:
	name = find_own_label()
	content = read_file(name) if name else b""
	if not content.startswith(b"%PDF"):
		raise LabelRefused(_("Your own return label is missing: add its PDF in Settings → Returns."))
	return content


def read_file(name: str) -> bytes:
	content = frappe.get_doc("File", name).get_content()
	# Frappe gives back as text whatever can be read as text, a plain PDF too.
	return content.encode() if isinstance(content, str) else content


# ---- who sends, and where it goes ----


def read_parcel(request) -> frappe._dict:
	"""Who received the parcel, where, and from which company."""
	fields = ["company", "customer_name", "shipping_address_name", "customer_address"]
	note = request.get("delivery_note")
	parcel = note and frappe.db.get_value("Delivery Note", note, fields, as_dict=True)
	parcel = parcel or frappe._dict(company=get_store_company())
	parcel.address = parcel.shipping_address_name or parcel.customer_address
	return parcel


def read_address(name: str | None):
	return frappe.get_cached_doc("Address", name) if name and frappe.db.exists("Address", name) else None


def name_buyer(address, customer_name: str | None) -> list[str]:
	"""The company on its own line, for each line of a label is short."""
	who = name_contact(address, customer_name)
	company = cstr(who["company_name"])
	return list(
		filter(None, dict.fromkeys((company, cstr(who["contact_name"]).removeprefix(f"{company}, "))))
	)


def name_store(company: str | None) -> list[str]:
	"""The shop, then the company when it bears another name: the postman reads the letterbox."""
	shop, company = get_store_name(), cstr(company)
	return [name for name in (shop, company if company.casefold() != shop.casefold() else "") if name]


def get_label_address(address, names: list[str]) -> dict:
	parts = ("address_line1", "custom_house_number", "pincode", "city")
	name1, name2 = [*names, "", ""][:2]
	return {"name1": name1, "name2": name2, **{part: cstr(address.get(part)) for part in parts}}


def get_store_lines(company: str | None, from_country: str | None = None) -> list[str]:
	"""Where goods come back to: the company's own address, with its country for a buyer who posts from another one."""
	address = read_address(company and get_default_address("Company", company))
	if not address:
		return name_store(company)
	is_abroad = bool(from_country) and address.country != from_country
	return [*name_store(company), *get_address_lines(address, keep_country=is_abroad)]


def read_store_address(company: str | None = None) -> str | None:
	"""« Rue du Modèle 1, 1000 Exempleville »: the company's own address on one line."""
	company = company or get_store_company()
	address = read_address(company and get_default_address("Company", company))
	return (", ".join(get_address_lines(address)) if address else None) or None


def get_in_store_address(company: str | None = None) -> str | None:
	"""Where the store takes goods back over the counter, None when it does not."""
	return read_store_address(company) if takes_items_in_store() else None


# ---- what the page and the e-mail show ----


def has_label(request) -> bool:
	return bool(request.get(LABEL_FIELD))


def is_paid_at_the_counter(request) -> bool:
	return has_label(request) and request.get("paid_by") == CUSTOMER


def describe(request, key: str | None = None) -> dict:
	"""`key` is the one of the order's link, for a buyer who is not signed in."""
	is_label, by_post = has_label(request), request.get("label_kind") == SWISS_POST
	parcel = read_parcel(request)
	home = read_address(parcel.address)
	address = get_store_lines(parcel.company, home and home.country)
	if is_paid_at_the_counter(request):
		detail = _("Swiss Post, to pay at the counter")
	elif is_label:
		detail = _("Swiss Post, paid by the shop") if by_post else _("Paid by the shop")
	else:
		detail = _("To put in the parcel")
	return {
		"kind": LABEL if is_label else SLIP,
		"title": _("Your return label") if is_label else _("Your return slip"),
		"detail": detail,
		"button": _("Download my label") if is_label else _("Download the return slip"),
		"url": get_download_url(request.name, key),
		"address": address,
		"steps": get_label_steps(request, by_post) if is_label else get_slip_steps(request, address),
	}


def get_download_url(name: str, key: str | None = None) -> str:
	return f"/api/method/{DOWNLOAD_METHOD}?{urlencode({'name': name, **({'key': key} if key else {})})}"


def get_label_steps(request, by_post: bool) -> list[str]:
	is_one = is_one_item(request)
	steps = [_("Pack the item.") if is_one else _("Pack the items."), _("Stick the label on the parcel.")]
	if day := say_last_day(request):
		text = _("Drop it off at Swiss Post by {0}.") if by_post else _("Drop it off by {0}.")
		steps.append(text.format(day))
	if is_paid_at_the_counter(request):
		text = _("Pay at the counter: {0} less than the usual price with this label.")
		steps.append(text.format(swiss_post.COUNTER_DISCOUNT))
	return steps


def get_slip_steps(request, address: list[str]) -> list[str]:
	send = _("Send it to: {0}.").format(", ".join(address))
	is_free = request.get("paid_by") == SHOP
	if not is_free:
		send = f"{send} {_('The postage is yours to pay.')}"
	steps = [_("Put the slip in the parcel."), send]
	if day := say_last_day(request):
		steps.append(_("Drop it off by {0}.").format(day))
	if is_free:  # a store that pays and has no label
		steps.append(_("Pay the postage and keep the receipt: we pay it back to you."))
	return steps


def is_one_item(request) -> bool:
	return sum(flt(line.qty) for line in read_lines(request)) <= 1


def read_lines(request) -> list:
	"""A request as `read_requests` gives it has `lines`; its document, `items`."""
	return request.get("lines") or request.get("items") or []


def say_last_day(request) -> str:
	day = request.get("send_back_by")
	return Formatter(Language.from_code(frappe.local.lang)).date(getdate(day), "long") if day else ""


def tell_answer(name: str, sales_order, context: dict, get_parcel_items) -> dict:
	"""For the two e-mails of the store's answer: the goods as the order's e-mails show them, and what an accepted one says."""
	asked = next(request for request in read_requests([sales_order.name]) if request.name == name)
	lines = [{"item_code": line.item_code, "qty": line.qty} for line in asked.lines]
	items = rename(get_parcel_items(sales_order, context["order"]["line_items"], lines))
	told = {"name": asked.name, "answer": asked.answer, "items": items, "greeting": greet(sales_order)}
	if asked.status == REFUSED:
		return told | {"closed": describe_closing(asked)}
	key, origin = sales_order.get("custom_order_access_key"), context["brand"]["url"]
	return told | describe_answer(asked, items, key=key, origin=origin)


def describe_closing(request) -> dict | None:
	"""What the store ends once it had said yes: no refusal. `order`: the one of the new item, that had left, and what its buyer
	now owes for it."""
	if not was_closed(request):
		return None
	exchange, order = request.get("exchange") or {}, None
	if exchange.get("order"):
		new = frappe.get_doc("Sales Order", exchange["order"])
		order = {"name": new.name, "due": flt(exchange["due"]), "link": get_order_link(new)}
	return {"is_exchange": request.get("wish") == EXCHANGE, "order": order}


def rename(items: list[dict]) -> list[dict]:
	"""The goods of an order's e-mail, each under the name it is sold under."""
	names = name_as_sold([item["item_code"] for item in items])
	return [{**item, "item_name": names.get(item["item_code"]) or item["item_name"]} for item in items]


def describe_answer(request, items: list[dict], key: str | None = None, origin: str | None = None) -> dict:
	"""What the e-mail of an accepted request says: `items` are its goods as the order's e-mails show them."""
	exchange = request.get("exchange") if request.get("wish") == EXCHANGE else None
	swaps = {cstr(item["item_code"]): item for item in exchange["items"]} if exchange else {}
	reasons = {cstr(line.item_code): _(line.reason) for line in read_lines(request) if line.reason}
	paper = describe(request, key)
	alone = next(iter(swaps.values())) if len(swaps) == 1 else {}
	return {
		"is_exchange": request.get("wish") == EXCHANGE,
		"at_once": request.get("exchange_leaves") == AT_ONCE,
		"is_one": is_one_item(request),
		"size": alone if alone.get("is_size") and not alone["is_same"] else None,
		"amount": flt(request.get("amount")),
		"items": [describe_goods(item, swaps.get(cstr(item["item_code"])), reasons) for item in items],
		"paper": {**paper, "url": urljoin(origin, paper["url"]) if origin else paper["url"]},
		"is_free": paper["kind"] == LABEL and not is_paid_at_the_counter(request),
		"in_store": get_in_store_address(read_parcel(request).company),
	}


def describe_goods(item: dict, swap: dict | None, reasons: dict) -> dict:
	"""« Linen apron, size M », then what it is exchanged for, or why it comes back."""
	choice, note = item.get("variant"), reasons.get(cstr(item["item_code"]))
	if swap and swap.get("is_size") and swap["from_label"]:
		others = [value for value in cstr(choice).split(", ") if value not in ("", swap["from_label"])]
		choice = ", ".join([*others, _("size {0}").format(swap["from_label"])])
	if swap and swap["is_same"]:
		note = _("Exchanged for the same item, new")
	elif swap and swap.get("is_size"):
		note = _("Exchanged for size {0}, same price").format(swap["to_label"])
	elif swap:
		note = _("Exchanged for {0}, same price").format(swap["to_label"] or swap["wanted"])
	title = ", ".join(filter(None, (item["item_name"], choice)))
	return {**item, "title": title, "note": note or ""}


# ---- the PDF ----


def download(request_name: str, key: str | None = None) -> None:
	"""Puts the paper in the response: for the buyer of the order, or whoever holds the link sent to them."""
	name = cstr(request_name)
	request = frappe.get_doc(DOCTYPE, name) if frappe.db.exists(DOCTYPE, name) else None
	if not request or request.status not in (ACCEPTED, RECEIVED) or not may_open(request, key):
		frappe.throw(_("Return {0} not found").format(name), frappe.DoesNotExistError)
	frappe.local.response.filename = f"{request.name}.pdf"
	frappe.local.response.filecontent = read_label(request) if has_label(request) else draw_slip(request)
	frappe.local.response.type = "pdf"


def may_open(request, key: str | None) -> bool:
	access = get_order_access(request.sales_order, key)
	if access in (OWNER_ACCESS, FULL_ACCESS):
		return True
	# The link of an older order shows less of it, but still opens this paper until the day the parcel must leave.
	last_day = request.get("send_back_by")
	return access == LIMITED_ACCESS and bool(last_day) and getdate() <= getdate(last_day)


def read_label(request) -> bytes:
	attached = {
		"attached_to_doctype": DOCTYPE,
		"attached_to_name": request.name,
		"attached_to_field": LABEL_FIELD,
	}
	name = frappe.db.get_value("File", attached, "name")
	if not name:
		frappe.throw(_("The file of this label was deleted. Contact the store."))
	return read_file(name)


def draw_slip(request) -> bytes:
	"""One A4 page in the buyer's language, drawn when it is asked for and kept nowhere."""
	from weasyprint import HTML

	from commera.commera_loyalty.card_image import get_fetcher

	language = frappe.db.get_value("Sales Order", request.sales_order, "language")
	with print_language(language or frappe.local.lang):
		html = frappe.render_template(SLIP_TEMPLATE, read_slip(request))
	return HTML(string=html, url_fetcher=get_fetcher()).write_pdf()


def read_slip(request) -> dict:
	from commera.commera_loyalty.card_image import get_font_folder

	parcel = read_parcel(request)
	home = read_address(parcel.address)
	return {
		"language": frappe.local.lang,
		"fonts": {weight: f"file://{get_font_folder()}/{name}" for weight, name in FACES.items()},
		"name": request.name,
		"order": request.sales_order,
		"is_exchange": request.get("wish") == EXCHANGE,
		"store": get_store_lines(parcel.company, home and home.country),
		"sender": [*name_buyer(home, parcel.customer_name), *get_address_lines(home)]
		if home
		else [cstr(request.customer_name)],
		"items": read_slip_items(request),
		"last_day": say_last_day(request),
		"barcode": draw_barcode(request.name),
	}


def read_slip_items(request) -> list[dict]:
	from commera.emails.notifications import get_variant_labels

	codes = [line.item_code for line in request.items]
	variants, names = get_variant_labels(codes), name_as_sold(codes)
	return [
		{
			"title": ", ".join(
				filter(
					None,
					(
						names.get(line.item_code) or line.item_name or line.item_code,
						variants.get(line.item_code),
					),
				)
			),
			"code": line.item_code,
			"qty": f"{flt(line.qty):g}",
			"reason": _(line.reason) if line.reason else "",
		}
		for line in request.items
	]


def draw_barcode(value: str) -> dict:
	"""The bars of a Code 128, each (left, width) in units of its thinnest bar, for the template to draw."""
	from reportlab.graphics.barcode.code128 import Code128

	bars = []
	code = Code128(value, barWidth=1, barHeight=1, quiet=0)
	code.rect = lambda left, _bottom, width, _height: bars.append((round(left), round(width)))
	code.draw()
	return {"width": round(code.width), "bars": bars}
