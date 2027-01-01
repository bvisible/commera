# //// Neoffice — added file (no upstream equivalent). Which delivery options a buyer is offered.
"""A delivery option names the shops and the customer groups it is offered to; none named means every shop and
every buyer (note 116 § 2.3). The two tables are the ones the payment methods carry (commera_b2b/method_rules.py).
An open rate profile names nothing: it stays offered to everyone."""

import frappe

from commera.commera_b2b.method_rules import (
	GROUPS_FIELD,
	SHOPS_FIELD,
	check_exist,
	get_customer_lineage,
	get_names,
	get_shop,
)
from commera.shipping.pricing import get_enabled_services
from commera.shipping.providers import is_offline_provider
from commera.shipping.rates import get_open_rate_profiles

SERVICE = "Shipping Service"
RULE_KEYS = ("shops", "customer_groups")


def attach_audience(services: list[dict]) -> list[dict]:
	"""Each service with the shops and customer groups it is kept to, read in two queries."""
	names = [service["name"] for service in services]
	shops = read_links("Commera Shop Link", SHOPS_FIELD, "website_profile", names)
	groups = read_links("Commera Customer Group Link", GROUPS_FIELD, "customer_group", names)
	return [
		{
			**service,
			SHOPS_FIELD: shops.get(service["name"], []),
			GROUPS_FIELD: groups.get(service["name"], []),
		}
		for service in services
	]


def read_links(child: str, parentfield: str, key: str, parents: list[str]) -> dict[str, list[str]]:
	if not parents:
		return {}
	rows = frappe.get_all(
		child,
		filters={"parenttype": SERVICE, "parentfield": parentfield, "parent": ("in", parents)},
		fields=["parent", key],
		order_by="idx asc",
	)
	linked = {}
	for row in rows:
		linked.setdefault(row.parent, []).append(row[key])
	return linked


def is_offered(quotation, service: dict) -> bool:
	"""Whether the service's shops and groups let this cart see it."""
	shops = service.get(SHOPS_FIELD)
	if shops and get_shop(quotation) not in shops:
		return False
	groups = service.get(GROUPS_FIELD)
	if not groups:
		return True
	# A guest's cart names whoever typed that e-mail: it never proves the customer or their group.
	return not quotation.get("custom_guest_cart_key") and bool(get_customer_lineage(quotation) & set(groups))


def keep_offered(quotation, services: list[dict]) -> list[dict]:
	return [service for service in services if is_offered(quotation, service)]


def are_delivered_alike(quotation, *countries: str) -> bool:
	"""Whether what this buyer is offered costs the same in each of `countries`, as far as the shop itself says it: the
	same ERP rules, or a flat price. A carrier asked live has a price for each address, and no option says nothing."""
	from commera.shipping.coverage import get_store_shipping_rule, ships_to
	from commera.shipping.kept_rule import find_rule

	offered = keep_offered(quotation, get_enabled_services())
	own = [service["provider"] for service in offered if not service.get("custom_shipping_rule")]
	rules = {get_store_shipping_rule(), *(service.get("custom_shipping_rule") for service in offered)}
	rules = [name for name in rules if name and find_rule(name)]
	if get_open_rate_profiles() or any(provider and not is_offline_provider(provider) for provider in own):
		return False
	first, *others = ({name for name in rules if ships_to(name, country)} for country in countries)
	return bool(first or own) and all(covering == first for covering in others)


def is_shut_out(quotation) -> bool:
	"""Every option is kept to other shops or groups, or is a pickup, and no open profile quotes: nothing is delivered to
	this buyer."""
	from commera.shipping.collected import only_collects  # it opens places, which read the shop's prices

	services = get_enabled_services()
	if not services:
		return only_collects()
	return not get_open_rate_profiles() and not keep_offered(quotation, services)


def is_kept_from(quotation, title: str) -> bool:
	"""Whether an option of this title exists and is not offered to this cart: its stored price is no way round."""
	service = next((service for service in get_enabled_services() if service["title"] == title), None)
	return bool(service) and not is_offered(quotation, service)


def read_rules(name: str) -> dict:
	"""What an option is offered to, and what the merchant may choose from. Names only."""
	service = attach_audience([{"name": name}])[0]
	return {
		"shops": service[SHOPS_FIELD],
		"customer_groups": service[GROUPS_FIELD],
		"options": {
			"shops": get_names("Website Profile") if frappe.db.exists("DocType", "Website Profile") else [],
			"customer_groups": get_names("Customer Group", {"parent_customer_group": ("!=", "")}),
		},
	}


def write_rules(name: str, rules: dict):
	"""Write the rules given and those only; saved as a document, so the quoted list is forgotten."""
	if unknown := set(rules) - set(RULE_KEYS):
		frappe.throw(frappe._("{0} has no field {1}").format(SERVICE, ", ".join(sorted(unknown))))
	from commera.shipping import collected  # it opens places, which read the shop's prices

	service = frappe.get_doc(SERVICE, name)
	if "shops" in rules:
		check_exist("Website Profile", rules["shops"] or [])
		service.set(SHOPS_FIELD, [{"website_profile": shop} for shop in dict.fromkeys(rules["shops"] or [])])
	if "customer_groups" in rules:
		check_exist("Customer Group", rules["customer_groups"] or [])
		groups = dict.fromkeys(rules["customer_groups"] or [])
		service.set(GROUPS_FIELD, [{"customer_group": group} for group in groups])
	if service.get(collected.PLACE):
		collected.check_open_to_all(service)
	service.save()
