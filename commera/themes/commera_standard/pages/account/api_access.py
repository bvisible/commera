# //// Neoffice — added file (no upstream equivalent): the buyer's API access, in their account.
import frappe
from frappe import _
from frappe.utils import fmt_money, formatdate, getdate, pretty_date

from commera.b2b.neo_settings import get_buyer_customer
from commera.commera_b2b.partner_api import access
from commera.discovery.seo import apply_title_template, default_seo
from commera.shop_contact import get_contact_link

no_cache = True

GREY = "bg-surface-gray-3 text-ink-gray-6"
GREEN = "bg-surface-green-2 text-ink-green-7"


def pill_of(state: str) -> tuple[str, str]:
	"""The word and the colours of the state, beside the title."""
	return {
		"none": (_("None"), GREY),
		"refused": (_("Not accepted"), GREY),
		"requested": (_("Pending"), "bg-surface-amber-2 text-ink-amber-8"),
		"granted": (_("Active"), GREEN),
		"key": (_("Active"), GREEN),
		"suspended": (_("Suspended"), "bg-surface-red-2 text-ink-red-8"),
	}[state]


def state_of(mine: dict | None) -> str:
	"""Which card the page draws: none, requested, refused, suspended, granted (no key yet) or key."""
	if not mine:
		return "none"
	status = mine["status"]
	if status in ("Requested", "Refused", "Suspended"):
		return status.lower()
	return "key" if mine["key_id"] else "granted"


def day(value) -> str:
	return formatdate(getdate(value), "d MMMM") if value else ""


def whole(number) -> str:
	"""A count as the shop writes its numbers: 5'000 in Switzerland."""
	return fmt_money(number, precision=0)


def what_it_allows(mine: dict) -> list[str]:
	"""What the key may do, as the shop gave it: one line a power."""
	lines = []
	if mine["scope_catalogue"]:
		lines.append(
			_("Read the catalogue, with your prices") if mine["scope_prices"] else _("Read the catalogue")
		)
	if mine["scope_stock"]:
		lines.append(
			_("Read the stock, in quantities")
			if mine["stock_as_quantity"]
			else _("Read the stock, in or out")
		)
	if mine["scope_orders"]:
		lines.append(_("Read your orders"))
	if mine["scope_send_orders"]:
		lines.append(
			_("Send orders: they are confirmed at once")
			if mine["auto_confirm_orders"]
			else _("Send orders: the shop confirms them")
		)
	return lines


def get_context(context):
	customer = get_buyer_customer()
	# Not found, not refused: an account that may not have this page learns nothing of it.
	if not access.page_is_open_to(customer):
		raise frappe.PageDoesNotExistError

	mine = access.describe(customer.name)
	state = state_of(mine)
	label, classes = pill_of(state)
	api = frappe._dict(
		state=state,
		mine=mine,
		pill_label=label,
		pill_classes=classes,
		base_url=frappe.utils.get_url("/partner/v1"),
		contract_url=frappe.utils.get_url("/partner/v1/openapi.yaml"),
		contact_link=get_contact_link(),
		requested_on=day(mine and mine["requested_on"]),
	)
	if mine and state == "key":
		api.update(
			allows=what_it_allows(mine),
			key_start=f"{mine['key_id']}…",
			key_created=day(mine["key_created_on"]),
			last_call=pretty_date(mine["last_used_on"]) if mine["last_used_on"] else _("No call yet"),
			limits=_("{0} calls a minute, {1} a day.").format(
				whole(mine["calls_per_minute"]), whole(mine["calls_per_day"])
			),
			reads_orders=bool(mine["scope_orders"]),
		)
		api.lede = (
			_("Your software reads our catalogue and sends your orders, at your prices.")
			if mine["scope_send_orders"]
			else _("Your software reads our catalogue, at your prices.")
		)
	context.api = api
	context.seo = {**default_seo(), "title": apply_title_template(_("API access")), "noindex": True}
	return context
