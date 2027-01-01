# //// Neoffice — added file (no upstream equivalent)
"""Each selling Shipping Rule of the ERP is a delivery option of the shop, priced by the rule itself."""

import frappe
from frappe.utils.data import cint, cstr

from commera.platform.store_config import get_store_company
from commera.shipping.coverage import get_store_shipping_rule
from commera.shipping.pricing import clear_enabled_services
from commera.shipping.providers import is_offline_provider

SERVICE = "Shipping Service"
OFFER_FIELD = "custom_offer_in_shop"
PLACE_FIELD = "commera_collected_at"  # //// Neoffice — its buyers come to the shop (collected.py)
TEXT_FIELD = "description"  # //// Neoffice — the rule's explanation, shown under its option at checkout


def is_offered(rule, prices_others: bool | None = None) -> bool:
	"""The store rule, and a table whose bands price other options, are not options themselves."""
	if prices_others is None:
		prices_others = any(row.get("shipping_service") for row in rule.get("conditions"))
	return bool(
		rule.shipping_rule_type == "Selling"
		and not rule.disabled
		and cint(rule.get(OFFER_FIELD))
		and not prices_others
		and rule.name != get_store_shipping_rule()
		# A rule of another company prices no cart of the shop: its option would only refuse the orders.
		and rule.company == (get_store_company() or rule.company)
	)


def sync_rule_service(doc, method=None):
	# A rule can be saved by a patch before the fields are installed.
	if not frappe.get_meta(SERVICE).has_field("custom_shipping_rule"):
		return
	name = frappe.db.get_value(SERVICE, {"custom_shipping_rule": doc.name})
	if not name:
		ensure_rule_service(doc)
	# The shop's own switch on the option stays, unless the rule itself changes its mind.
	elif any(doc.has_value_changed(fieldname) for fieldname in ("disabled", "company", OFFER_FIELD)):
		frappe.db.set_value(SERVICE, name, "enabled", cint(is_offered(doc) and not is_collected(name)))
		clear_enabled_services()
	# //// Neoffice — the rule's text follows the option, unless the shop wrote its own on the option.
	if name and doc.meta.has_field(TEXT_FIELD) and doc.has_value_changed(TEXT_FIELD):
		before = doc.get_doc_before_save()
		current = cstr(frappe.db.get_value(SERVICE, name, TEXT_FIELD)).strip()
		if not current or current == cstr(before and before.get(TEXT_FIELD)).strip():
			frappe.db.set_value(SERVICE, name, TEXT_FIELD, cstr(doc.get(TEXT_FIELD)).strip() or None)
			clear_enabled_services()


def is_collected(option: str) -> bool:
	return bool(
		frappe.get_meta(SERVICE).has_field(PLACE_FIELD) and frappe.db.get_value(SERVICE, option, PLACE_FIELD)
	)


def get_collected_values(rule: str) -> dict:
	from commera.shipping import collected  # it opens places, which read the shop's prices

	place = collected.read_record()[collected.COLLECTED].get(rule) if collected.has_place_field() else None
	return {"enabled": 0, PLACE_FIELD: place} if place and frappe.db.exists("Warehouse", place) else {}


def ensure_rule_service(rule) -> str | None:
	"""Create the option of an offered rule that has none; returns its name when created now."""
	if frappe.db.exists(SERVICE, {"custom_shipping_rule": rule.name}) or not is_offered(rule):
		return None
	return create_rule_service(rule)


def get_rules_to_offer() -> list:
	"""The offered rules that have no option yet."""
	fields = ["name", "label", "company", "shipping_rule_type", "disabled", OFFER_FIELD]
	if frappe.get_meta("Shipping Rule").has_field(TEXT_FIELD):
		fields.append(TEXT_FIELD)  # //// Neoffice — the rule's text comes with its option
	rules = frappe.get_all(
		"Shipping Rule",
		filters={"shipping_rule_type": "Selling", "disabled": 0},
		fields=fields,
		order_by="creation asc",
	)
	banded = frappe.get_all(
		"Shipping Rule Condition",
		filters={"parenttype": "Shipping Rule", "shipping_service": ["is", "set"]},
		pluck="parent",
	)
	linked = frappe.get_all(
		SERVICE, filters={"custom_shipping_rule": ["is", "set"]}, pluck="custom_shipping_rule"
	)
	return [rule for rule in rules if rule.name not in linked and is_offered(rule, rule.name in banded)]


def create_missing_rule_services() -> list[str]:
	"""One option for each offered rule that has none; returns the names created."""
	# An option taken back was there before: the migration's undo deletes only the ones made here.
	known = set(frappe.get_all(SERVICE, pluck="name"))
	named = [create_rule_service(rule) for rule in get_rules_to_offer()]
	return [name for name in named if name not in known]


# //// Neoffice — added function: an option made before its rule's text was carried gets the text, if it has none.
def fill_empty_texts() -> list[str]:
	"""The migration's shipping step: the text of each rule goes under its option when the option has none."""
	if not frappe.get_meta("Shipping Rule").has_field(TEXT_FIELD):
		return []
	filled = []
	for option in frappe.get_all(
		SERVICE,
		filters={"custom_shipping_rule": ["is", "set"]},
		fields=["name", "custom_shipping_rule", TEXT_FIELD],
	):
		text = cstr(frappe.db.get_value("Shipping Rule", option.custom_shipping_rule, TEXT_FIELD)).strip()
		if text and not cstr(option.get(TEXT_FIELD)).strip():
			frappe.db.set_value(SERVICE, option.name, TEXT_FIELD, text)
			filled.append(option.name)
	if filled:
		clear_enabled_services()
	return filled


def create_rule_service(rule) -> str:
	title = rule.label
	if frappe.db.exists(SERVICE, title) and not is_left_by_a_rule(title):
		base = title = f"{title} - {rule.company}"
		number = 1
		while frappe.db.exists(SERVICE, title) and not is_left_by_a_rule(title):
			number += 1
			title = f"{base} {number}"
	values = {"title": title, "enabled": 1, "custom_shipping_rule": rule.name}
	# //// Neoffice — the rule's own text goes under its option, as the old shop showed it.
	if text := cstr(rule.get(TEXT_FIELD)).strip():
		values[TEXT_FIELD] = text
	# //// Neoffice — its buyers come to the shop: tidied away and made again, it is no free delivery (collected.py).
	values |= get_collected_values(rule.name)
	# A title names its option: a rule made again under the same name takes back the one it left.
	exists = frappe.db.exists(SERVICE, title)
	service = frappe.get_doc(SERVICE, title) if exists else frappe.new_doc(SERVICE)
	service.update(values)
	return service.save(ignore_permissions=True).name


def is_left_by_a_rule(title: str) -> bool:
	"""An option a deleted rule left (release_rule_service): off, tied to no rule, with no carrier and no price of its
	own. One the shop prices itself, or by the bands of a rule, is not taken."""
	fields = [
		"enabled",
		"custom_shipping_rule",
		"provider",
		"backup_charge",
		"handling_fee",
		"markup_percent",
	]
	option = frappe.db.get_value(SERVICE, title, fields, as_dict=True)
	priced = option.backup_charge or option.handling_fee or option.markup_percent
	return bool(
		not option.enabled
		and not option.custom_shipping_rule
		and not priced
		and is_offline_provider(option.provider)
		and not frappe.db.exists("Shipping Rule Condition", {"shipping_service": title})
	)


def follow_renamed_rule(doc, method=None, *args):
	"""The list of options names each rule: it is read again under the new name."""
	from commera.shipping import collected

	collected.follow_renamed(*args[:2])  # //// Neoffice — what the merchant said of it
	clear_enabled_services()


def release_rule_service(doc, method=None):
	"""A deleted rule leaves its option switched off, never a link that would block the deletion."""
	if not frappe.get_meta(SERVICE).has_field("custom_shipping_rule"):
		return
	for name in frappe.get_all(SERVICE, filters={"custom_shipping_rule": doc.name}, pluck="name"):
		values = {"enabled": 0, "custom_shipping_rule": None}
		if frappe.get_meta(SERVICE).has_field(PLACE_FIELD):
			values[PLACE_FIELD] = None
		# The rule's own text goes with it; the shop's words stay, until a rule made again brings its own.
		text = cstr(doc.get(TEXT_FIELD)).strip()
		if text and text == cstr(frappe.db.get_value(SERVICE, name, TEXT_FIELD)).strip():
			values[TEXT_FIELD] = None
		frappe.db.set_value(SERVICE, name, values)
	clear_enabled_services()


def get_services_priced_by_a_rule() -> set[str]:
	"""The delivery options whose price is a Shipping Rule of the ERP that is still in use."""
	if not frappe.get_meta(SERVICE).has_field("custom_shipping_rule"):
		return set()
	rules = {
		row.name: row.custom_shipping_rule
		for row in frappe.get_all(
			SERVICE, filters={"custom_shipping_rule": ["is", "set"]}, fields=["name", "custom_shipping_rule"]
		)
	}
	in_use = {"name": ["in", list(rules.values())], "disabled": 0}
	used = set(frappe.get_all("Shipping Rule", filters=in_use, pluck="name")) if rules else set()
	return {service for service, rule in rules.items() if rule in used}
