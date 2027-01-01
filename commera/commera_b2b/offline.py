# //// Neoffice — added file (no upstream equivalent). Paying without a gateway: before shipping, or on account.
"""Offline settlements of the checkout (webshop's offline_payment.py, ported).

A transfer order waits On Hold with a Payment Request until the money is in; an account order ships normally.
"""

from contextlib import contextmanager, nullcontext
from urllib.parse import urlencode

import frappe
from bwh_payments_core.contract import PaymentGatewayBase
from frappe import _, _lt
from frappe.utils.data import cint, cstr, flt, getdate

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b.method_display import get_first_name, get_own_name
from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE
from commera.platform.roles import COMMERA_ADMIN
from commera.platform.session import system_user_session

TRANSFER = "Transfer Before Shipping"
ACCOUNT = "On Account"
GIFT_CARD = "Gift Card"  # a cart its gift card pays in full (commera_loyalty): nothing to charge
LOYALTY = "Loyalty Points"  # a cart the shopper's points pay in full (commera_loyalty)
PICKUP = "Pay at Pickup"  # an order collected in store, paid there when its buyer comes for it (orders/neo_pickup.py)
OFFLINE_METHODS = (TRANSFER, ACCOUNT, GIFT_CARD, LOYALTY, PICKUP)
UNPAID_AT_FIRST = (TRANSFER, ACCOUNT, PICKUP)  # the money comes after the order, or never
# The buyer reads these names on the checkout, translated by sdk/checkout.py: listed for the template.
METHOD_TITLES = (
	_lt("Transfer Before Shipping"),
	_lt("Bank Transfer"),
	_lt("On Account"),
	_lt("Gift Card"),
	_lt("Loyalty Points"),
	_lt("Pay at Pickup"),
)
# The method the buyer chose on the checkout, kept on the cart until the confirmation places it.
CHOICE_FIELD = "custom_offline_method"
SETTLING_ROLES = ("Accounts User", "Accounts Manager", "Sales User", "Sales Manager", "System Manager")


class OfflineMethod(PaymentGatewayBase):
	"""A method with no provider: the order is placed and the money comes later."""

	commera_webhook = False

	def create_session(self, amount, currency, reference=None, customer=None, return_url=None):
		frappe.throw(_("{0} places the order without a payment page.").format(_(self.label)))

	def get_payment_status(self, session_id: str) -> str:
		return "Pending"

	def refund_payment(self, session_id: str, amount: float, currency: str | None = None):
		frappe.throw(_("Refund this order with a Payment Entry."))

	def handle_webhook(self, payload: bytes, headers: dict):
		return None


class TransferBeforeShipping(OfflineMethod):
	label = TRANSFER
	description = "The order waits until the bank transfer arrives. Nothing ships before."


class OnAccount(OfflineMethod):
	label = ACCOUNT
	description = "Resellers buy now and pay on their invoice terms."


class PayAtPickup(OfflineMethod):
	label = PICKUP
	description = "The buyer orders without paying and pays in store, in cash, by card or by TWINT."


def is_offline(payment_mode: str | None) -> bool:
	return (payment_mode or "").strip() in OFFLINE_METHODS


def is_carried(order) -> bool:
	"""Whether a parcel leaves for this order, or this cart, which may be a summary of it read without its lines."""
	from commera.neo_cart_charges import has_nothing_to_ship

	if not order:
		return True
	if not order.get("items"):
		lines = frappe.get_all("Quotation Item", filters={"parent": order.name}, fields=["item_code"])
		order = frappe._dict(items=lines)
	return not has_nothing_to_ship(order)


def get_method_name(method: str | None, order=None) -> str:
	"""The name the buyer reads: the merchant's, else ours. A transfer is awaited « before shipping » only where something ships:
	not for a course."""
	if name := method and get_own_name(get_method_settings(method)):
		return name
	if method == TRANSFER and not is_carried(order):
		return _("Bank Transfer")
	return get_first_name(method)


def describe_method(method: str, cart) -> dict:
	"""What the checkout says of a method beside upstream's words: its name for a buyer, whether its button places an order that
	is paid later, how one pays at the counter."""
	return {
		"is_paid_later": is_offline(method),
		"note": get_payment_detail(PICKUP) if method == PICKUP else None,
		**({} if method == COD_PAYMENT_MODE else {"title": get_method_name(method, cart)}),
	}


def get_payment_detail(method: str | None, order=None) -> str | None:
	"""The line of the order e-mail saying how the order is to be paid; None for a provider's method, paid already."""
	if not is_offline(method):
		return None
	if method == ACCOUNT:
		return _("Payable on account")
	if method == GIFT_CARD:
		return _("Paid by gift card")
	if method == LOYALTY:
		return _("Paid with loyalty points")
	if method == PICKUP:
		return _("To pay in store: cash, card or TWINT")
	settings = get_method_settings(method)
	if instructions := settings and settings.get("instructions"):
		return instructions
	if not is_carried(order):
		return _("To be paid by bank transfer")
	return _("To be paid by bank transfer before shipping")


def get_payment_help(sales_order: str, method: str | None) -> dict:
	"""What a buyer reads of the payment of their order: its method by name, and for a transfer or account order how to pay
	it, with the payment slip once due. Nothing of these two once it is cancelled or paid: it asked for the money again."""
	from commera.orders.early_discount import tell_buyer

	help_ = {
		"payment_name": get_method_name(method) or None,
		"payment_instructions": None,
		"payment_slip_url": None,
	}
	if method not in (TRANSFER, ACCOUNT, PICKUP):
		return help_
	order = frappe.get_doc("Sales Order", sales_order)
	help_["payment_name"] = get_method_name(method, order)
	if count_still_owed(order):
		help_["payment_instructions"] = get_payment_detail(method, order)
		if early := tell_buyer(order):
			help_["payment_instructions"] += "\n{label} · {amount} · {until}".format(**early)
		if method == PICKUP:
			return help_
		help_["payment_slip_url"] = get_order_to_pay_url(order) or None
	return help_


def count_still_owed(order) -> float:
	"""What the money received leaves to pay, read without the order's lock: a page only shows it.
	Money sent back is not asked again."""
	from commera.neo_order_access import read_exchange_dues
	from commera.orders.neo_payments import read_credited_off
	from commera.orders.packages import payable_total
	from commera.orders.payments import read_order_payments_detail
	from commera.refunds import is_cancelled

	if is_cancelled(order):
		return 0.0
	if cstr(order.name) in (dues := read_exchange_dues([order.name])):
		return dues[cstr(order.name)]
	precision = frappe.get_precision("Sales Order", "grand_total", order.currency)
	received = sum(flt(row["amount"]) for row in read_order_payments_detail(order.name))
	credited = read_credited_off([order.name]).get(order.name, 0)
	return max(flt(payable_total(order) - received - credited, precision), 0.0)


def get_method_settings(method: str):
	settings_doctype = frappe.get_cached_value(PROFILE_DOCTYPE, method, "gateway_settings")
	# The profile of a connector that is gone is kept: the orders it paid are still read.
	if not settings_doctype or not frappe.db.exists("DocType", settings_doctype, cache=True):
		return None
	return frappe.get_cached_doc(settings_doctype)


def remember_offline_choice(quotation, method: str | None):
	frappe.db.set_value("Quotation", quotation.name, CHOICE_FIELD, method or "", update_modified=False)
	quotation.set(CHOICE_FIELD, method or "")


def place_offline_order(quotation_name: str, method: str, *, partner_order: dict | None = None):
	"""Place the cart's order outside any gateway, as the buyer chose it on the checkout."""
	# //// Neoffice — the checkout engine moved out of commera.api.storefront.browser_checkout (upstream's decomposition of the API
	# modules, which leaves no upward imports in the domain modules): each helper is read from its new module.
	from commera.buyer_standing import check_buyer_standing  # it imports this module
	from commera.checkout.addresses import validate_checkout_addresses, validate_persisted_address_countries
	from commera.checkout.approval import validate_cod_total, validate_reviewed_checkout
	from commera.checkout.gateways import get_checkout_payment_methods
	from commera.checkout.item_price_guard import skip_auto_item_price
	from commera.checkout.placement import place_order
	from commera.checkout.refusals import refuse_payment
	from commera.checkout.review import (
		drop_refused_codes,
		update_delivery_charges,
		validate_cart,
		validate_cart_hooks,
		validate_cart_market,
		validate_invoice_currency,
	)
	from commera.checkout.session import recheck_cart_checkout
	from commera.commera_b2b.method_rules import PLAN_FIELD, apply_method_fee, choose_installment_plan
	from commera.commera_b2b.terms import require_accepted_terms

	quotation = frappe.get_doc("Quotation", quotation_name, for_update=True)
	quotation.flags.partner_order = bool(partner_order)
	# //// Neoffice — as place_cod_order does: no payment may be in progress on the cart being ordered.
	recheck_cart_checkout(quotation, set())
	# A crafted confirmation link must never order on a method the buyer did not choose.
	if quotation.get(CHOICE_FIELD) != method:
		refuse_payment(_("Choose your payment method on the checkout page."), quotation_name)
	validate_persisted_address_countries(quotation)
	validate_cart_market(quotation)
	# As place_cod_order: the confirmation can be posted without the checkout page.
	validate_checkout_addresses(quotation)
	validate_reviewed_checkout(quotation)
	require_accepted_terms(quotation)
	quotation.flags.strict_plugin_fees = True
	drop_refused_codes(quotation)
	update_delivery_charges(quotation)
	# //// Neoffice — the plan chosen on the checkout must still hold for the total this order is placed for.
	choose_installment_plan(quotation, method, quotation.get(PLAN_FIELD) if method == ACCOUNT else None)
	apply_method_fee(quotation, method)  # //// Neoffice — the surcharge of the chosen method (method_rules)
	validate_cart(quotation)
	validate_cart_hooks(quotation)  # //// Neoffice — split from validate_cart by upstream's checkout refactor
	if method not in get_checkout_payment_methods(quotation, strict=True):
		refuse_payment(_("This payment method is not available for your order."), quotation_name)
	validate_invoice_currency(quotation)
	check_buyer_standing(quotation, method)

	with system_user_session(), skip_auto_item_price():
		validate_cod_total(quotation)
	sales_order = place_order(quotation, method, partner_order=partner_order)  # //// Neoffice — an API order
	# //// Neoffice — a draft is not held for payment: the merchant's click only submits it.
	if method == TRANSFER and not (partner_order and partner_order["draft"]):
		with system_user_session():
			hold_for_payment(sales_order)
	return sales_order


def set_order_payment_terms(sales_order, method: str, quotation=None):
	"""ERPNext drops the template when it maps the cart: the order takes its method's, else its customer's. An account
	order takes the one of the installment plan the buyer chose."""
	from commera.commera_b2b.method_rules import PLAN_FIELD, find_plan

	settings = is_offline(method) and get_method_settings(method)
	if not settings:
		return
	template = settings.get("payment_terms_template")
	if (
		not template
		and method in (ACCOUNT, TRANSFER)
		and not (quotation and quotation.get("commera_is_b2b_quote"))
	):
		# //// Neoffice — a cart falls due as the customer's terms say today, not the day it was opened; a quote keeps
		# those agreed on it.
		from erpnext.accounts.party import get_payment_terms_template

		template = get_payment_terms_template(sales_order.customer, "Customer", sales_order.company)
	plan = method == ACCOUNT and find_plan(
		settings, sales_order.get(PLAN_FIELD) or (quotation and quotation.get(PLAN_FIELD))
	)
	if plan:
		template = plan.payment_terms_template
		if sales_order.meta.has_field(PLAN_FIELD):
			sales_order.set(PLAN_FIELD, plan.name)
	if template:
		# //// Neoffice — the schedule is built here, not left empty for ERPNext to build. With "Automatically Fetch
		# Payment Terms from Order/Quotation" on (osiris has it), ERPNext refills an empty schedule of an order from
		# its quote, whose schedule is one row and which has no template: the terms of the method were lost.
		from erpnext.controllers.accounts_controller import get_payment_terms

		sales_order.payment_terms_template = template
		sales_order.set(
			"payment_schedule",
			get_payment_terms(
				template,
				sales_order.transaction_date,
				flt(sales_order.rounded_total or sales_order.grand_total),
				flt(sales_order.base_rounded_total or sales_order.base_grand_total),
			)
			or [],
		)


def take_order_terms(invoice, method=None):
	"""Sales Invoice before_validate: a new invoice of an account order falls due as the order said, and one of a store order
	keeps the discount for an early payment its buyer read on it, unless an accountant chose other terms."""
	from erpnext.accounts.party import get_payment_terms_template

	from commera.orders.early_discount import get_templates_with_discount
	from commera.sdk import STORE_ORDER_TYPE

	names = list({row.sales_order for row in invoice.items if row.sales_order})
	if not names or invoice.get("is_return") or not invoice.is_new():
		return
	orders = frappe.get_all(
		"Sales Order",
		filters={"name": ("in", names), "order_type": STORE_ORDER_TYPE},
		fields=["name", "payment_terms_template as template", "custom_ecommerce_payment_mode as mode"],
	)
	move_passed_days(invoice, [order.name for order in orders if not order.template])
	orders = [order for order in orders if order.template]
	given, kept = get_templates_with_discount([order.template for order in orders]), set()
	# An invoice of several orders gives a discount when all of them do.
	alike = len(orders) == len(names) and len({order.template for order in orders}) == 1
	if given and alike:
		usual = get_payment_terms_template(invoice.customer, "Customer", invoice.company)
		chosen = invoice.payment_terms_template
		if not has_typed_terms(invoice, usual, names):
			kept = given & {chosen} if chosen and chosen != usual else given
	templates = {
		order.template
		for order in orders
		if order.template in kept or (order.mode == ACCOUNT and (alike or order.template not in given))
	}
	if len(templates) == 1:
		invoice.payment_terms_template = templates.pop()
		invoice.set("payment_schedule", [])
		invoice.due_date = None


def move_passed_days(invoice, orders: list[str]):
	"""With "Automatically Fetch Payment Terms from Order/Quotation" on, ERPNext copies the due days of an order without
	terms, often the day it was placed: once the last one had passed, it refused the invoice, and the money with it. Only
	that one moves. A day an accountant typed stays as it is."""
	today = getdate(invoice.posting_date)
	last = max((row for row in invoice.payment_schedule if row.due_date), key=get_due_day, default=None)
	if not (orders and last and get_due_day(last) < today):
		return
	filters = {"parenttype": "Sales Order", "parent": ["in", orders], "due_date": last.due_date}
	if frappe.db.exists("Payment Schedule", filters):
		last.due_date = today


def get_due_day(row):
	return getdate(row.due_date)


def has_typed_terms(invoice, usual: str | None, orders: list[str]) -> bool:
	"""An accountant wrote the terms of this new invoice: neither ERPNext fills them so by itself, nor do its orders."""
	from erpnext.controllers.accounts_controller import get_payment_term_details

	def read(schedule) -> list[tuple]:
		days = ((getdate(row.due_date), row.discount_date and getdate(row.discount_date)) for row in schedule)
		kinds = ((flt(row.discount), row.discount_type if row.discount else "") for row in schedule)
		parts = zip(kinds, (flt(row.invoice_portion) for row in schedule), strict=True)
		return sorted(map(str, zip(days, parts, strict=True)))

	today = invoice.posting_date or getdate()
	filled = [] if usual else [frappe._dict(due_date=today, invoice_portion=100)]
	if invoice.payment_terms_template:
		template = frappe.get_cached_doc("Payment Terms Template", invoice.payment_terms_template)
		filled = [get_payment_term_details(term, today) for term in template.terms]
	fields = ["parent", "due_date", "discount_date", "invoice_portion", "discount", "discount_type"]
	theirs = frappe.get_all(
		"Payment Schedule", {"parenttype": "Sales Order", "parent": ["in", orders]}, fields
	)
	if not (written := read(invoice.payment_schedule)):
		days = {getdate(), getdate(today), *(getdate(row.due_date) for row in [*filled, *theirs])}
		return bool(invoice.due_date) and getdate(invoice.due_date) not in days
	told = [read([row for row in theirs if row.parent == order]) for order in orders]
	return written not in (read(filled), *told)


def hold_for_payment(sales_order):
	sales_order.reload()
	sales_order.update_status("On Hold")
	raise_payment_request(sales_order)


def get_qr_modes(company: str | None = None) -> list:
	"""The enabled modes of payment a Swiss QR bill is drawn for, on a regular IBAN: an order has no invoice
	number yet, and a QR-IBAN takes no bill without a reference. With a company, only the modes that have an
	account of it: another company's bank must not end up on this shop's bill."""
	if not frappe.get_meta("Mode of Payment").has_field("is_swiss_iban"):
		return []
	filters = {"enabled": 1, "is_swiss_iban": 1}
	modes = frappe.get_all("Mode of Payment", filters=filters, order_by="name", pluck="name")
	if not company or not modes:
		return modes
	with_account = frappe.get_all(
		"Mode of Payment Account",
		filters={"parent": ["in", modes], "company": company, "default_account": ["is", "set"]},
		pluck="parent",
	)
	return [mode for mode in modes if mode in with_account]


def get_qr_mode(company: str | None = None) -> str | None:
	"""The mode the merchant chose, else the only one there is: the order's print draws its bill with it.
	A chosen mode switched off since, or without an account of the company, is left out: ERPNext refuses a
	payment request on it, and the order must still be taken."""
	modes = get_qr_modes(company)
	settings = get_method_settings(TRANSFER)
	chosen = settings and settings.get("mode_of_payment")
	if chosen in modes:
		return chosen
	if chosen:
		frappe.log_error(
			"Transfer order without a QR bill",
			f"The mode of payment {chosen} is switched off, or has no account of {company}: choose another one in the transfer settings.",
		)
	return modes[0] if len(modes) == 1 else None


def raise_payment_request(sales_order) -> str:
	"""The demand to pay: ERPNext's Payment Request on the order, never an invoice before the money."""
	# //// Neoffice — upstream moved get_order_due out of the admin API module, into the invoicing domain module.
	from commera.orders.invoicing import get_order_due  # what a gift card paid is not asked again

	request = frappe.get_doc(
		{
			"doctype": "Payment Request",
			"payment_request_type": "Inward",
			"transaction_date": sales_order.transaction_date,
			"reference_doctype": "Sales Order",
			"reference_name": sales_order.name,
			# Left out, ERPNext takes the default company and refuses an order of any other company.
			"company": sales_order.company,
			"party_type": "Customer",
			"party": sales_order.customer,
			"grand_total": get_order_due(sales_order),
			"currency": sales_order.currency,
			# No gateway channel: ERPNext would otherwise e-mail a "pay online" link to a page we do not have.
			"payment_channel": "",
			# The QR bill on the order's print is drawn with the request's mode of payment.
			"mode_of_payment": get_qr_mode(sales_order.company),
			"subject": _("Order {0}").format(sales_order.name),
		}
	)
	request.flags.ignore_permissions = True
	# The shop's confirmation carries the order to pay. ERPNext 16 mails a request without a gateway too, and draws
	# its PDF inside the buyer's own request: a second mail, and a checkout that waits on the print with its locks.
	request.flags.mute_email = True
	request.insert()
	request.submit()
	return request.name


def get_open_request(sales_order_name: str) -> str | None:
	return frappe.db.get_value(
		"Payment Request",
		{
			"reference_doctype": "Sales Order",
			"reference_name": sales_order_name,
			"docstatus": 1,
			"status": ("!=", "Paid"),
		},
		"name",
	)


def get_order_print_format() -> str:
	"""The ERP's own print of an order: on a Swiss site it carries the QR bill of the money still asked."""
	return frappe.get_meta("Sales Order").default_print_format or "Standard"


def get_order_to_pay_url(sales_order) -> str | None:
	"""Where the buyer of a transfer order downloads it while money is still due."""
	from commera.orders.invoicing import (
		get_order_due,  # //// Neoffice — moved by upstream, see raise_payment_request
	)

	if sales_order.docstatus != 1 or sales_order.custom_ecommerce_payment_mode != TRANSFER:
		return None
	if get_order_due(sales_order) <= 0:
		return None
	query = urlencode(
		{"doctype": "Sales Order", "name": sales_order.name, "format": get_order_print_format()}
	)
	return f"/api/method/frappe.utils.print_format.download_pdf?{query}"


def is_waiting_for_transfer(sales_order) -> bool:
	return sales_order.custom_ecommerce_payment_mode == TRANSFER and sales_order.status == "On Hold"


@contextmanager
def transfer_hold_lifted(sales_order):
	"""ERPNext refuses to invoice an order On Hold: lifted while the money is booked, back if some is due."""
	from commera.orders.invoicing import (
		get_order_due,  # //// Neoffice — moved by upstream, see raise_payment_request
	)

	held = is_waiting_for_transfer(sales_order)
	if held:
		sales_order.update_status("Draft")
	yield
	if held:
		sales_order.reload()
		if get_order_due(sales_order) > 0 and sales_order.status != "On Hold":
			sales_order.update_status("On Hold")


def link_transfer_request(payment_entry, method=None):
	"""Payment Entry before_submit: the money of a transfer order is booked against its Payment Request, so ERPNext
	updates the request itself, and reopens it if the entry is cancelled."""
	if payment_entry.payment_type != "Receive":
		return
	for row in payment_entry.references:
		# The one whose button was pressed: an order may ask for a deposit and for the rest apart.
		clicked = frappe.flags.settled_request
		if (row.get("payment_request") and not clicked) or not (order := get_referenced_order(row)):
			continue
		if not (request := clicked or get_open_request(order)):
			continue
		# ERPNext refuses more than the request still asks.
		outstanding = frappe.db.get_value("Payment Request", request, "outstanding_amount")
		if flt(row.allocated_amount) <= flt(outstanding):
			row.payment_request = request


def get_referenced_order(row) -> str | None:
	"""The transfer order this Payment Entry line pays, directly or through its invoice."""
	if row.reference_doctype == "Sales Order":
		order = row.reference_name
	elif row.reference_doctype == "Sales Invoice":
		filters = {"parent": row.reference_name, "sales_order": ("is", "set")}
		order = frappe.db.get_value("Sales Invoice Item", filters, "sales_order")
	else:
		return None
	mode = order and frappe.db.get_value("Sales Order", order, "custom_ecommerce_payment_mode")
	return order if mode == TRANSFER else None


def release_paid_transfer_order(sales_order_name: str):
	"""Once the whole order is paid, it may ship: the hold goes."""
	from commera.orders.invoicing import (
		get_order_due,  # //// Neoffice — moved by upstream, see raise_payment_request
	)

	order = frappe.get_doc("Sales Order", sales_order_name)
	if order.docstatus != 1 or order.custom_ecommerce_payment_mode != TRANSFER:
		return
	recount_requested_money(order)
	if order.status == "On Hold" and get_order_due(order) <= 0:
		order.update_status("Draft")


def recount_requested_money(order):
	"""ERPNext 16 calls an order « To Pay » while its Payment Request waits, and reads that request again only when money
	is booked on the order itself. The shop books it on the invoice: a paid order stayed « To Pay », and out of the
	orders to prepare. ERPNext 15 has no such state."""
	if hasattr(order, "set_advance_payment_status"):
		order.set_advance_payment_status()


def release_orders_paid_by(payment_entry, method=None):
	"""Payment Entry on_submit: money booked by hand or by a bank statement releases the order too."""
	for order in read_paid_orders(payment_entry):
		release_paid_transfer_order(order)


def hold_orders_unpaid_by(payment_entry, method=None):
	"""Payment Entry on_cancel: an order that owes its money again waits for it as on the day it was placed."""
	from commera.commera_b2b.customizations import SALES_ORDER_FIELD  # it imports this module

	if payment_entry.payment_type != "Receive":
		return
	# ERPNext empties the lines of a payment when its invoice is cancelled, and a reconciliation moves them to another
	# invoice: the order the money came for is still written on the entry.
	orders = {*read_paid_orders(payment_entry), payment_entry.get(SALES_ORDER_FIELD)}
	for order in sorted(filter(None, orders)):
		if frappe.db.exists("Sales Order", order):  # its payment outlives an order that was deleted
			hold_unpaid_transfer_order(order)


def hold_unpaid_transfer_order(sales_order_name: str):
	"""Nothing ships before the whole order is paid: a part still owed holds what is left to send."""
	from commera.orders.invoicing import (
		get_order_due,  # //// Neoffice — moved by upstream, see raise_payment_request
	)

	order = frappe.get_doc("Sales Order", sales_order_name)
	if order.docstatus != 1 or order.custom_ecommerce_payment_mode != TRANSFER:
		return
	recount_requested_money(order)
	if order.status in ("On Hold", "Closed") or flt(order.per_delivered) >= 100:
		return
	if get_order_due(order) > 0:
		order.update_status("On Hold")


def read_paid_orders(payment_entry) -> list[str]:
	"""The orders this money pays, directly or through their invoices."""
	if payment_entry.payment_type != "Receive":
		return []
	orders = {
		row.reference_name for row in payment_entry.references if row.reference_doctype == "Sales Order"
	}
	invoices = [
		row.reference_name for row in payment_entry.references if row.reference_doctype == "Sales Invoice"
	]
	if invoices:
		orders.update(
			frappe.get_all(
				"Sales Invoice Item",
				filters={"parent": ("in", invoices), "sales_order": ("is", "set")},
				pluck="sales_order",
			)
		)
	return sorted(orders)


@frappe.whitelist(methods=["POST"])
def settle(payment_request: str, amount: float | None = None):
	"""Book the money of a transfer order from its Payment Request, as the page of the order does: ERPNext's own "Set as
	Paid" fails on an order On Hold, and takes any discount off whatever arrived. `amount`: what the request asks unless said."""
	from commera.orders.invoicing import book_order_payment, get_order_due
	from commera.orders.payment_modes import TRANSFER_METHOD
	from commera.orders.payments import can_record_payment

	request = get_request_to_settle(payment_request)
	order = get_transfer_order(request)
	# Who sells may say the transfer arrived, though they write no Payment Entry of their own.
	with nullcontext() if order and can_record_payment(order.name) else system_user_session():
		if order:
			due = get_order_due(order)
			arrived = read_asked(request, order, due) if amount is None else flt(amount)
			frappe.flags.settled_request = request.name  # see link_transfer_request
			try:
				book_order_payment(order.name, arrived, TRANSFER_METHOD, due)
			finally:
				frappe.flags.settled_request = None
		else:
			settle_as_erpnext(request, amount)
	return {"status": frappe.db.get_value("Payment Request", payment_request, "status")}


def settle_as_erpnext(request, amount: float | None = None):
	"""The request of an order that awaits no transfer: ERPNext's own « Set as Paid », for all that arrived."""
	from commera.orders.early_discount import keep_whole

	if amount is not None:
		asked = flt(request.outstanding_amount)
		if flt(amount) <= 0:
			frappe.throw(_("Payment amount must be greater than zero."))
		if flt(amount) > asked:
			frappe.throw(_("Payment amount cannot exceed the due balance of {0}.").format(asked))
		request.outstanding_amount = flt(amount)
	rate = frappe.db.get_value(request.reference_doctype, request.reference_name, "conversion_rate")
	if request.reference_doctype == "Sales Order":
		order = frappe.get_doc("Sales Order", request.reference_name)
		if order.status == "On Hold":  # ERPNext bills none
			order.update_status("Draft")
	draw = request.create_payment_entry

	def draw_whole(submit=True):
		entry = draw(submit=False)
		keep_whole(entry, 1 if entry.paid_from_account_currency == entry.company_currency else rate)
		if submit:
			entry.insert(ignore_permissions=True)
			entry.submit()
		return entry

	request.create_payment_entry = draw_whole
	request.set_as_paid()


def get_request_to_settle(name: str):
	frappe.only_for((*SETTLING_ROLES, COMMERA_ADMIN))
	request = frappe.get_doc("Payment Request", name)
	if request.docstatus != 1:
		frappe.throw(_("This payment request is not submitted."))
	if request.status == "Paid":
		frappe.throw(_("This payment request is already settled."))
	return request


def read_asked(request, order, due: float) -> float:
	"""What the request still asks for, in the currency of the order: a deposit asks for less than the order owes."""
	asked = flt(request.outstanding_amount)
	if request.party_account_currency and request.party_account_currency != order.currency:
		asked /= flt(order.conversion_rate) or 1
	return due if not asked or asked > due - 0.02 else flt(asked, order.precision("grand_total"))


def get_transfer_order(request):
	if request.reference_doctype != "Sales Order":
		return None
	order = frappe.get_doc("Sales Order", request.reference_name)
	return order if order.custom_ecommerce_payment_mode == TRANSFER else None


@frappe.whitelist(methods=["GET"])
def read_request(payment_request: str) -> dict:
	"""What the window of « Payment received » offers: all that is due, and what settles it with its discount."""
	from commera.orders.early_discount import read_offer
	from commera.orders.invoicing import get_order_due

	request = get_request_to_settle(payment_request)
	if not (order := get_transfer_order(request)):
		return {"due": flt(request.outstanding_amount), "currency": request.currency, "early_discount": None}
	due = get_order_due(order)
	asked = read_asked(request, order, due)
	offer = read_offer(order, due) if asked == due else None
	return {"due": asked, "currency": order.currency, "early_discount": offer}
