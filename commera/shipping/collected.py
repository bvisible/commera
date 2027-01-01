# //// Neoffice — added file (no upstream equivalent)
"""A delivery that costs nothing may be the buyer who comes to the shop, which announced a parcel. Its Shipping Rule may say so
(« Delivery mode »), never where: the merchant does, before the takeover or in Settings > Delivery. The option is then
offered no more, and its place takes pickups (pickup_places.py)."""

import frappe
from frappe import _
from frappe.contacts.doctype.address.address import get_default_address
from frappe.utils.data import cint, cstr, flt

from commera import pickup_places
from commera.commera_b2b.method_rules import GROUPS_FIELD, SHOPS_FIELD
from commera.customers.addresses import get_untranslated_address_name
from commera.localization import street
from commera.orders.erp_delivery import MODE, PICKUP, SENT
from commera.platform.store_config import get_store_company
from commera.shipping.coverage import get_store_shipping_rule
from commera.shipping.pickup import PICKUP_ADDRESS_FIELDS, get_pickup_addresses, get_pickup_warehouses
from commera.shipping.pricing import has_delivery_options
from commera.shipping.shown_total import read_bands

SERVICE = "Shipping Service"
RULE_FIELD = "custom_shipping_rule"
# The warehouse where the buyers of an option collect their order; empty, the option is a delivery.
PLACE = "commera_collected_at"
# A record beside the takeover's journal. SAID: what the merchant answered of each free rule, {rule: warehouse, or nothing
# when it is sent}. COLLECTED: {rule: warehouse} of those whose buyers come. It outlives the option and its rule: the shop still
# delivers nothing once they are tidied away.
RECORD, SAID, COLLECTED = "Collected in store", "said", "collected"
SWITCH = "store_pickup_enabled"


def is_always_free(rule) -> bool:
	"""Whether it asks nothing of any cart it takes: a pickup costs nothing, and so does a delivery offered to everyone."""
	if rule.calculate_based_on == "Fixed":
		return not flt(rule.shipping_amount)
	bands = list(read_bands(rule))
	starts_at_nothing = any(low <= 0 for low, _high, _charge, _unconditional in bands)
	return starts_at_nothing and not any(
		charge or not unconditional for _low, _high, charge, unconditional in bands
	)


def may_be_collected(option) -> bool:
	"""Whether the merchant is asked how the buyers of this option get their order: an ERP rule of its own makes it free."""
	if option.get(PLACE):
		return True
	rule = option.get(RULE_FIELD)
	return bool(rule) and has_place_field() and is_always_free(frappe.get_cached_doc("Shipping Rule", rule))


def get_free_options() -> list[dict]:
	"""The free options the buyers are offered as deliveries."""
	if not has_place_field():
		return []
	filters = {"enabled": 1, RULE_FIELD: ["is", "set"], PLACE: ["is", "not set"]}
	options = frappe.get_all(SERVICE, filters=filters, fields=["name", RULE_FIELD], order_by="creation asc")
	return [option for option in options if may_be_collected(option)]


def read_modes(rules: list[str]) -> dict[str, str]:
	"""{rule: how its goods go, as in erp_delivery.py}, for those somebody said it of: the merchant here, else the ERP."""
	modes = {}
	if frappe.get_meta("Shipping Rule").has_field(MODE):
		filters = {"name": ["in", [rule for rule in rules if rule] or [""]], MODE: ["is", "set"]}
		modes = dict(frappe.get_all("Shipping Rule", filters=filters, fields=["name", MODE], as_list=True))
	said = {rule: place for rule, place in read_answers().items() if rule in rules}
	return modes | {rule: PICKUP if place else SENT[0] for rule, place in said.items()}


def get_rules_awaiting_place(rules: list[str]) -> set[str]:
	"""The free ones whose buyers come: an option of theirs still offered has no place, or the one chosen could not be opened."""
	coming = [rule for rule, mode in read_modes(rules).items() if mode == PICKUP]
	return {rule for rule in coming if is_always_free(frappe.get_cached_doc("Shipping Rule", rule))}


def get_places(company: str | None) -> list[dict]:
	"""Where a buyer may come, the likeliest first: a pickup place, the warehouse the shop sells from, then the others. Each
	with the address its buyers would read."""
	from commera.webshop_catalog.stock import get_leaf_warehouses

	filters = {"company": company, "is_group": 0, "disabled": 0}
	fields = ["name", "warehouse_name", "warehouse_type", "custom_store_pickup"]
	rows = frappe.get_all("Warehouse", filters=filters, fields=fields, order_by="warehouse_name asc")
	shop = frappe.db.get_single_value("Commera Settings", "ecommerce_warehouse")
	sells_from = set(get_leaf_warehouses(shop)) if shop else set()
	rows.sort(key=lambda row: (not cint(row.custom_store_pickup), row.name not in sells_from))
	addresses = find_addresses([row.name for row in rows], company)
	return [
		{
			"value": row.name,
			"label": row.warehouse_name or row.name,
			"address": read_address(addresses[row.name]),
		}
		for row in rows
		if row.warehouse_type != "Transit"
	]


def has_place_field() -> bool:
	"""Not between the update of the code and the migrate that adds it."""
	return frappe.get_meta(SERVICE).has_field(PLACE)


def only_collects() -> bool:
	"""Each delivery of the shop was a pickup: an order sent by parcel would have neither option nor price, and go free."""
	if has_delivery_options() or get_store_shipping_rule():
		return False
	return bool(read_record()[COLLECTED])


def has_no_place() -> bool:
	"""Such a shop refuses every order until a place takes its buyers."""
	from commera.sdk.checkout import list_pickup_locations

	return only_collects() and not list_pickup_locations()


# ---- what the merchant says of an option ---------------------------------------------------------------------------------------------------


def collect_at(option: str, place: str | None) -> dict:
	"""The buyers of this option come to `place`; nothing: it is delivered, and offered again. A place stays one: Settings >
	Pickup locations is where it stops. Returns what was changed, for the way back."""
	from commera.shipping.rule_services import is_offered

	service = frappe.get_doc(SERVICE, option)
	opened = {}
	if place:
		check_open_to_all(service)
		opened = {"option": option} | open_place(
			place, get_company(service), cstr(service.description).strip()
		)
		service.enabled = 0
	elif service.get(PLACE):
		rule = service.get(RULE_FIELD)
		service.enabled = cint(not rule or is_offered(frappe.get_doc("Shipping Rule", rule)))
	service.set(PLACE, place or None)
	service.save(ignore_permissions=True)
	if rule := service.get(RULE_FIELD):
		others = {name: where for name, where in read_record()[COLLECTED].items() if name != rule}
		write_record(COLLECTED, others | ({rule: place} if place else {}))
	return opened


def answer(option: str, place: str | None) -> None:
	"""The merchant says it in the settings: a free option said to be delivered is not asked about again."""
	collect_at(option, place)
	if rule := frappe.db.get_value(SERVICE, option, RULE_FIELD):
		write_answers({**read_answers(), rule: place or ""})


def check_open_to_all(service) -> None:
	"""Any buyer of any shop may choose a pickup: an option kept to some would be opened to the others unseen."""
	if service.get(GROUPS_FIELD) or service.get(SHOPS_FIELD):
		frappe.throw(
			_(
				"{0} is kept to some shops or customer groups, and a pickup is open to everyone. Untick them first."
			).format(frappe.bold(service.title))
		)


def get_company(service) -> str | None:
	rule = service.get(RULE_FIELD)
	return (frappe.db.get_value("Shipping Rule", rule, "company") if rule else None) or get_store_company()


def keep_it_off(doc, method=None):
	"""Shipping Service before_validate: switched on again, a pickup would be a delivery that announces a parcel."""
	if doc.get(PLACE) and cint(doc.enabled):
		frappe.throw(
			_(
				'{0} is collected in store. To offer it as a delivery again, choose "Sent to the buyer" in its settings.'
			).format(frappe.bold(doc.title))
		)


def open_place(warehouse: str, company: str | None, instructions: str = "") -> dict:
	"""The warehouse takes pickups at checkout: ticked, with an address and the shop's switch on. What the buyers read of
	the option becomes the instructions of a place that has none. Returns what was changed, for the way back."""
	check_place(warehouse, company)
	doc, changed = pickup_places.open_place(warehouse), {"warehouse": warehouse}
	if not get_pickup_addresses([warehouse]).get(warehouse):
		changed["address"] = copy_address(warehouse, company)
	if not cint(doc.custom_store_pickup):
		doc.custom_store_pickup, changed["ticked"] = 1, 1
	if instructions and not cstr(doc.commera_pickup_instructions).strip():
		doc.commera_pickup_instructions, changed["instructions"] = instructions, 1
	if {"ticked", "instructions"} & changed.keys():
		doc.flags.ignore_permissions = True
		doc.save()
	if not cint(frappe.db.get_single_value("Commera Settings", SWITCH)):
		switch_pickup(1)
		changed["switched_on"] = 1
	return changed


def switch_pickup(enabled: int) -> None:
	frappe.db.set_single_value("Commera Settings", SWITCH, enabled)
	frappe.clear_document_cache("Commera Settings", "Commera Settings")


def check_place(warehouse: str, company: str | None) -> None:
	"""Refused in words the merchant can act on, before anything is written."""
	place = frappe.db.get_value(
		"Warehouse", warehouse, ["warehouse_name", "company", "is_group", "disabled"], as_dict=True
	)
	if not place or place.is_group or place.disabled or (company and place.company != company):
		frappe.throw(_("Choose the place where your buyers collect their order."))
	if not find_address(warehouse, place.company):
		frappe.throw(
			_(
				"{0} has no address: enter it in Settings, under Pickup locations. Your buyers must know where to come."
			).format(frappe.bold(place.warehouse_name))
		)


def find_addresses(warehouses: list[str], company: str) -> dict[str, str | None]:
	"""The address the buyers of each place will read: its own, whatever its type in the ERP, else the company's."""
	filters = {"parenttype": "Address", "link_doctype": "Warehouse", "link_name": ["in", warehouses or [""]]}
	links = frappe.get_all("Dynamic Link", filters=filters, fields=["parent", "link_name"])
	named = {"name": ["in", [link.parent for link in links] or [""]], "disabled": 0}
	usable = set(frappe.get_all("Address", filters=named, pluck="name"))
	own = {link.link_name: link.parent for link in links if link.parent in usable}
	shown = {warehouse: address.name for warehouse, address in get_pickup_addresses(warehouses).items()}
	company_address = find_company_address(company)
	return {warehouse: (own | shown).get(warehouse, company_address) for warehouse in warehouses}


def find_address(warehouse: str, company: str) -> str | None:
	return find_addresses([warehouse], company)[warehouse]


def find_company_address(company: str) -> str | None:
	return get_default_address("Company", company)


def read_address(name: str | None) -> str:
	return ", ".join(street.get_address_lines(frappe.get_cached_doc("Address", name))) if name else ""


def copy_address(warehouse: str, company: str | None) -> str:
	"""An address of the place for its buyers: the merchant corrects it without touching the one it comes from."""
	place = frappe.db.get_value("Warehouse", warehouse, ["warehouse_name", "company"], as_dict=True)
	source = frappe.get_doc("Address", find_address(warehouse, company or place.company))
	address = frappe.new_doc("Address")
	for fieldname in (*PICKUP_ADDRESS_FIELDS, *street.house_number_fields()):
		address.set(fieldname, source.get(fieldname))
	address.address_type = "Shop"
	# The name its buyers read: the company's would be the same for each of its places.
	address.address_title = place.warehouse_name
	address.append("links", {"link_doctype": "Warehouse", "link_name": warehouse})
	return address.insert(ignore_permissions=True, set_name=get_untranslated_address_name(address)).name


# ---- asked before the takeover -------------------------------------------------------------------------------------------------------------


def get_questions() -> list[dict]:
	"""The free deliveries the takeover is about to offer, and those the shop offers already, each with the places of its
	company and what was answered."""
	from commera.shipping.rule_services import get_rules_to_offer

	names = [rule.name for rule in get_rules_to_offer()] if has_place_field() else []
	names += [option[RULE_FIELD] for option in get_free_options()]
	rules = [frappe.get_cached_doc("Shipping Rule", name) for name in names]
	rules = [rule for rule in rules if is_always_free(rule)]
	places = {company: get_places(company) for company in {rule.company for rule in rules}}
	return [get_question(rule, places[rule.company]) for rule in rules]


def get_question(rule, places: list[dict]) -> dict:
	answer = read_answers().get(rule.name)
	if answer is None:
		answer = propose_answer(rule.name, [place["value"] for place in places])
	return {
		"rule": rule.name,
		"title": rule.label,
		"text": cstr(rule.get("description")).strip(),
		"places": places,
		"answer": answer if answer in {"", *(place["value"] for place in places)} else None,
	}


def propose_answer(rule: str, places: list[str]) -> str | None:
	"""What the ERP says of the rule. Where its buyers come, only when there is no doubt: the one place that takes pickups,
	or the only place there is."""
	mode = read_modes([rule]).get(rule)
	if mode in SENT:
		return ""
	likely = [place for place in get_pickup_warehouses() if place in places] or places
	return likely[0] if mode == PICKUP and len(likely) == 1 else None


def keep_answers(answers: dict) -> None:
	"""Kept until the takeover makes its options, and for its next try. Each question asks for an answer."""
	questions = get_questions()
	for question in questions:
		if question["rule"] not in answers:
			frappe.throw(_("Say first how your buyers get their order with {0}.").format(question["title"]))
		if place := cstr(answers[question["rule"]]):
			check_answer(question["rule"], place)
	said = {question["rule"]: cstr(answers[question["rule"]]) for question in questions}
	write_answers({**read_answers(), **said})


def check_answer(rule: str, place: str) -> None:
	check_place(place, frappe.db.get_value("Shipping Rule", rule, "company"))
	if option := frappe.db.get_value(SERVICE, {RULE_FIELD: rule}):
		check_open_to_all(frappe.get_doc(SERVICE, option))


def read_answers() -> dict[str, str]:
	return read_record()[SAID]


def write_answers(answers: dict) -> None:
	write_record(SAID, answers)


def read_record() -> dict[str, dict]:
	from commera.webshop_catalog import migration

	raw = frappe.db.get_value(migration.JOURNAL, RECORD, "journal") if migration.has_journal() else None
	return {SAID: {}, COLLECTED: {}} | (frappe.parse_json(raw) if raw else {})


def write_record(part: str, values: dict) -> None:
	from commera.webshop_catalog import migration

	if not migration.has_journal():
		return
	if not frappe.db.exists(migration.JOURNAL, RECORD):
		record = frappe.get_doc({"doctype": migration.JOURNAL, "name": RECORD})
		record.insert(ignore_permissions=True, ignore_if_duplicate=True)
	kept = frappe.as_json(read_record() | {part: values})
	frappe.db.set_value(migration.JOURNAL, RECORD, "journal", kept)


def follow_renamed(old: str, new: str) -> None:
	for part, values in read_record().items():
		if old in values:
			write_record(part, {new if rule == old else rule: place for rule, place in values.items()})


def apply_answers() -> tuple[list[dict], list[str]]:
	"""The takeover has made its options: what opening the places of those collected in store changed, and the free ones
	nobody has answered for. A place that cannot be opened leaves its option a delivery, and is asked about again on
	Home: it is no reason to stop."""
	answers, changed = read_answers(), []
	for option in get_free_options():
		if place := answers.get(option[RULE_FIELD]):
			frappe.db.savepoint("collected_in_store")
			try:
				changed.append(collect_at(option.name, place))
			except frappe.ValidationError:
				frappe.db.rollback(save_point="collected_in_store")
				frappe.clear_last_message()
				frappe.log_error("A pickup of the former shop could not be opened", frappe.get_traceback())
	return changed, get_unsaid()


def get_unsaid() -> list[str]:
	"""The free options offered as deliveries, when neither the merchant nor the ERP says that they are."""
	options = get_free_options()
	modes = read_modes([option[RULE_FIELD] for option in options])
	return [option.name for option in options if modes.get(option[RULE_FIELD]) not in SENT]


def close_places(changes: list[dict], made: list[str]) -> None:
	"""The takeover is undone: what it opened is closed again, and nothing the merchant had opened before. Each option it
	found or `made` is a delivery again."""
	for option in {*(changed["option"] for changed in changes), *made}:
		if has_place_field() and frappe.db.get_value(SERVICE, option, PLACE):
			collect_at(option, None)
	for changed in reversed(changes):
		close_place(changed)
	# Nothing is left of an option tidied away since: its place is closed.
	left = frappe.get_all(SERVICE, {PLACE: ["is", "set"]}, [RULE_FIELD, PLACE]) if has_place_field() else []
	write_record(COLLECTED, {option[RULE_FIELD]: option[PLACE] for option in left if option[RULE_FIELD]})


def close_place(changed: dict) -> None:
	warehouse = changed["warehouse"]
	if changed.get("ticked"):
		frappe.db.set_value("Warehouse", warehouse, "custom_store_pickup", 0)
	if changed.get("switched_on"):
		switch_pickup(0)
	# A buyer who has an order to collect still reads where to come, and how.
	ordered = {"custom_is_store_pickup": 1, "custom_store": warehouse, "docstatus": 1}
	if frappe.db.exists("Sales Order", ordered):
		return
	if changed.get("instructions"):
		frappe.db.set_value("Warehouse", warehouse, "commera_pickup_instructions", None)
	if changed.get("address") and frappe.db.exists("Address", changed["address"]):
		try:
			frappe.delete_doc("Address", changed["address"], ignore_permissions=True)
		except frappe.LinkExistsError:
			frappe.clear_last_message()  # a document of the ERP names it by now
