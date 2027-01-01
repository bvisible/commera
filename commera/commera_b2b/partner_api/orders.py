# //// Neoffice — added file (no upstream equivalent). The partner API's one write: a customer's program sends an order.
"""A key sends an order as the person who made it would: the cart's own engine prices, taxes, charges and checks it.
The order waits as a draft marked API, unless the merchant allowed this access to confirm at once; a dry run is undone."""

import hashlib
import html
import json
import re
import secrets
from contextlib import contextmanager

import frappe
from frappe.query_builder import CustomFunction
from frappe.translate import print_language
from frappe.utils import add_days, cint, flt, getdate, now_datetime, nowdate

from commera import shop
from commera.buyer_standing import ask_if_frozen_or_disabled, check_buyer_standing
from commera.checkout.addresses import save_quotation_address
from commera.checkout.charges import get_charge_amount
from commera.checkout.delivery import get_cart_shipping_options
from commera.checkout.gateways import get_checkout_payment_methods
from commera.checkout.payments import open_checkout
from commera.checkout.quotation import new_cart_quotation
from commera.checkout.session import choose_delivery_option, get_quotation_for_cart
from commera.checkout.stock import MAX_CART_LINES, get_stock_shortfalls
from commera.commera.doctype.commera_cart.commera_cart import get_max_line_quantity
from commera.commera_b2b.customizations import VIA_API_FIELD
from commera.commera_b2b.method_rules import apply_method_fee
from commera.commera_b2b.offline import ACCOUNT, TRANSFER, hold_for_payment, place_offline_order
from commera.commera_b2b.partner_api import catalogue, v1
from commera.commera_b2b.partner_api.access import API_TEXT, ApiError
from commera.commera_b2b.terms import get_checkout_terms, record_acceptance
from commera.commera_loyalty.product import check_card_line
from commera.customers.addresses import is_party_address
from commera.customers.party import _resolve_existing_party_ref, get_party, get_user_email
from commera.line_choices import check_line_choices  # //// Neoffice — see sells
from commera.localization.resolver import pin_localization, resolve
from commera.orders.invoicing import create_sales_invoice
from commera.platform.db import latest_committed_reads, retry_on_deadlock
from commera.platform.session import system_user_session
from commera.platform.store_config import get_store_company
from commera.sdk.cart import validate_items_for_sale
from commera.shipping.rule_services import is_collected
from commera.webshop_catalog import sources
from commera.webshop_catalog.website_items import get_variants_off_sale

LEDGER = "Commera Partner Order"
LOCK_WAIT = 45
# A key is forgotten this long after its order, but never while that order still waits as a draft.
KEPT_DAYS = 90
GetLock = CustomFunction("GET_LOCK", ["lock_name", "wait"])
ReleaseLock = CustomFunction("RELEASE_LOCK", ["lock_name"])
MAX_BODY = 64 * 1024
MAX_TEXT = 140
MAX_DAYS_AHEAD = 366
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ALLOWED = {
	"idempotency_key",
	"reference",
	"lines",
	"shipping_address",
	"billing_address",
	"delivery_option",
	"requested_delivery_date",
	"accept_terms",
	"dry_run",
}
LINE_KEYS = {"item_code", "qty"}


# ---------------------------------------------------------------------------------------------
# What the program sent


def invalid(field: str, message: str):
	raise ApiError(422, "invalid_order", message, details={"field": field})


def read_body() -> dict:
	request = frappe.request
	if (request.mimetype or "") != "application/json":
		raise ApiError(415, "unsupported_media_type", "Send the order as application/json.")
	if (request.content_length or 0) > MAX_BODY:
		raise ApiError(413, "too_large", f"An order is {MAX_BODY // 1024} KB at most.")
	raw = request.get_data()
	if len(raw) > MAX_BODY:
		raise ApiError(413, "too_large", f"An order is {MAX_BODY // 1024} KB at most.")
	try:
		return frappe.parse_json(raw.decode())
	except ValueError:
		raise ApiError(400, "invalid_json", "The body is not valid JSON.") from None


def text_of(body: dict, field: str, *, required: bool = False) -> str | None:
	value = body.get(field)
	if value is None:
		if required:
			invalid(field, f"{field} is required.")
		return None
	if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_TEXT:
		invalid(field, f"{field} is a text of 1 to {MAX_TEXT} characters.")
	if any(char in value for char in "<>"):
		invalid(field, f"{field} holds no < or >.")
	return value.strip()


def flag_of(body: dict, field: str) -> bool:
	value = body.get(field)
	if value is not None and not isinstance(value, bool):
		invalid(field, f"{field} is true or false.")
	return value is True


def lines_of(body: dict) -> list[tuple[str, int]]:
	lines = body.get("lines")
	if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_CART_LINES:
		invalid("lines", f"lines holds 1 to {MAX_CART_LINES} lines.")
	top, seen, made = get_max_line_quantity(), set(), []
	for line in lines:
		if not isinstance(line, dict) or set(line) != LINE_KEYS:
			invalid("lines", "A line is {item_code, qty} and nothing else: the shop prices it.")
		code, qty = line["item_code"], line["qty"]
		if not isinstance(code, str) or not code.strip() or len(code) > MAX_TEXT:
			invalid("lines", "item_code is the code of a product.")
		if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= top:
			invalid("lines", f"qty is a whole number from 1 to {top}.")
		if code in seen:
			invalid("lines", "An item is on one line only.")
		seen.add(code)
		made.append((code, qty))
	return made


def date_of(body: dict) -> str | None:
	value = body.get("requested_delivery_date")
	if value is None:
		return None
	if not isinstance(value, str) or not DATE_PATTERN.fullmatch(value):
		invalid("requested_delivery_date", "requested_delivery_date is a day, YYYY-MM-DD.")
	try:
		day = getdate(value)
	except Exception:
		invalid("requested_delivery_date", "requested_delivery_date is a day, YYYY-MM-DD.")
	if not getdate(nowdate()) <= day <= getdate(add_days(nowdate(), MAX_DAYS_AHEAD)):
		invalid(
			"requested_delivery_date",
			f"requested_delivery_date is from today to {MAX_DAYS_AHEAD} days ahead.",
		)
	return str(day)


def clean(body) -> dict:
	"""What the program sent, checked. Only the names this call knows: a price, a total or a payment is never taken."""
	if not isinstance(body, dict):
		invalid("body", "Send one JSON object.")
	for name in body:
		if name not in ALLOWED:
			invalid(
				name,
				f"{name} is not a field of an order: the shop decides prices, taxes, charges and payment.",
			)
	key = body.get("idempotency_key")
	if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
		invalid(
			"idempotency_key", "idempotency_key is 1 to 100 letters, digits or . _ : - , one for each order."
		)
	shipping = text_of(body, "shipping_address", required=True)
	return {
		"idempotency_key": key,
		"reference": text_of(body, "reference"),
		"lines": lines_of(body),
		"shipping_address": shipping,
		"billing_address": text_of(body, "billing_address") or shipping,
		"delivery_option": text_of(body, "delivery_option"),
		"requested_delivery_date": date_of(body),
		"accept_terms": flag_of(body, "accept_terms"),
		"dry_run": flag_of(body, "dry_run"),
	}


def fingerprint(order: dict) -> str:
	"""What was asked, whatever the order of the lines: the same key with other content is another order."""
	content = {
		name: order[name]
		for name in (
			"reference",
			"shipping_address",
			"billing_address",
			"delivery_option",
			"requested_delivery_date",
			"accept_terms",
		)
	}
	content["lines"] = sorted([code, qty] for code, qty in order["lines"])
	return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------------------------------------
# What the engine refuses, in the API's words


def plain(message) -> str:
	"""A sentence of the cart's engine without its markup."""
	text = re.sub(r"<[^>]*>", " ", html.unescape(str(message or "")))
	return " ".join(text.split()) or "The shop refused this order."


@contextmanager
def refusing(code: str, status: int, text: str):
	"""What the cart's engine refuses with a sentence becomes this answer, in the API's own words: the engine's sentence
	may name people, roles or figures this access is not given."""
	try:
		yield
	except frappe.ValidationError:
		frappe.clear_messages()
		raise ApiError(status, code, text) from None


def refusal_of(error: Exception) -> ApiError | None:
	"""The API's answer for what the engine refused, or None for what is not a refusal (a bug, a deadlock)."""
	if isinstance(error, ApiError):
		return error
	if isinstance(error, frappe.PermissionError):
		return ApiError(403, "forbidden", "The shop does not allow this order for this customer.")
	if isinstance(error, frappe.ValidationError | frappe.DoesNotExistError):
		message = plain(error)[:300]  # the sentence the shop shows its own buyer for what it refuses
		frappe.clear_messages()
		return ApiError(422, "order_refused", message)
	return None


class Mark:
	"""A place to return to: the database at a savepoint, and what was queued for the commit since."""

	QUEUES = ("before_commit", "after_commit")

	def __init__(self):
		self.point = f"partner_order_{secrets.token_hex(4)}"
		frappe.db.savepoint(self.point)
		self.queued = {name: len(self.queue(name)) for name in self.QUEUES}

	@staticmethod
	def queue(name: str):
		return getattr(getattr(frappe.db, name, None), "_functions", ())

	def undo(self) -> None:
		try:
			frappe.db.rollback(save_point=self.point)
		except Exception:  # the savepoint is gone when the database ended the transaction (a deadlock) or the engine committed
			frappe.db.rollback()
		for name, count in self.queued.items():
			queue = self.queue(name)
			while len(queue) > count:
				queue.pop()


# ---------------------------------------------------------------------------------------------
# One order


def check_owner(access) -> None:
	"""The person who made the key, asked again on every call (a reading too): a key outlives a person who left the
	customer or was disabled, and such a person is never added back to its portal users by an order. The renderer asks
	it first; `make` asks it again after the lock wait."""
	if not access.get("key_user"):
		raise ApiError(
			403,
			"key_owner_unknown",
			"This key has no known owner: make a new key, as the person who uses it.",
		)
	if not frappe.db.get_value("User", access.key_user, "enabled"):
		raise ApiError(401, "access_closed", API_TEXT["invalid_key"])
	owner = _resolve_existing_party_ref(access.key_user)
	if not owner or owner[1] != access.customer or owner[2]:
		raise ApiError(401, "access_closed", API_TEXT["invalid_key"])


def send(access, args, rest):
	"""POST /orders: (status, answer)."""
	return place(access, clean(read_body()))


@retry_on_deadlock
def place(access, order: dict):
	if order["dry_run"]:
		return run(access, order)
	with one_at_a_time(access.customer):
		status, answer = run(access, order)
		if status == 201:
			# The order is kept before the answer is built: nothing after this point can take it back.
			frappe.db.commit()
		return status, answer


def run(access, order: dict):
	mark = Mark()
	try:
		with latest_committed_reads():
			return make(access, order, mark)
	except Exception as error:
		mark.undo()
		if refusal := refusal_of(error):
			raise refusal from None
		raise


def lock_name(customer: str) -> str:
	return "partner_order:" + hashlib.sha1(f"{frappe.local.site}:{customer}".encode()).hexdigest()


@contextmanager
def one_at_a_time(customer: str):
	"""One real order of a customer at a time, lock to commit; the next call then reads what this one kept.
	A row lock alone cannot say it: the call fixed its view of the data before it waited."""
	if frappe.db.db_type != "mariadb":
		yield
		return
	name = lock_name(customer)
	if frappe.qb.select(GetLock(name, LOCK_WAIT)).run()[0][0] != 1:
		raise ApiError(
			409,
			"request_in_progress",
			"An order of this customer is being placed. Send the same request again in a moment.",
		)
	try:
		frappe.db.commit()  # the view of the data starts again, after the wait
		yield
	finally:
		frappe.qb.select(ReleaseLock(name)).run()


def make(access, order: dict, mark: Mark):
	customer, dry_run = access.customer, order["dry_run"]
	# After the lock's wait: the person may have been taken off the customer in the meantime.
	check_owner(access)
	ledger = None
	if not dry_run:
		ledger = claim(customer, access.key_user, order)
		if ledger.result:
			if not frappe.db.get_value("Sales Order", ledger.sales_order, "name", for_update=True):
				raise ApiError(
					409,
					"order_removed",
					"The order made for this key was removed by the merchant. Use a new idempotency key to send it again.",
				)
			return 200, {**frappe.parse_json(ledger.result), "idempotent_replay": True}
	# Not before: an order already placed answers its sender, whose first call was cut.
	catalogue.refuse_while_closed(access)

	with the_cart_of(access):
		party = get_party(create=False)
		if not party or party.name != customer:
			raise ApiError(401, "access_closed", API_TEXT["invalid_key"])
		with refusing("customer_frozen", 403, "This customer account is frozen or disabled."):
			ask_if_frozen_or_disabled(customer, get_store_company())
		email = get_user_email()
		check_addresses(order, customer)
		refuse_a_used_reference(order, customer)
		quotation = build(order, party, email)
		put_addresses(quotation, order, email)
		choose_delivery(quotation, order)
		accept_terms(quotation, order)
		method = payment_terms_of(quotation)
		apply_method_fee(quotation, method)  # the limit is asked of the total with the method's surcharge
		with refusing(
			"credit_limit_exceeded", 422, "This order would take the customer past its credit limit."
		):
			check_buyer_standing(quotation, method)
		open_checkout(quotation, method, quotation.custom_delivery_option)
		draft = dry_run or not access.auto_confirm_orders
		sales_order = place_offline_order(
			quotation.name,
			method,
			partner_order={
				"draft": draft,
				"dry_run": dry_run,
				"reference": order["reference"],
				"delivery_date": order["requested_delivery_date"],
			},
		)
		sales_order = frappe.get_doc("Sales Order", sales_order.name)
		answer = describe(sales_order, method, access, dry_run)

	if dry_run:
		mark.undo()
		return 200, answer
	sales_order.add_comment("Info", f"Received by the partner API, key {access.get('key_id')}.")
	frappe.db.set_value(
		LEDGER,
		ledger.name,
		{"sales_order": sales_order.name, "result": json.dumps(answer)},
		update_modified=False,
	)
	return 201, answer


@contextmanager
def the_cart_of(access):
	"""The surroundings of the cart's own checkout: the person who made the key, in the shop of the access, in its
	main market. What the person would pay, owe or be refused is then what the engine says."""
	with (
		system_user_session(access.key_user),
		catalogue.in_shop(access.shop),
		pin_localization(resolve("/")[0]),
	):
		yield


def claim(customer: str, user: str, order: dict):
	"""Take the key of the order: the same key and content again is the first answer, other content is refused. The
	customer's row is held until the call ends, so two calls at once never both place an order."""
	frappe.db.get_value("Customer", customer, "name", for_update=True)
	name = hashlib.sha256(json.dumps([customer, order["idempotency_key"]]).encode()).hexdigest()
	table = frappe.qb.DocType(LEDGER)
	now = frappe.utils.now()
	insert = (
		frappe.qb.into(table)
		.columns(
			table.name,
			table.customer,
			table.idempotency_key,
			table.fingerprint,
			table.creation,
			table.modified,
			table.owner,
		)
		.insert(name, customer, order["idempotency_key"], fingerprint(order), now, now, user)
	)
	if frappe.db.db_type == "mariadb":
		insert = insert.on_duplicate_key_update(table.name, table.name)
	else:
		insert = insert.on_conflict(table.name).do_nothing()
	insert.run()
	stored = frappe.db.get_value(
		LEDGER, name, ["name", "fingerprint", "result", "sales_order"], as_dict=True, for_update=True
	)
	if stored.fingerprint != fingerprint(order):
		if stored.result or stored.sales_order:
			raise ApiError(
				422,
				"idempotency_conflict",
				"This idempotency key was already used for an order with other content. Use a new key for a new order.",
			)
		# A claim that made no order (the call ended before it was kept) is taken over by this content.
		frappe.db.set_value(LEDGER, name, "fingerprint", fingerprint(order), update_modified=False)
		stored.fingerprint = fingerprint(order)
	return stored


def sells(code: str) -> bool:
	"""What the cart would let into a basket: sold in this shop, priced in the market, and no gift card without its amount."""
	try:
		shop.refuse_unsold([code])
		validate_items_for_sale([{"item_code": code}])
		check_card_line(code, None)  # the amount of a gift card is chosen on its page, never by a program
		# //// Neoffice — nor the choice of a line that takes one, a course's duration (line_choices.py)
		check_line_choices(code, None)
	except (frappe.ValidationError, frappe.DoesNotExistError):
		frappe.clear_messages()
		return False
	return not get_variants_off_sale([code])  # a size unticked: the checkout refuses it


def refuse_what_is_not_sold(codes: list[str]) -> None:
	"""The engine's sentence names products (a way to learn which codes exist): the API names the codes it was sent."""
	if all(sells(code) for code in codes):
		return
	raise ApiError(
		422,
		"item_not_for_sale",
		"An item of this order is not for sale to this customer in this shop.",
		details={"items": [code for code in codes if not sells(code)]},
	)


def refuse_short_stock(entries: list[dict]) -> None:
	"""Not enough stock for a line. The stock itself is read through /products with its own scope, not told here."""
	if not get_stock_shortfalls(entries):
		return
	short = [
		{"item_code": entry["variant"]["item_code"], "requested": entry["qty"]}
		for entry in entries
		if get_stock_shortfalls([entry])
	]
	raise ApiError(
		422,
		"out_of_stock",
		"The stock does not cover the quantity asked of an item of this order.",
		details={"items": short},
	)


def purge_old_keys() -> None:
	"""Nightly: forget the keys of orders sent over KEPT_DAYS ago, but not those whose order still waits as a draft."""
	ledger, order = frappe.qb.DocType(LEDGER), frappe.qb.DocType("Sales Order")
	waiting = frappe.qb.from_(order).select(order.name).where(order.docstatus == 0)
	frappe.qb.from_(ledger).delete().where(
		(ledger.creation < add_days(now_datetime(), -KEPT_DAYS))
		& (ledger.sales_order.isnull() | ledger.sales_order.notin(waiting))
	).run()


def set_purchase_order_number(quotation, order: dict) -> None:
	"""A wholesale cart carries the buyer's purchase order number, and a shop may insist on it: the reference is it."""
	if not quotation.get("commera_is_wholesale"):
		return
	if order["reference"]:
		quotation.db_set("commera_b2b_po_no", order["reference"], update_modified=False)
	elif frappe.get_cached_doc("Commera Settings").get("b2b_require_po_number"):
		invalid(
			"reference", "This shop asks a purchase order number of wholesale orders: send it as reference."
		)


def build(order: dict, party, email: str):
	"""The cart's quotation of these lines: the cart's own prices, market, taxes and stock, and no cart of the person's."""
	codes = [code for code, _qty in order["lines"]]
	refuse_what_is_not_sold(codes)
	entries = [
		{"variant": {"item_code": code}, "qty": qty, "warehouse": sources.choose_warehouse(code, qty)}
		for code, qty in order["lines"]
	]
	refuse_short_stock(entries)
	quotation = new_cart_quotation(party, email)
	quotation.flags.partner_order = True
	name_apart(quotation, "DRY" if order["dry_run"] else "API")
	cart = {"items": [{"variant": {"item_code": code}, "qty": qty} for code, qty in order["lines"]]}
	quotation = get_quotation_for_cart(cart, quotation, with_session_cart=False)
	set_purchase_order_number(quotation, order)
	return quotation


def name_apart(doc, prefix: str) -> None:
	"""An undone or refused call gives its numbers back: the next document would take the same name, and what is kept
	by name (an alert sent once) would take it for this one's."""
	doc.name = f"{prefix}-{frappe.generate_hash(length=12)}"
	doc.flags.name_set = True


def check_addresses(order: dict, customer: str) -> None:
	"""Only addresses the customer already has, enabled: nothing is typed into the customer's book from outside."""
	for name in {order["shipping_address"], order["billing_address"]}:
		if not is_party_address(customer, name) or frappe.db.get_value("Address", name, "disabled"):
			raise ApiError(
				422,
				"invalid_address",
				f"{name} is not an address of this customer.",
				details={"field": "address"},
			)


def refuse_a_used_reference(order: dict, customer: str) -> None:
	"""ERPNext keeps one order behind a purchase order number of a customer, unless its selling settings allow more."""
	if not order["reference"]:
		return
	if cint(frappe.db.get_single_value("Selling Settings", "allow_against_multiple_purchase_orders")):
		return
	same = {"customer": customer, "po_no": order["reference"], "docstatus": ["<", 2]}
	if frappe.db.exists("Sales Order", same):
		raise ApiError(
			422,
			"reference_already_used",
			"This reference is already on another order of this customer.",
			details={"field": "reference"},
		)


def put_addresses(quotation, order: dict, email: str) -> None:
	same = order["billing_address"] == order["shipping_address"]
	address = {
		"is_store_pickup": False,
		"billing_address": {"is_saved": True, "address_id": order["billing_address"], "email": email},
		"shipping_same_as_billing": same,
		"billing_identity": None,
	}
	if not same:
		address["shipping_address"] = {
			"is_saved": True,
			"address_id": order["shipping_address"],
			"email": email,
		}
	save_quotation_address(quotation, address)


def choose_delivery(quotation, order: dict) -> None:
	"""The delivery options the cart would offer at this address, with the cart's prices: the program names one."""
	found = get_cart_shipping_options(quotation)
	wanted, options = order["delivery_option"], found.get("options") or []
	# A reseller's program may have named it for years, while the shop offered it as a delivery (shipping/collected.py).
	if wanted and is_collected(wanted):
		raise ApiError(
			422,
			"delivery_option_unknown",
			f"{wanted} is collected in store: an order sent here is always delivered.",
			details={"field": "delivery_option"},
		)
	if found.get("unavailable"):
		raise ApiError(422, "not_deliverable", "The shop does not deliver this order to this address.")
	if not options:
		if wanted:
			raise ApiError(
				422,
				"delivery_option_unknown",
				"This order has no delivery options.",
				details={"field": "delivery_option"},
			)
		return
	choices = [
		{
			"title": option["title"],
			"amount": float(option.get("amount") or 0),
			"provider": option.get("provider"),
		}
		for option in options
	]
	if not wanted:
		raise ApiError(
			422,
			"delivery_option_required",
			"Name one of the delivery options of this order.",
			details={"field": "delivery_option", "options": choices},
		)
	if wanted not in [choice["title"] for choice in choices]:
		raise ApiError(
			422,
			"delivery_option_unknown",
			f"{wanted} is not a delivery option of this order.",
			details={"field": "delivery_option", "options": choices},
		)
	choose_delivery_option(quotation, wanted)


def accept_terms(quotation, order: dict) -> None:
	"""Where the shop names terms of sale, the program accepts them in so many words, and the order keeps them."""
	terms = get_checkout_terms()
	if not terms:
		return
	if not order["accept_terms"]:
		raise ApiError(
			422,
			"terms_not_accepted",
			"This shop has terms of sale: send accept_terms true once the person who orders has accepted them.",
			details={"field": "accept_terms", "terms": terms},
		)
	record_acceptance(quotation, True)


def payment_terms_of(quotation) -> str:
	"""The customer's own terms, as the shop offers them: on account, else a transfer. Never a card."""
	offered = get_checkout_payment_methods(quotation, strict=True)
	for method in (ACCOUNT, TRANSFER):
		if method in offered:
			return method
	raise ApiError(
		422,
		"no_payment_terms",
		"This shop offers this customer no payment on account or by transfer for orders.",
	)


# ---------------------------------------------------------------------------------------------
# The merchant's click
# ---------------------------------------------------------------------------------------------


def settle_a_confirmed_draft(doc, method=None) -> None:
	"""A draft the API sent is placed unpaid and unbilled; its submit, by the merchant, asks for the money as the cart's
	checkout does: a transfer is held with its payment request, an account order is billed."""
	if not cint(doc.get(VIA_API_FIELD)) or doc.flags.partner_order_placed:
		return
	mode = doc.get("custom_ecommerce_payment_mode")
	with print_language(doc.get("language")), system_user_session():
		if mode == TRANSFER:
			hold_for_payment(doc)
		elif mode == ACCOUNT:
			create_sales_invoice(doc, ACCOUNT, 0, None)
			doc.reload()  # the form of a desk submit shows the status the invoice gave


# ---------------------------------------------------------------------------------------------
# What is answered


def describe(sales_order, method: str, access, dry_run: bool) -> dict:
	"""The order as the cart's checkout made it. A dry run says what a real order would be, and has no id."""
	made = v1._order(sales_order)
	confirmed = bool(access.auto_confirm_orders)
	if dry_run:
		made.update({"id": None, "status": None, "modified": None, "submitted": confirmed})
	made.update(
		{
			"amount_due": flt(get_charge_amount(sales_order)),
			"dry_run": dry_run,
			"awaiting_confirmation": not confirmed if dry_run else sales_order.docstatus == 0,
			"payment_method": method,
			"delivery_option": sales_order.get("custom_delivery_option") or None,
			"delivery_charge": float(sales_order.get("custom_delivery_charge") or 0),
			"taxes_total": float(sales_order.total_taxes_and_charges or 0),
			"lines": [
				{
					"item_code": line.item_code,
					"name": line.item_name,
					"qty": float(line.qty),
					"unit": line.uom,
					"price": float(line.rate),
					"amount": float(line.amount),
				}
				for line in sales_order.items
			],
		}
	)
	return made


# ---------------------------------------------------------------------------------------------
# GET /addresses: where an order may go


def list_addresses(access, args, rest) -> dict:
	"""The customer's own enabled addresses and nothing of anyone else's: the program picks one by its id."""
	link, address = frappe.qb.DocType("Dynamic Link"), frappe.qb.DocType("Address")
	rows = (
		frappe.qb.from_(address)
		.join(link)
		.on((link.parent == address.name) & (link.parenttype == "Address"))
		.where(
			(link.link_doctype == "Customer") & (link.link_name == access.customer) & (address.disabled == 0)
		)
		.select(
			address.name,
			address.address_title,
			address.address_type,
			address.address_line1,
			address.address_line2,
			address.pincode,
			address.city,
			address.country,
			address.is_primary_address,
			address.is_shipping_address,
		)
		.distinct()
		.orderby(address.name)
		.limit(200)
		.run(as_dict=True)
	)
	return {
		"addresses": [
			{
				"id": row.name,
				"title": row.address_title,
				"type": row.address_type,
				"line1": row.address_line1,
				"line2": row.address_line2 or None,
				"postcode": row.pincode or None,
				"city": row.city,
				"country": row.country,
				"billing_default": bool(row.is_primary_address),
				"shipping_default": bool(row.is_shipping_address),
			}
			for row in rows
		]
	}
